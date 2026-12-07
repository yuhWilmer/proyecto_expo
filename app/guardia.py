"""Guardia numérica determinista.

Principio: "El prompt pide; el código garantiza."
Ninguna cifra en la respuesta de una consulta puede salir de la nada: toda cifra
emitida por el modelo debe existir previamente en la pregunta del usuario o en los
resultados devueltos por las herramientas ejecutadas.
"""

from __future__ import annotations

import re
from typing import Any

# Viñetas numéricas al inicio de línea: "1. ", "2) ", "  3. "
_RE_VINETA = re.compile(r"^\s*\d+[.)]\s+", flags=re.MULTILINE)

# Números con posibles comas de miles ("1,250", "12,345.50") o decimales ("3.14", "10.0")
_RE_NUMERO = re.compile(r"(?<![A-Za-z0-9_])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![A-Za-z0-9_])")


def _normalizar_numero(valor: int | float | str) -> int | float:
    """Convierte a int si no tiene parte decimal (ej. 12.0 -> 12), o a float."""
    if isinstance(valor, str):
        limpio = valor.replace(",", "")
        num = float(limpio) if "." in limpio else int(limpio)
    else:
        num = valor

    if isinstance(num, float) and num.is_integer():
        return int(num)
    return num


def numeros(texto: str) -> set[int | float]:
    """Extrae el conjunto de cifras numéricas presentes en un texto.

    - Ignora viñetas numéricas al inicio de línea ("1. ", "2) ").
    - Limpia comas de miles ("1,250" -> 1250).
    - Normaliza decimales con ".0" a enteros ("15.0" -> 15).
    """
    if not texto:
        return set()

    sin_vinetas = _RE_VINETA.sub("", str(texto))
    encontrados: set[int | float] = set()
    for match in _RE_NUMERO.finditer(sin_vinetas):
        token = match.group(1)
        try:
            encontrados.add(_normalizar_numero(token))
        except ValueError:
            continue
    return encontrados


def numeros_en(objeto: Any) -> set[int | float]:
    """Recorre recursivamente diccionarios, listas y cadenas extrayendo números.

    Ignora explícitamente `True`, `False` y `None`.
    """
    if objeto is None or isinstance(objeto, bool):
        return set()

    if isinstance(objeto, (int, float)):
        return {_normalizar_numero(objeto)}

    if isinstance(objeto, str):
        return numeros(objeto)

    if isinstance(objeto, dict):
        acumulado: set[int | float] = set()
        for valor in objeto.values():
            acumulado.update(numeros_en(valor))
        return acumulado

    if isinstance(objeto, (list, tuple, set)):
        acumulado = set()
        for item in objeto:
            acumulado.update(numeros_en(item))
        return acumulado

    return set()


def cifras_sin_respaldo(
    respuesta: str, pregunta: str, resultados: list[Any]
) -> list[int | float]:
    """Devuelve ordenadas las cifras de `respuesta` que no están en `pregunta` ni en `resultados`."""
    en_respuesta = numeros(respuesta)
    respaldadas = numeros(pregunta) | numeros_en(resultados)
    huerfanas = en_respuesta - respaldadas
    return sorted(huerfanas)
