"""Orquestador de servidor para despliegue en Docker / Railway.

Modos:
- `--una-vez`: ejecuta un único ciclo de triaje y termina (útil para pruebas o Cron).
- Modo continuo (por defecto): ejecuta `triaje` cada `INTERVALO_MINUTOS` mientras
  mantiene activo el bot de Telegram en paralelo de forma segura.

No contiene lógica de prompts ni llamadas directas a `google.genai`.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys

from app.bitacora import Bitacora
from app.bot import construir_aplicacion
from app.config import (
    GOOGLE_SHEETS_ID,
    INTERVALO_MINUTOS,
    TELEGRAM_BOT_TOKEN,
    USAR_SIMULADO_DEFAULT,
)
from app.triaje import ejecutar_triaje

logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


def _obtener_llamador(simulado: bool):
    if simulado:
        from app.modelo_simulado import llamar_modelo

        return llamar_modelo
    from app.modelo import llamar_modelo

    return llamar_modelo


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.worker",
        description="Worker continuo (Triaje periódico + Bot de Telegram en paralelo).",
    )
    parser.add_argument(
        "--una-vez",
        action="store_true",
        help="Ejecuta un solo ciclo de triaje y finaliza.",
    )
    parser.add_argument(
        "--simulado",
        action="store_true",
        default=USAR_SIMULADO_DEFAULT,
        help="Usa el modelo simulado sin red.",
    )
    parser.add_argument(
        "--csv",
        type=str,
        default=None,
        help="Ruta opcional a un CSV local.",
    )
    parser.add_argument(
        "--sheets",
        action="store_true",
        default=bool(GOOGLE_SHEETS_ID),
        help="Usa Google Sheets si está configurado.",
    )
    return parser


async def _bucle_triaje(
    llamar,
    ruta_csv: str | None,
    usar_sheets: bool,
    bitacora: Bitacora,
    evento_parada: asyncio.Event,
) -> None:
    """Ejecuta el triaje periódico en un hilo secundario cada INTERVALO_MINUTOS."""
    intervalo_seg = INTERVALO_MINUTOS * 60
    while not evento_parada.is_set():
        try:
            resumen = await asyncio.to_thread(
                ejecutar_triaje,
                llamar=llamar,
                ruta_csv=ruta_csv,
                usar_sheets=usar_sheets,
                bitacora=bitacora,
            )
            logger.info(
                "Ciclo de triaje completado | procesadas=%s omitidas=%s errores=%s",
                resumen["procesadas"],
                resumen["omitidas"],
                resumen["errores"],
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Error en ciclo de triaje: %s", exc)
            bitacora.registrar("worker_triaje_error", error=str(exc))

        try:
            await asyncio.wait_for(evento_parada.wait(), timeout=intervalo_seg)
        except asyncio.TimeoutError:
            continue


async def _ejecutar_continuo(
    simulado: bool, ruta_csv: str | None, usar_sheets: bool
) -> None:
    llamar = _obtener_llamador(simulado)
    bitacora = Bitacora()
    evento_parada = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, evento_parada.set)
        except NotImplementedError:
            # Windows no soporta add_signal_handler en ProactorEventLoop
            pass

    tarea_triaje = asyncio.create_task(
        _bucle_triaje(llamar, ruta_csv, usar_sheets, bitacora, evento_parada)
    )

    telegram_app = None
    if TELEGRAM_BOT_TOKEN:
        try:
            telegram_app = construir_aplicacion(simulado=simulado, usar_sheets=usar_sheets)
            await telegram_app.initialize()
            await telegram_app.start()
            assert telegram_app.updater is not None
            await telegram_app.updater.start_polling(drop_pending_updates=True)
            logger.info(
                "Worker activo: Bot de Telegram + Triaje cada %s min.",
                INTERVALO_MINUTOS,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("No se pudo iniciar el bot de Telegram: %s", exc)
            bitacora.registrar("worker_bot_error", error=str(exc))
            telegram_app = None
    else:
        logger.warning(
            "TELEGRAM_BOT_TOKEN no definido; el worker ejecutará únicamente el triaje cada %s min.",
            INTERVALO_MINUTOS,
        )

    try:
        await evento_parada.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        evento_parada.set()
    finally:
        logger.info("Deteniendo worker de forma segura...")
        evento_parada.set()
        await tarea_triaje
        if telegram_app is not None:
            if telegram_app.updater is not None:
                await telegram_app.updater.stop()
            await telegram_app.stop()
            await telegram_app.shutdown()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    parser = construir_parser()
    args = parser.parse_args(argv)

    if args.una_vez:
        llamar = _obtener_llamador(args.simulado)
        bitacora = Bitacora()
        resumen = ejecutar_triaje(
            llamar=llamar,
            ruta_csv=args.csv,
            usar_sheets=args.sheets,
            bitacora=bitacora,
        )
        logger.info(
            "Triaje (--una-vez) finalizado | procesadas=%s omitidas=%s errores=%s",
            resumen["procesadas"],
            resumen["omitidas"],
            resumen["errores"],
        )
        return 0

    try:
        asyncio.run(
            _ejecutar_continuo(
                simulado=args.simulado,
                ruta_csv=args.csv,
                usar_sheets=args.sheets,
            )
        )
    except KeyboardInterrupt:
        logger.info("Worker interrumpido por el usuario.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
