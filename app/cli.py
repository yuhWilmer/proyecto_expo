"""Interfaz de línea de comandos (CLI) desacoplada del núcleo del agente.

Modos soportados:
- `python -m app.cli --triaje [--una-vez] [--simulado]`
- `python -m app.cli --consulta "¿Cuántas solicitudes urgentes hay?" [--simulado]`

No contiene lógica de prompts ni llamadas directas a `google.genai`.
"""

from __future__ import annotations

import argparse
import sys
import time

from app.agente import cargar_prompt_consulta, responder
from app.bitacora import Bitacora
from app.config import INTERVALO_MINUTOS, USAR_SIMULADO_DEFAULT
from app.herramientas import Herramientas
from app.triaje import ejecutar_triaje


def _obtener_llamador(simulado: bool):
    if simulado:
        from app.modelo_simulado import llamar_modelo, reiniciar_simulador

        reiniciar_simulador()
        return llamar_modelo
    from app.modelo import llamar_modelo

    return llamar_modelo


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="CLI del Agente de Triaje y Seguimiento de Solicitudes.",
    )
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument(
        "--triaje",
        action="store_true",
        help="Ejecuta el triaje automático de solicitudes pendientes.",
    )
    grupo.add_argument(
        "--consulta",
        type=str,
        metavar="PREGUNTA",
        help="Ejecuta una consulta estadística con guardia numérica.",
    )
    parser.add_argument(
        "--una-vez",
        action="store_true",
        help="En modo --triaje, ejecuta un solo ciclo y termina (comportamiento seguro).",
    )
    parser.add_argument(
        "--simulado",
        action="store_true",
        default=USAR_SIMULADO_DEFAULT,
        help="Usa el modelo determinista local sin red ni consumo de cuota Gemini.",
    )
    parser.add_argument(
        "--csv",
        type=str,
        default=None,
        help="Ruta alternativa a un archivo CSV de solicitudes.",
    )
    parser.add_argument(
        "--sheets",
        action="store_true",
        help="Usa Google Sheets si las credenciales están configuradas.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = construir_parser()
    args = parser.parse_args(argv)
    llamar = _obtener_llamador(args.simulado)
    bitacora = Bitacora()

    if args.consulta is not None:
        herramientas = Herramientas.desde_fuente(ruta_csv=args.csv, usar_sheets=args.sheets)
        sistema = cargar_prompt_consulta()
        resultado = responder(
            pregunta=args.consulta,
            herramientas=herramientas,
            sistema=sistema,
            llamar=llamar,
            bitacora=bitacora,
        )

        print(resultado["respuesta"])
        print("-" * 60)
        print(
            f"Turnos: {resultado['turnos']} | "
            f"Herramientas usadas ({len(resultado['herramientas_usadas'])}): "
            f"{', '.join(resultado['herramientas_usadas']) or 'ninguna'} | "
            f"Tiempo: {resultado['segundos']}s"
        )
        print(f"Bitácora: {bitacora.ruta}")
        return 0

    if args.triaje:
        while True:
            resumen = ejecutar_triaje(
                llamar=llamar,
                ruta_csv=args.csv,
                usar_sheets=args.sheets,
                bitacora=bitacora,
            )
            print(
                f"[Triaje] Fuente: {resumen['fuente']} | "
                f"Procesadas: {resumen['procesadas']} | "
                f"Omitidas (SI): {resumen['omitidas']} | "
                f"Errores: {resumen['errores']}"
            )
            print(f"Bitácora: {bitacora.ruta}")
            if args.una_vez or args.simulado:
                break
            try:
                time.sleep(INTERVALO_MINUTOS * 60)
            except KeyboardInterrupt:
                print("\nTriaje detenido por el usuario.")
                break
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
