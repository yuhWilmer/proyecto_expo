"""Núcleo agéntico para consultas estadísticas con function calling manual.

Reglas clave:
- Presupuesto estricto: `MAX_TURNOS = 5`, `MAX_HERRAMIENTAS = 6`.
- `ejecutar_herramienta()` nunca lanza excepciones hacia el modelo.
- El historial preserva los objetos `Content` exactos devueltos por el modelo y envía
  un único mensaje de usuario con todas las `function_response` de cada turno (mismo `id`).
- Verificación determinista final con `cifras_sin_respaldo()`: 1 turno de autocorrección
  y `[Aviso]` visible si persisten cifras sin respaldo.
"""

from __future__ import annotations

import inspect
import time
from collections.abc import Callable
from typing import Any

from app.bitacora import Bitacora
from app.config import MAX_HERRAMIENTAS, MAX_TURNOS, PROMPT_CONSULTA_PATH
from app.guardia import cifras_sin_respaldo
from app.herramientas import DECLARACIONES, Herramientas

HERRAMIENTAS_PERMITIDAS = {d["name"] for d in DECLARACIONES}


def cargar_prompt_consulta() -> str:
    """Lee el archivo de instrucciones del sistema para consultas."""
    return PROMPT_CONSULTA_PATH.read_text(encoding="utf-8")


def ejecutar_herramienta(
    herramientas: Herramientas, nombre: str, args: dict[str, Any] | None
) -> dict[str, Any]:
    """Ejecuta una herramienta declarada sin lanzar jamás excepciones hacia el modelo."""
    if nombre not in HERRAMIENTAS_PERMITIDAS:
        return {
            "ok": False,
            "error": f"Herramienta desconocida: '{nombre}'",
            "valores_validos": sorted(HERRAMIENTAS_PERMITIDAS),
        }

    metodo = getattr(herramientas, nombre, None)
    if metodo is None or not callable(metodo):
        return {
            "ok": False,
            "error": f"Herramienta no disponible: '{nombre}'",
            "valores_validos": sorted(HERRAMIENTAS_PERMITIDAS),
        }

    if args is None:
        args = {}
    if not isinstance(args, dict):
        return {
            "ok": False,
            "error": "Los argumentos de la herramienta deben enviarse como un diccionario.",
            "valores_validos": [],
        }

    # Validar argumentos desconocidos antes de invocar para dar un mensaje claro
    firma = inspect.signature(metodo)
    parametros_validos = set(firma.parameters.keys())
    desconocidos = [k for k in args.keys() if k not in parametros_validos]
    if desconocidos:
        return {
            "ok": False,
            "error": f"Argumento(s) desconocido(s) para '{nombre}': {', '.join(desconocidos)}",
            "valores_validos": sorted(parametros_validos),
        }

    try:
        resultado = metodo(**args)
        if isinstance(resultado, dict):
            return resultado
        return {"ok": True, "resultado": resultado}
    except TypeError as exc:
        return {
            "ok": False,
            "error": f"Error de argumentos al invocar '{nombre}': {exc}",
            "valores_validos": sorted(parametros_validos),
        }
    except Exception as exc:  # noqa: BLE001 — barrera de seguridad del núcleo
        return {
            "ok": False,
            "error": f"Error interno controlado al ejecutar '{nombre}': {exc}",
            "valores_validos": [],
        }


def responder(
    pregunta: str,
    herramientas: Herramientas,
    sistema: str,
    llamar: Callable[..., dict[str, Any]],
    bitacora: Bitacora | None = None,
) -> dict[str, Any]:
    """Ejecuta el ciclo agéntico de consulta con guardia numérica y bitácora."""
    inicio = time.perf_counter()
    log = bitacora if bitacora is not None else Bitacora(escribir_disco=False)
    log.registrar("inicio_consulta", pregunta=pregunta)

    historial: list[Any] = [
        {"role": "user", "parts": [{"text": pregunta}]},
    ]
    resultados_herramientas: list[dict[str, Any]] = []
    herramientas_usadas: list[str] = []
    turnos = 0
    respuesta_texto = ""

    while turnos < MAX_TURNOS:
        turnos += 1
        presupuesto_agotado = len(herramientas_usadas) >= MAX_HERRAMIENTAS
        es_ultimo_turno = turnos >= MAX_TURNOS
        forzar_texto = presupuesto_agotado or es_ultimo_turno

        salida = llamar(
            historial=historial,
            sistema=sistema,
            declaraciones=DECLARACIONES,
            forzar_texto=forzar_texto,
        )

        contenido_modelo = salida.get("contenido")
        if contenido_modelo is not None:
            historial.append(contenido_modelo)

        llamadas = salida.get("llamadas") or []
        if llamadas and not forzar_texto:
            partes_respuesta: list[dict[str, Any]] = []
            for llamada in llamadas:
                nombre = str(llamada.get("name", ""))
                call_id = str(llamada.get("id", f"call_{len(herramientas_usadas) + 1}"))
                args = llamada.get("args") or {}

                if len(herramientas_usadas) >= MAX_HERRAMIENTAS:
                    resultado = {
                        "ok": False,
                        "error": (
                            f"Se alcanzó el presupuesto máximo de {MAX_HERRAMIENTAS} "
                            "herramientas. Responde con los datos ya obtenidos."
                        ),
                        "valores_validos": [],
                    }
                else:
                    log.registrar("llamada_herramienta", turno=turnos, nombre=nombre, args=args)
                    resultado = ejecutar_herramienta(herramientas, nombre, args)
                    herramientas_usadas.append(nombre)
                    resultados_herramientas.append(resultado)
                    log.registrar(
                        "resultado_herramienta",
                        turno=turnos,
                        nombre=nombre,
                        ok=resultado.get("ok", True),
                    )

                partes_respuesta.append(
                    {
                        "function_response": {
                            "id": call_id,
                            "name": nombre,
                            "response": resultado,
                        }
                    }
                )

            # Un solo mensaje de usuario con todas las function_response del turno
            historial.append({"role": "user", "parts": partes_respuesta})
            continue

        respuesta_texto = str(salida.get("texto", "")).strip()
        break

    # Guardia numérica determinista (1 oportunidad de autocorrección)
    huerfanas = cifras_sin_respaldo(respuesta_texto, pregunta, resultados_herramientas)
    autocorregido = False

    if huerfanas:
        log.registrar(
            "guardia",
            accion="detectada_cifra_sin_respaldo",
            cifras=huerfanas,
        )
        historial.append(
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            "Corrección obligatoria: tu respuesta anterior contiene cifras "
                            f"sin respaldo en los resultados de las herramientas: {huerfanas}. "
                            "Reescribe la respuesta usando únicamente cifras presentes en la "
                            "pregunta o en los resultados devueltos por las herramientas."
                        )
                    }
                ],
            }
        )
        turnos += 1
        salida_corr = llamar(
            historial=historial,
            sistema=sistema,
            declaraciones=DECLARACIONES,
            forzar_texto=True,
        )
        if salida_corr.get("contenido") is not None:
            historial.append(salida_corr["contenido"])

        respuesta_texto = str(salida_corr.get("texto", "")).strip()
        huerfanas_post = cifras_sin_respaldo(
            respuesta_texto, pregunta, resultados_herramientas
        )

        if huerfanas_post:
            huerfanas = huerfanas_post
            aviso = (
                f"\n\n[Aviso] Las siguientes cifras no pudieron verificarse contra "
                f"los datos consultados: {', '.join(str(c) for c in huerfanas)}."
            )
            respuesta_texto = f"{respuesta_texto}{aviso}"
            log.registrar(
                "guardia",
                accion="aviso_persistente",
                cifras=huerfanas,
            )
        else:
            huerfanas = []
            autocorregido = True
            log.registrar("guardia", accion="autocorregida", cifras=[])

    segundos = round(time.perf_counter() - inicio, 3)
    log.registrar(
        "fin_consulta",
        turnos=turnos,
        herramientas_usadas=herramientas_usadas,
        segundos=segundos,
        autocorregido=autocorregido,
        cifras_sin_respaldo=huerfanas,
    )

    return {
        "respuesta": respuesta_texto,
        "turnos": turnos,
        "herramientas_usadas": herramientas_usadas,
        "segundos": segundos,
        "cifras_sin_respaldo": huerfanas,
        "autocorregido": autocorregido,
        "resultados": resultados_herramientas,
    }
