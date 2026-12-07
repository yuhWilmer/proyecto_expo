"""Canal conversacional de Telegram (solo I/O) desacoplado del núcleo del agente.

Reglas clave:
- Usa `python-telegram-bot` (v22+) con `logging.getLogger("httpx").setLevel(logging.WARNING)`
  para no exponer el token en consola.
- Lista blanca obligatoria (`TELEGRAM_USUARIOS_PERMITIDOS`): si está vacía no atiende a nadie.
- Anonimiza IDs de usuario con SHA-256 (primeros 10 caracteres).
- Invoca `agente.responder` vía `asyncio.to_thread` enviando `ChatAction.TYPING` cada 4 s.
- No contiene lógica de prompts ni importa `google.genai`.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from collections.abc import Callable
from typing import Any

from app.agente import cargar_prompt_consulta, responder
from app.bitacora import Bitacora
from app.config import TELEGRAM_BOT_TOKEN, USAR_SIMULADO_DEFAULT
from app.herramientas import Herramientas

# Evita exponer la URL con el token del bot en los logs de httpx
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


def leer_permitidos(valor: str | None = None) -> set[int]:
    """Parsea `TELEGRAM_USUARIOS_PERMITIDOS` (IDs enteros separados por coma).

    Si la cadena está vacía o no contiene enteros válidos, devuelve un conjunto vacío
    (modo cerrado por defecto: no atiende a nadie).
    """
    crudo = os.getenv("TELEGRAM_USUARIOS_PERMITIDOS", "") if valor is None else valor
    permitidos: set[int] = set()
    for pieza in str(crudo).split(","):
        limpia = pieza.strip()
        if not limpia:
            continue
        try:
            permitidos.add(int(limpia))
        except ValueError:
            continue
    return permitidos


def partir_mensaje(texto: str, limite: int = 4096) -> list[str]:
    """Divide un mensaje largo en fragmentos de a lo sumo `limite` caracteres."""
    if limite < 1:
        raise ValueError("El límite debe ser mayor o igual a 1.")
    if not texto:
        return [""]
    if len(texto) <= limite:
        return [texto]

    partes: list[str] = []
    restante = texto
    while len(restante) > limite:
        corte = restante.rfind("\n", 0, limite + 1)
        if corte <= 0:
            corte = restante.rfind(" ", 0, limite + 1)
        if corte <= 0:
            corte = limite
        partes.append(restante[:corte].rstrip())
        restante = restante[corte:].lstrip("\n ")
    if restante:
        partes.append(restante)
    return partes


def usuario_anonimo(user_id: int | str) -> str:
    """Devuelve los primeros 10 caracteres hexadecimales del SHA-256 del ID de usuario."""
    digest = hashlib.sha256(str(user_id).encode("utf-8")).hexdigest()
    return digest[:10]


def _obtener_llamador(simulado: bool) -> Callable[..., dict[str, Any]]:
    if simulado:
        from app.modelo_simulado import llamar_modelo

        return llamar_modelo
    from app.modelo import llamar_modelo

    return llamar_modelo


def construir_aplicacion(
    simulado: bool = USAR_SIMULADO_DEFAULT,
    usar_sheets: bool = False,
    token: str | None = None,
):
    """Construye y configura la instancia `Application` de python-telegram-bot (v22+)."""
    from telegram import Update
    from telegram.constants import ChatAction
    from telegram.ext import (
        Application,
        CommandHandler,
        ContextTypes,
        MessageHandler,
        filters,
    )

    bot_token = (token if token is not None else TELEGRAM_BOT_TOKEN).strip()
    if not bot_token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN no está configurado. Defínelo en .env para iniciar el bot."
        )

    llamar = _obtener_llamador(simulado)
    sistema = cargar_prompt_consulta()
    bitacora = Bitacora()

    async def _verificar_autorizacion(update: Update) -> bool:
        usuario = update.effective_user
        mensaje = update.effective_message
        if usuario is None or mensaje is None:
            return False

        permitidos = leer_permitidos()
        if not permitidos or usuario.id not in permitidos:
            bitacora.registrar(
                "telegram_no_autorizado",
                usuario=usuario_anonimo(usuario.id),
            )
            await mensaje.reply_text(
                "Este bot es privado y tu cuenta no está autorizada.\n"
                f"Tu ID numérico de Telegram es: {usuario.id}"
            )
            return False
        return True

    async def _mantener_typing(chat_id: int, bot, evento_fin: asyncio.Event) -> None:
        while not evento_fin.is_set():
            try:
                await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
            except Exception:  # noqa: BLE001
                pass
            try:
                await asyncio.wait_for(evento_fin.wait(), timeout=4.0)
            except asyncio.TimeoutError:
                continue

    async def _procesar_consulta(
        update: Update, context: ContextTypes.DEFAULT_TYPE, pregunta: str
    ) -> None:
        usuario = update.effective_user
        mensaje = update.effective_message
        chat = update.effective_chat
        if usuario is None or mensaje is None or chat is None:
            return

        uid_anon = usuario_anonimo(usuario.id)
        bitacora.registrar("telegram_consulta", usuario=uid_anon)

        evento_fin = asyncio.Event()
        tarea_typing = asyncio.create_task(
            _mantener_typing(chat.id, context.bot, evento_fin)
        )

        def _ejecutar_nucleo() -> dict[str, Any]:
            herramientas = Herramientas.desde_fuente(usar_sheets=usar_sheets)
            return responder(
                pregunta=pregunta,
                herramientas=herramientas,
                sistema=sistema,
                llamar=llamar,
                bitacora=bitacora,
            )

        try:
            resultado = await asyncio.to_thread(_ejecutar_nucleo)
            texto_final = resultado["respuesta"] or "No se obtuvo respuesta del agente."
        except Exception as exc:  # noqa: BLE001
            bitacora.registrar("telegram_error", usuario=uid_anon, error=str(exc))
            texto_final = "Ocurrió un error temporal al procesar tu consulta. Intenta de nuevo."
        finally:
            evento_fin.set()
            await tarea_typing

        for fragmento in partir_mensaje(texto_final, limite=4096):
            await mensaje.reply_text(fragmento)

    async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await _verificar_autorizacion(update):
            return
        assert update.effective_message is not None
        await update.effective_message.reply_text(
            "Hola. Soy el Agente de Triaje y Seguimiento de Solicitudes.\n\n"
            "Alcance: puedo consultar conteos, rankings y listados de solicitudes "
            "ciudadanas o escolares con verificación numérica estricta.\n"
            "Comandos disponibles:\n"
            "- /estatus: resumen rápido del estado actual de solicitudes.\n"
            "- O escríbeme cualquier pregunta en texto libre.\n\n"
            "Aviso de privacidad: tu identificador numérico se registra únicamente "
            "de forma anonimizada (hash SHA-256 truncado) en la bitácora operativa."
        )

    async def cmd_estatus(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await _verificar_autorizacion(update):
            return
        await _procesar_consulta(
            update,
            context,
            "Dame un resumen rápido del total de solicitudes, cuántas son de urgencia Alta y el ranking por área responsable.",
        )

    async def manejar_texto(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await _verificar_autorizacion(update):
            return
        if not update.effective_message or not update.effective_message.text:
            return
        await _procesar_consulta(update, context, update.effective_message.text.strip())

    app = Application.builder().token(bot_token).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("estatus", cmd_estatus))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, manejar_texto))
    return app


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app = construir_aplicacion()
    logger.info("Iniciando bot de Telegram...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
