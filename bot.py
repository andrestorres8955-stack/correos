#!/usr/bin/env python3
"""
Pommer SMS Bot — Telegram
Flujo: login → sender ID → subir .txt/.csv → mensaje → barra de progreso → envío
"""

import os
import re
import csv
import io
import asyncio
import logging
import requests

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────
BOT_TOKEN    = os.getenv("BOT_TOKEN", "8928112341:AAGpbRariVunJz-YhhzNKfK-Sap4P8-BV10")
SMSAPI_URL   = "https://api.smsapi.com/sms.do"
MAX_NUMBERS  = 1500
MAX_MSG_LEN  = 160

# ── Estados del ConversationHandler ──────────────────────────────────────────
(
    ST_LOGIN,
    ST_SENDER,
    ST_UPLOAD,
    ST_MESSAGE,
    ST_CONFIRM,
) = range(5)

# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def parse_numbers(text: str) -> list[str]:
    """Extrae números de un texto (separados por cualquier delimitador)."""
    raw = re.split(r"[\s,;|\t]+", text.strip())
    result = []
    for n in raw:
        n = n.strip().lstrip("+")
        if re.match(r"^\d{7,15}$", n):
            result.append(n)
    return list(dict.fromkeys(result))  # quitar duplicados


def parse_file(data: bytes, filename: str) -> tuple[list[str], str | None]:
    """Parsea .txt o .csv y devuelve (números, error)."""
    try:
        text = data.decode("utf-8", errors="replace")
    except Exception as e:
        return [], f"No se pudo leer el archivo: {e}"

    if filename.lower().endswith(".csv"):
        reader = csv.reader(io.StringIO(text))
        flat = []
        for row in reader:
            flat.extend(row)
        text = " ".join(flat)

    numbers = parse_numbers(text)
    if not numbers:
        return [], "No encontré ningún número válido en el archivo."
    return numbers, None


def send_sms(token: str, sender: str, number: str, message: str) -> bool:
    """Envía un SMS individual por SMSAPI. Devuelve True si OK."""
    try:
        resp = requests.post(
            SMSAPI_URL,
            data={
                "to":      number,
                "message": message,
                "from":    sender,
                "format":  "json",
            },
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        data = resp.json()
        return bool(data.get("count", 0) > 0)
    except Exception as e:
        logger.warning("Error enviando a %s: %s", number, e)
        return False


def get_balance(token: str) -> str:
    """Devuelve el saldo de créditos como string."""
    try:
        resp = requests.get(
            "https://api.smsapi.com/user.do?format=json&credits",
            headers={"Authorization": f"Bearer {token}"},
            timeout=8,
        )
        data = resp.json()
        credits = data.get("credits")
        if credits is not None:
            return f"{float(credits):,.2f}"
    except Exception:
        pass
    return "—"


def progress_bar(done: int, total: int, width: int = 20) -> str:
    """Genera una barra de progreso estilo Telegram."""
    pct   = done / total if total else 0
    filled = int(pct * width)
    bar   = "█" * filled + "░" * (width - filled)
    return f"[{bar}] {done}/{total} ({pct*100:.0f}%)"


def summary_text(results: dict) -> str:
    ok  = results["ok"]
    err = results["err"]
    total = ok + err
    return (
        f"✅ *Envío completado*\n\n"
        f"📤 Total enviados: `{total}`\n"
        f"✔️ Correctos:      `{ok}`\n"
        f"❌ Con error:      `{err}`\n"
    )

# ─────────────────────────────────────────────────────────────────────────────
# Handlers
# ─────────────────────────────────────────────────────────────────────────────

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    ctx.user_data.clear()
    await update.message.reply_text(
        "👋 *Bienvenido al bot de Pommer SMS*\n\n"
        "Voy a guiarte paso a paso para enviar SMS masivos.\n\n"
        "🔑 *Paso 1/4 — Token SMSAPI*\n"
        "Envíame tu _Access Token_ de [smsapi.com](https://ssl.smsapi.com) "
        "(Perfil → API → OAuth → Access token).",
        parse_mode="Markdown",
        disable_web_page_preview=True,
    )
    return ST_LOGIN


async def handle_login(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    token = update.message.text.strip()

    # Validar token contra SMSAPI
    msg = await update.message.reply_text("⏳ Verificando token…")
    balance = get_balance(token)

    if balance == "—":
        await msg.edit_text(
            "❌ Token inválido o sin conexión. Inténtalo de nuevo.\n\n"
            "🔑 Envíame tu _Access Token_ de smsapi.com:",
            parse_mode="Markdown",
        )
        return ST_LOGIN

    ctx.user_data["token"] = token
    await msg.edit_text(
        f"✅ *Token válido* — Saldo: `{balance}` créditos\n\n"
        f"📛 *Paso 2/4 — Sender ID*\n"
        f"¿Qué nombre quieres que aparezca como remitente?\n"
        f"_(Máx. 11 caracteres, solo letras y números)_",
        parse_mode="Markdown",
    )
    return ST_SENDER


async def handle_sender(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    sender = update.message.text.strip()

    if not re.match(r"^[A-Za-z0-9]{1,11}$", sender):
        await update.message.reply_text(
            "⚠️ El Sender ID solo puede contener letras y números, máximo 11 caracteres.\n"
            "Inténtalo de nuevo:"
        )
        return ST_SENDER

    ctx.user_data["sender"] = sender
    await update.message.reply_text(
        f"✅ Sender: *{sender}*\n\n"
        f"📁 *Paso 3/4 — Lista de números*\n"
        f"Envíame un archivo `.txt` o `.csv` con los números de destino.\n\n"
        f"Formatos aceptados:\n"
        f"• Uno por línea: `+34600000001`\n"
        f"• Separados por coma, punto y coma o espacio\n"
        f"• Máximo {MAX_NUMBERS} números",
        parse_mode="Markdown",
    )
    return ST_UPLOAD


async def handle_upload(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    doc = update.message.document

    if not doc:
        await update.message.reply_text(
            "⚠️ Necesito un archivo .txt o .csv. Envíalo como documento (no como foto)."
        )
        return ST_UPLOAD

    fname = doc.file_name or ""
    if not (fname.lower().endswith(".txt") or fname.lower().endswith(".csv")):
        await update.message.reply_text("⚠️ Solo acepto archivos .txt o .csv.")
        return ST_UPLOAD

    msg = await update.message.reply_text("⏳ Procesando archivo…")
    tg_file = await doc.get_file()
    data = bytes(await tg_file.download_as_bytearray())

    numbers, err = parse_file(data, fname)
    if err:
        await msg.edit_text(f"❌ {err}\n\nEnvíame otro archivo:")
        return ST_UPLOAD

    if len(numbers) > MAX_NUMBERS:
        await msg.edit_text(
            f"⚠️ El archivo tiene {len(numbers)} números pero el máximo es {MAX_NUMBERS}.\n"
            f"Envíame un archivo más pequeño:"
        )
        return ST_UPLOAD

    ctx.user_data["numbers"] = numbers
    await msg.edit_text(
        f"✅ *{len(numbers)} números cargados* correctamente.\n\n"
        f"✉️ *Paso 4/4 — Mensaje*\n"
        f"Escribe el mensaje SMS que quieres enviar.\n"
        f"_(Máx. {MAX_MSG_LEN} caracteres)_",
        parse_mode="Markdown",
    )
    return ST_MESSAGE


async def handle_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    if len(text) > MAX_MSG_LEN:
        await update.message.reply_text(
            f"⚠️ El mensaje tiene {len(text)} caracteres. Máximo {MAX_MSG_LEN}.\n"
            f"Escríbelo más corto:"
        )
        return ST_MESSAGE

    ctx.user_data["sms_message"] = text
    numbers = ctx.user_data["numbers"]
    sender  = ctx.user_data["sender"]

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Confirmar y enviar", callback_data="confirm"),
            InlineKeyboardButton("❌ Cancelar",           callback_data="cancel"),
        ]
    ])

    await update.message.reply_text(
        f"📋 *Resumen del envío*\n\n"
        f"👤 Sender:      `{sender}`\n"
        f"📱 Números:     `{len(numbers)}`\n"
        f"✉️ Mensaje:\n```\n{text}\n```\n\n"
        f"¿Confirmamos el envío?",
        parse_mode="Markdown",
        reply_markup=keyboard,
    )
    return ST_CONFIRM


async def handle_confirm(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    if query.data == "cancel":
        await query.edit_message_text("❌ Envío cancelado. Usa /start para empezar de nuevo.")
        ctx.user_data.clear()
        return ConversationHandler.END

    # ── Inicio del envío ──────────────────────────────────────────────────────
    token   = ctx.user_data["token"]
    sender  = ctx.user_data["sender"]
    numbers = ctx.user_data["numbers"]
    message = ctx.user_data["sms_message"]
    total   = len(numbers)

    results = {"ok": 0, "err": 0}

    # Mensaje de progreso inicial
    prog_msg = await query.edit_message_text(
        f"🚀 *Enviando SMS…*\n\n"
        f"{progress_bar(0, total)}\n\n"
        f"⏳ Iniciando…",
        parse_mode="Markdown",
    )

    update_every = max(1, total // 20)   # actualizar cada ~5%

    for i, number in enumerate(numbers, start=1):
        ok = send_sms(token, sender, number, message)
        if ok:
            results["ok"] += 1
        else:
            results["err"] += 1

        # Actualizar barra cada N envíos o en el último
        if i % update_every == 0 or i == total:
            bar   = progress_bar(i, total)
            pct   = int(i / total * 100)
            emoji = "🟢" if pct < 80 else "✅"
            try:
                await prog_msg.edit_text(
                    f"🚀 *Enviando SMS…*\n\n"
                    f"{bar}\n\n"
                    f"{emoji} Procesados: `{i}/{total}` · "
                    f"✔️ OK: `{results['ok']}` · ❌ Error: `{results['err']}`",
                    parse_mode="Markdown",
                )
            except Exception:
                pass  # Telegram ignora ediciones idénticas

        await asyncio.sleep(0.15)   # respetar rate-limit de SMSAPI

    # ── Resultado final ───────────────────────────────────────────────────────
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Nuevo envío", callback_data="new")]
    ])

    await prog_msg.edit_text(
        summary_text(results),
        parse_mode="Markdown",
        reply_markup=keyboard,
    )

    ctx.user_data.clear()
    return ConversationHandler.END


async def handle_new(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    """Botón 'Nuevo envío' tras finalizar."""
    query = update.callback_query
    await query.answer()
    ctx.user_data.clear()
    await query.edit_message_text(
        "🔄 *Nuevo envío*\n\n"
        "🔑 *Paso 1/4 — Token SMSAPI*\n"
        "Envíame tu Access Token:",
        parse_mode="Markdown",
    )
    return ST_LOGIN


async def cmd_cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    ctx.user_data.clear()
    await update.message.reply_text("❌ Envío cancelado. Usa /start para empezar.")
    return ConversationHandler.END


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "ℹ️ *Pommer SMS Bot — Ayuda*\n\n"
        "Comandos:\n"
        "/start  — Iniciar un nuevo envío\n"
        "/cancel — Cancelar y volver al inicio\n"
        "/help   — Mostrar esta ayuda\n\n"
        "Flujo:\n"
        "1️⃣ Token SMSAPI\n"
        "2️⃣ Sender ID (ej: `Pommer`)\n"
        "3️⃣ Archivo .txt o .csv con números\n"
        "4️⃣ Mensaje (máx. 160 caracteres)\n"
        "5️⃣ Confirmar → barra de progreso → resultado",
        parse_mode="Markdown",
    )

# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    app = Application.builder().token(BOT_TOKEN).build()

    conv = ConversationHandler(
        entry_points=[CommandHandler("start", cmd_start)],
        states={
            ST_LOGIN:   [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_login)],
            ST_SENDER:  [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_sender)],
            ST_UPLOAD:  [MessageHandler(filters.Document.ALL, handle_upload),
                         MessageHandler(filters.TEXT & ~filters.COMMAND,
                                        lambda u, c: u.message.reply_text(
                                            "📎 Envía el archivo como documento, no como texto."))],
            ST_MESSAGE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)],
            ST_CONFIRM: [CallbackQueryHandler(handle_confirm, pattern="^(confirm|cancel)$")],
        },
        fallbacks=[
            CommandHandler("cancel", cmd_cancel),
            CommandHandler("start",  cmd_start),
        ],
        allow_reentry=True,
    )

    app.add_handler(conv)
    app.add_handler(CallbackQueryHandler(handle_new, pattern="^new$"))
    app.add_handler(CommandHandler("help", cmd_help))

    logger.info("Bot arrancado. Ctrl+C para detener.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
