"""Modelo determinista sin red para pruebas y desarrollo sin consumo de cuota.

Expone la misma firma exacta que `app.modelo.llamar_modelo`:
`llamar_modelo(historial, sistema, declaraciones=None, forzar_texto=False)`

En modo consulta sigue un guion determinista cíclico de 4 pasos:
1. Solicita `contar_solicitudes`.
2. Solicita `ranking_solicitudes`.
3. Emite una respuesta con una cifra inventada (para probar que `guardia.py`
   la detecta y activa la autocorrección).
4. Emite una respuesta válida respaldada únicamente por los resultados previos.

En modo triaje (sin `declaraciones`), devuelve una clasificación JSON determinista
basada en palabras clave de la descripción.
"""

from __future__ import annotations

import json
from typing import Any

from app.herramientas import normalizar


def _extraer_resultados_del_historial(historial: list[Any]) -> dict[str, Any]:
    """Recupera resultados previos de herramientas desde el historial."""
    ultimo_conteo: dict[str, Any] | None = None
    ultimo_ranking: dict[str, Any] | None = None

    for mensaje in historial:
        if not isinstance(mensaje, dict):
            continue
        for parte in mensaje.get("parts", []):
            if isinstance(parte, dict) and "function_response" in parte:
                fr = parte["function_response"]
                nombre = fr.get("name")
                resp = fr.get("response")
                if nombre == "contar_solicitudes" and isinstance(resp, dict):
                    ultimo_conteo = resp
                elif nombre == "ranking_solicitudes" and isinstance(resp, dict):
                    ultimo_ranking = resp

    return {
        "conteo": ultimo_conteo,
        "ranking": ultimo_ranking,
    }


def _clasificar_triaje_simulado(historial: list[Any]) -> str:
    """Clasificación determinista de triaje para pruebas locales sin API."""
    texto_usuario = ""
    for msg in reversed(historial):
        if isinstance(msg, dict) and msg.get("role") == "user":
            partes = msg.get("parts", [])
            if partes and isinstance(partes[0], dict) and "text" in partes[0]:
                texto_usuario = partes[0]["text"]
                break

    norm = normalizar(texto_usuario)

    if any(k in norm for k in ("wifi", "portal", "sistema", "boleta", "moodle", "contrasena", "software")):
        area = "Sistemas"
        accion = "Escalar a soporte de sistemas para diagnóstico y restablecimiento."
    elif any(k in norm for k in ("techo", "agua", "fuga", "electrico", "proyector", "silla", "aire")):
        area = "Infraestructura"
        accion = "Asignar cuadrilla de mantenimiento para inspección y reparación inmediata."
    elif any(k in norm for k in ("alcantarilla", "bache", "luminaria", "basura", "semaforo", "arbol", "calle")):
        area = "Atencion Ciudadana"
        accion = "Turnar reporte a servicios municipales para atención en campo."
    else:
        area = "Servicios Escolares"
        accion = "Enviar requisitos y dar seguimiento al trámite académico del solicitante."

    if any(k in norm for k in ("peligro", "urgente", "grave", "inunda", "filtracion", "cortocircuito", "caida")):
        urgencia = "Alta"
        sentimiento = "Negativo"
    elif any(k in norm for k in ("no puedo", "error", "retrasada", "descompuesto")):
        urgencia = "Media"
        sentimiento = "Negativo"
    else:
        urgencia = "Baja"
        sentimiento = "Neutro"

    return json.dumps(
        {
            "area_responsable": area,
            "urgencia": urgencia,
            "sentimiento": sentimiento,
            "accion_sugerida": accion,
        },
        ensure_ascii=False,
    )


class ModeloSimulado:
    """Guion determinista cíclico de 4 pasos compatible con `llamar_modelo`."""

    def __init__(self) -> None:
        self._paso = 0

    def reiniciar(self) -> None:
        self._paso = 0

    def llamar_modelo(
        self,
        historial: list[Any],
        sistema: str,
        declaraciones: list[dict[str, Any]] | None = None,
        forzar_texto: bool = False,
    ) -> dict[str, Any]:
        # Modo triaje (sin herramientas declaradas)
        if not declaraciones:
            texto_json = _clasificar_triaje_simulado(historial)
            return {
                "texto": texto_json,
                "llamadas": [],
                "contenido": {"role": "model", "parts": [{"text": texto_json}]},
            }

        paso_actual = self._paso % 4
        self._paso += 1

        # Si se fuerza texto (por ejemplo, en el turno de autocorrección de la guardia
        # o al agotar el presupuesto), saltamos directamente a la respuesta válida (paso 3).
        if forzar_texto and paso_actual in (0, 1):
            paso_actual = 3

        # Paso 0: solicitar contar_solicitudes
        if paso_actual == 0:
            llamada = {
                "id": f"sim_call_{self._paso}",
                "name": "contar_solicitudes",
                "args": {"urgencia": "Alta"},
            }
            return {
                "texto": "",
                "llamadas": [llamada],
                "contenido": {"role": "model", "parts": [{"function_call": llamada}]},
            }

        # Paso 1: solicitar ranking_solicitudes
        if paso_actual == 1:
            llamada = {
                "id": f"sim_call_{self._paso}",
                "name": "ranking_solicitudes",
                "args": {"por": "area_responsable", "top": 5},
            }
            return {
                "texto": "",
                "llamadas": [llamada],
                "contenido": {"role": "model", "parts": [{"function_call": llamada}]},
            }

        datos = _extraer_resultados_del_historial(historial)
        total_urgentes = (datos["conteo"] or {}).get("total", 0)
        ranking = (datos["ranking"] or {}).get("ranking", [])

        # Paso 2: emitir respuesta con cifra inventada (9999) para probar guardia.py
        if paso_actual == 2:
            texto_inventado = (
                f"Se encontraron {total_urgentes} solicitudes de urgencia Alta, "
                "y se proyectan 9999 solicitudes adicionales para el próximo mes."
            )
            return {
                "texto": texto_inventado,
                "llamadas": [],
                "contenido": {"role": "model", "parts": [{"text": texto_inventado}]},
            }

        # Paso 3: emitir respuesta válida usando exclusivamente cifras respaldadas
        lineas = [f"Resumen verificado: hay {total_urgentes} solicitudes con urgencia Alta."]
        if ranking:
            lineas.append("Distribución por área responsable:")
            for idx, item in enumerate(ranking, start=1):
                lineas.append(f"{idx}. {item['categoria']}: {item['total']} solicitudes")
        texto_valido = "\n".join(lineas)

        return {
            "texto": texto_valido,
            "llamadas": [],
            "contenido": {"role": "model", "parts": [{"text": texto_valido}]},
        }


_SIMULADOR_GLOBAL = ModeloSimulado()


def reiniciar_simulador() -> None:
    """Reinicia el contador cíclico del simulador global."""
    _SIMULADOR_GLOBAL.reiniciar()


def llamar_modelo(
    historial: list[Any],
    sistema: str,
    declaraciones: list[dict[str, Any]] | None = None,
    forzar_texto: bool = False,
) -> dict[str, Any]:
    """Función compatible con `app.modelo.llamar_modelo` usando el guion cíclico."""
    return _SIMULADOR_GLOBAL.llamar_modelo(
        historial=historial,
        sistema=sistema,
        declaraciones=declaraciones,
        forzar_texto=forzar_texto,
    )
