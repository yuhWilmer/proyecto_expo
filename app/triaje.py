"""Flujo idempotente de clasificación automática (triaje) de solicitudes nuevas.

Reglas clave:
- Solo procesa filas donde `procesado != "SI"` (idempotencia estricta).
- Exige salida JSON pura con `area_responsable`, `urgencia`, `sentimiento` y
  `accion_sugerida`, validando contra los catálogos cerrados.
- Limpia bloques Markdown ```json ... ``` antes de `json.loads()`.
- Si una fila falla, registra el error en `bitacora.py` y continúa con la siguiente.
- Persiste resultados y marca `procesado = "SI"` inmediatamente tras cada fila exitosa.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.bitacora import Bitacora
from app.config import (
    AREAS_VALIDAS,
    DATA_CSV_PATH,
    PROMPT_TRIAJE_PATH,
    SENTIMIENTOS_VALIDOS,
    URGENCIAS_VALIDAS,
)
from app.herramientas import (
    ClienteGoogleSheets,
    cargar_csv,
    guardar_csv,
    normalizar,
)

_MAPA_AREAS = {normalizar(v): v for v in AREAS_VALIDAS}
_MAPA_URGENCIAS = {normalizar(v): v for v in URGENCIAS_VALIDAS}
_MAPA_SENTIMIENTOS = {normalizar(v): v for v in SENTIMIENTOS_VALIDOS}


def cargar_prompt_triaje() -> str:
    """Lee las instrucciones del sistema para clasificación JSON estricta."""
    return PROMPT_TRIAJE_PATH.read_text(encoding="utf-8")


def limpiar_json_markdown(texto: str) -> str:
    """Elimina envoltorios ```json ... ``` o ``` ... ``` antes de hacer json.loads()."""
    limpio = str(texto).strip()
    bloque = re.match(r"^```(?:json)?\s*(.*?)\s*```$", limpio, flags=re.DOTALL | re.IGNORECASE)
    if bloque:
        return bloque.group(1).strip()
    return limpio


def parsear_y_validar_triaje(texto_modelo: str) -> dict[str, str]:
    """Parsea la respuesta JSON del modelo y valida el catálogo cerrado."""
    limpio = limpiar_json_markdown(texto_modelo)
    datos = json.loads(limpio)
    if not isinstance(datos, dict):
        raise ValueError("La salida de triaje debe ser un objeto JSON.")

    for clave in ("area_responsable", "urgencia", "sentimiento", "accion_sugerida"):
        if clave not in datos or not str(datos[clave]).strip():
            raise ValueError(f"Falta la clave obligatoria '{clave}' en el JSON de triaje.")

    area_norm = normalizar(datos["area_responsable"])
    if area_norm not in _MAPA_AREAS:
        raise ValueError(
            f"area_responsable fuera de catálogo: '{datos['area_responsable']}' "
            f"(válidos: {AREAS_VALIDAS})"
        )

    urg_norm = normalizar(datos["urgencia"])
    if urg_norm not in _MAPA_URGENCIAS:
        raise ValueError(
            f"urgencia fuera de catálogo: '{datos['urgencia']}' "
            f"(válidos: {URGENCIAS_VALIDAS})"
        )

    sent_norm = normalizar(datos["sentimiento"])
    if sent_norm not in _MAPA_SENTIMIENTOS:
        raise ValueError(
            f"sentimiento fuera de catálogo: '{datos['sentimiento']}' "
            f"(válidos: {SENTIMIENTOS_VALIDOS})"
        )

    return {
        "area_responsable": _MAPA_AREAS[area_norm],
        "urgencia": _MAPA_URGENCIAS[urg_norm],
        "sentimiento": _MAPA_SENTIMIENTOS[sent_norm],
        "accion_sugerida": str(datos["accion_sugerida"]).strip(),
    }


def ejecutar_triaje(
    llamar: Callable[..., dict[str, Any]],
    ruta_csv: Path | str | None = None,
    usar_sheets: bool = False,
    bitacora: Bitacora | None = None,
    sistema: str | None = None,
) -> dict[str, Any]:
    """Clasifica todas las filas pendientes (`procesado != "SI"`) de forma idempotente."""
    log = bitacora if bitacora is not None else Bitacora()
    prompt_sistema = sistema if sistema is not None else cargar_prompt_triaje()

    sheets: ClienteGoogleSheets | None = None
    if usar_sheets:
        candidato = ClienteGoogleSheets()
        if candidato.disponible:
            sheets = candidato

    if sheets is not None:
        df = sheets.leer_dataframe()
        fuente = "google_sheets"
    else:
        path_csv = Path(ruta_csv) if ruta_csv is not None else DATA_CSV_PATH
        df = cargar_csv(path_csv)
        fuente = str(path_csv)

    for col_extra in ("sentimiento", "accion_sugerida"):
        if col_extra not in df.columns:
            df[col_extra] = ""

    log.registrar("inicio_triaje", fuente=fuente, total_filas=int(len(df)))

    procesadas = 0
    omitidas = 0
    errores = 0
    detalles: list[dict[str, Any]] = []

    for idx, fila in df.iterrows():
        estado_proc = str(fila.get("procesado", "")).strip().upper()
        if estado_proc == "SI":
            omitidas += 1
            continue

        sol_id = str(fila.get("id", f"fila-{idx}"))
        descripcion = str(fila.get("descripcion", "")).strip()
        sede = str(fila.get("sede_colonia", "")).strip()

        mensaje_usuario = (
            f"ID: {sol_id}\n"
            f"Sede/Colonia: {sede}\n"
            f"Descripción: {descripcion}"
        )
        historial = [{"role": "user", "parts": [{"text": mensaje_usuario}]}]

        try:
            salida = llamar(
                historial=historial,
                sistema=prompt_sistema,
                declaraciones=None,
                forzar_texto=False,
            )
            texto_crudo = str(salida.get("texto", ""))
            clasificacion = parsear_y_validar_triaje(texto_crudo)
        except Exception as exc:  # noqa: BLE001 — continuar con la siguiente fila
            errores += 1
            log.registrar(
                "triaje_error",
                id=sol_id,
                fila=int(idx),
                error=str(exc),
            )
            detalles.append({"id": sol_id, "ok": False, "error": str(exc)})
            continue

        actualizaciones = {
            "area_responsable": clasificacion["area_responsable"],
            "urgencia": clasificacion["urgencia"],
            "sentimiento": clasificacion["sentimiento"],
            "accion_sugerida": clasificacion["accion_sugerida"],
            "procesado": "SI",
        }

        # Actualización inmediata fila por fila para garantizar idempotencia
        for campo, valor in actualizaciones.items():
            df.at[idx, campo] = valor

        if sheets is not None:
            sheets.actualizar_fila(int(idx), actualizaciones)
        else:
            guardar_csv(df, path_csv)

        procesadas += 1
        log.registrar("triaje_ok", id=sol_id, **actualizaciones)
        detalles.append({"id": sol_id, "ok": True, **actualizaciones})

    resumen = {
        "fuente": fuente,
        "procesadas": procesadas,
        "omitidas": omitidas,
        "errores": errores,
        "detalles": detalles,
    }
    log.registrar(
        "fin_triaje",
        procesadas=procesadas,
        omitidas=omitidas,
        errores=errores,
    )
    return resumen
