"""Bitácora estructurada en formato JSONL.

Registra cada evento relevante de ejecución (consultas, llamadas a herramientas,
verificaciones de guardia numérica y triaje) en `logs/corrida-AAAAMMDD-HHMMSS.jsonl`.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import LOGS_DIR


class Bitacora:
    """Escritor de eventos estructurados en JSONL con historial en memoria."""

    def __init__(self, directorio: Path | str | None = None, escribir_disco: bool = True) -> None:
        self.directorio = Path(directorio) if directorio is not None else LOGS_DIR
        self.escribir_disco = escribir_disco
        self.eventos: list[dict[str, Any]] = []
        marca = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.ruta = self.directorio / f"corrida-{marca}.jsonl"

        if self.escribir_disco:
            self.directorio.mkdir(parents=True, exist_ok=True)

    def registrar(self, tipo: str, **datos: Any) -> dict[str, Any]:
        """Registra un evento con timestamp ISO-8601 UTC."""
        evento: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tipo": tipo,
            **datos,
        }
        self.eventos.append(evento)

        if self.escribir_disco:
            self.directorio.mkdir(parents=True, exist_ok=True)
            with self.ruta.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(evento, ensure_ascii=False, default=str) + "\n")

        return evento

    def buscar_eventos(self, tipo: str) -> list[dict[str, Any]]:
        """Devuelve todos los eventos registrados de un tipo dado."""
        return [ev for ev in self.eventos if ev.get("tipo") == tipo]
