"""Telegram-бот: интерфейс к генератору PDF-отчётов.

Запуск:
    python bot.py

Сценарий:
    /start  -> выбор типа отчёта кнопками
    -> прислать .txt с транскрибацией (или просто текст сообщением)
    -> бот извлекает данные через ИИ, собирает PDF и присылает файл
"""

from __future__ import annotations

import asyncio
import logging
import re
import tempfile
from pathlib import Path

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.constants import ChatAction
from telegram.error import BadRequest, Conflict
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from config import IMAGE_SOURCE, MOCK_MODE, REPORT_TYPES, TELEGRAM_BOT_TOKEN, get_report_type
from pipeline import generate_report_from_transcript
from utils.ai_processor import AIProcessorError
from utils.logger import ensure_utf8_console, setup_logger

log = setup_logger("bot")

MAX_TG_TEXT = 100_000
SUPPORTED_EXT = {".txt", ".md", ".text", ".log"}

# Похоже ли сообщение на путь к файлу, а не на транскрибацию
_WINDOWS_PATH_RE = re.compile(r"^([a-zA-Z]:[\\/]|\\\\|~[\\/]|\.{0,2}[\\/])")
_PLACEHOLDER = "не обсуждались"


def looks_like_path(text: str) -> bool:
    """Отличить путь к файлу от текста диалога."""
    value = text.strip().strip('"').strip("'")
    if not value or "\n" in value or len(value) > 320:
        return False
    if _WINDOWS_PATH_RE.match(value):
        return True
    # «examples\transcript.txt» — относительный путь с расширением
    return "\\" in value and value.lower().endswith(tuple(SUPPORTED_EXT))

WELCOME = (
    "👋 <b>AI Client Report Generator</b>\n\n"
    "Пришлите транскрибацию разговора (файл <code>.txt</code> или текстом) — "
    "я извлеку структурированные данные и соберу PDF-отчёт.\n\n"
    "Сначала выберите тип отчёта кнопкой внизу."
)

# Постоянная клавиатура: подписи кнопок -> тип отчёта.
# Именно из-за неё не нужно возвращаться к первому сообщению.
BUTTON_LABELS = {
    "📄 Бриф": "brief",
    "🗒 Протокол встречи": "meeting",
    "🎨 Концепт дизайна": "concept",
}
HELP_BUTTON = "❓ Помощь"


def main_keyboard() -> ReplyKeyboardMarkup:
    """Клавиатура, которая всегда висит под полем ввода."""
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton("📄 Бриф"), KeyboardButton("🗒 Протокол встречи")],
            [KeyboardButton("🎨 Концепт дизайна"), KeyboardButton(HELP_BUTTON)],
        ],
        resize_keyboard=True,
        input_field_placeholder="Выберите отчёт или пришлите .txt",
    )


# ---------------------------------------------------------------------------
#  Клавиатуры
# ---------------------------------------------------------------------------

def report_type_keyboard(selected: str | None = None) -> InlineKeyboardMarkup:
    rows = []
    for key, spec in REPORT_TYPES.items():
        mark = "✅ " if key == selected else ""
        rows.append([InlineKeyboardButton(f"{mark}{spec['title']}", callback_data=f"type:{key}")])
    rows.append([InlineKeyboardButton("❓ Помощь", callback_data="help")])
    return InlineKeyboardMarkup(rows)


# ---------------------------------------------------------------------------
#  Хендлеры
# ---------------------------------------------------------------------------

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.clear()
    await update.effective_message.reply_text(
        WELCOME, reply_markup=main_keyboard(), parse_mode="HTML"
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Как пользоваться:\n\n"
        "1. Нажмите кнопку типа отчёта внизу экрана\n"
        "2. Пришлите транскрибацию — файлом <code>.txt</code> (скрепка 📎) "
        "или текстом сообщения\n"
        "3. Подождите: бот покажет этапы и пришлёт готовый PDF\n\n"
        "Кнопки всегда доступны внизу — возвращаться к старым сообщениям не нужно.\n"
        "Команды: /start, /type, /help\n\n"
        "Типы отчётов:\n"
        + "\n".join(f"• <b>{s['title']}</b> — {s['short']}" for s in REPORT_TYPES.values()),
        parse_mode="HTML",
        reply_markup=main_keyboard(),
    )


async def cmd_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Выберите тип отчёта кнопкой внизу:",
        reply_markup=main_keyboard(),
    )


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Выбор типа из inline-клавиатуры (старые сообщения)."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data == "help":
        await query.message.reply_text(
            "Выберите тип отчёта кнопкой внизу, затем пришлите транскрибацию.",
            reply_markup=main_keyboard(),
        )
        return

    if not data.startswith("type:"):
        return

    key = data.split(":", 1)[1]
    try:
        spec = get_report_type(key)
    except ValueError:
        await query.message.reply_text("Неизвестный тип отчёта.")
        return

    context.user_data["report_type"] = key
    text = (
        f"Выбран отчёт: <b>{spec['title']}</b>{_image_note(spec)}\n\n"
        "Теперь пришлите транскрибацию — файлом <code>.txt</code> или текстом."
    )
    try:
        await query.message.edit_text(text, parse_mode="HTML")
    except BadRequest:
        # повторное нажатие на ту же кнопку — Telegram не даёт «изменить» на то же самое
        log.debug("Сообщение не изменилось (повторный выбор типа)")
    await query.message.reply_text("Клавиатура закреплена внизу 👇", reply_markup=main_keyboard())


def _image_note(spec: dict) -> str:
    """Пояснение про картинку в концепте."""
    if not spec["needs_image"]:
        return ""
    if IMAGE_SOURCE == "mock":
        return "\n\n🖼 Макет дашборда будет нарисован локально — с корректными русскими подписями."
    return "\n\n🎨 К отчёту будет сгенерировано изображение (платный запрос, ~40 сек)."


# --- Общая обработка транскрибации -----------------------------------------

async def _run_pipeline(update: Update, context: ContextTypes.DEFAULT_TYPE, transcript: str) -> None:
    message = update.effective_message
    report_type = context.user_data.get("report_type")

    if not report_type:
        await message.reply_text(
            "Сначала выберите тип отчёта кнопкой внизу:", reply_markup=main_keyboard()
        )
        return

    if not transcript.strip():
        await message.reply_text("Текст пустой — нечего обрабатывать.")
        return

    if len(transcript) > MAX_TG_TEXT:
        await message.reply_text(
            f"⚠️ Текст слишком длинный ({len(transcript):,} симв.). "
            f"Максимум {MAX_TG_TEXT:,} — сократите или разбейте на части.".replace(",", " ")
        )
        return

    spec = get_report_type(report_type)
    status = await message.reply_text(f"⏳ Принял. Готовлю отчёт «{spec['title']}»…")
    await context.bot.send_chat_action(message.chat_id, ChatAction.TYPING)

    loop = asyncio.get_running_loop()

    async def edit_status(text: str) -> None:
        try:
            await status.edit_text(text)
        except BadRequest:
            pass  # «message is not modified» и прочие гонки — не критичны
        except Exception:  # noqa: BLE001
            log.debug("Не удалось обновить статус", exc_info=True)

    def progress_cb(text: str) -> None:
        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(edit_status(text)))

    try:
        pdf_path, data = await asyncio.to_thread(
            generate_report_from_transcript,
            transcript,
            report_type,
            mock=MOCK_MODE,
            with_image=True,
            progress_cb=progress_cb,
        )
    except AIProcessorError as exc:
        log.error("Ошибка пайплайна: %s", exc)
        await edit_status(f"❌ Не получилось: {exc}")
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("Непредвиденная ошибка в боте")
        await edit_status(f"❌ Внутренняя ошибка: {type(exc).__name__}. Детали в logs/app.log")
        return

    await edit_status(f"✅ Готово: {pdf_path.name}")

    caption_lines = [f"📄 {spec['title']}"]
    for key in ("client_name", "company", "topic", "project"):
        value = data.get(key)
        if value and str(value).strip().lower() != _PLACEHOLDER:
            caption_lines.append(f"{key}: {value}")

    with pdf_path.open("rb") as fh:
        await message.reply_document(
            document=fh,
            filename=pdf_path.name,
            caption="\n".join(caption_lines)[:1000],
        )

    # Подсказка «что дальше»: клавиатура всегда под рукой
    await message.reply_text(
        f"Готово: <b>{spec['title']}</b>.\n"
        "Нужен ещё отчёт — просто нажмите другую кнопку внизу "
        "или пришлите следующую транскрибацию (соберу отчёт того же типа).",
        parse_mode="HTML",
        reply_markup=main_keyboard(),
    )


def read_text_file(path: Path) -> str | None:
    """Прочитать текстовый файл, подобрав кодировку."""
    for encoding in ("utf-8", "utf-8-sig", "cp1251"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return None


async def on_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    doc = update.message.document
    if doc is None:
        return

    suffix = Path(doc.file_name or "").suffix.lower()
    if suffix not in SUPPORTED_EXT:
        await update.message.reply_text(
            "Поддерживаются текстовые файлы: " + ", ".join(sorted(SUPPORTED_EXT))
        )
        return

    tg_file = await doc.get_file()
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / (doc.file_name or "transcript.txt")
        await tg_file.download_to_drive(custom_path=str(local))

        transcript = read_text_file(local)
        if transcript is None:
            await update.message.reply_text("Не смог прочитать файл: неизвестная кодировка.")
            return

        await _run_pipeline(update, context, transcript)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (update.message.text or "").strip()
    if text.startswith("/"):
        return

    # 1. Нажатие кнопки постоянной клавиатуры
    if text == HELP_BUTTON:
        await cmd_help(update, context)
        return

    if text in BUTTON_LABELS:
        key = BUTTON_LABELS[text]
        spec = get_report_type(key)
        context.user_data["report_type"] = key
        await update.message.reply_text(
            f"Выбран отчёт: <b>{spec['title']}</b>{_image_note(spec)}\n\n"
            "Пришлите транскрибацию — файлом <code>.txt</code> (скрепка 📎) или текстом.",
            parse_mode="HTML",
            reply_markup=main_keyboard(),
        )
        return

    # 2. Частая ошибка: вместо файла прислали путь к нему
    if looks_like_path(text):
        candidate = Path(text.strip().strip('"').strip("'"))
        if candidate.is_file() and candidate.suffix.lower() in SUPPORTED_EXT:
            transcript = read_text_file(candidate)
            if transcript is not None:
                await update.message.reply_text(f"📂 Читаю файл с диска: {candidate.name}")
                await _run_pipeline(update, context, transcript)
                return
        await update.message.reply_text(
            "Похоже, вы отправили <b>путь</b> к файлу, а не сам файл.\n\n"
            "Прикрепите его скрепкой: 📎 → «Файл» → выберите <code>.txt</code>.",
            parse_mode="HTML",
            reply_markup=main_keyboard(),
        )
        return

    # 3. Слишком короткий текст — скорее всего, это не транскрибация
    if len(text) < 40:
        await update.message.reply_text(
            "Похоже, это не транскрибация. Выберите тип отчёта кнопкой внизу "
            "и пришлите файл .txt или текст диалога.",
            reply_markup=main_keyboard(),
        )
        return

    await _run_pipeline(update, context, text)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    error = context.error

    # Самая частая «ошибка» при локальном запуске: бот уже запущен в другом окне
    if isinstance(error, Conflict):
        log.warning(
            "Бот уже запущен в другом процессе — Telegram разрешает только один getUpdates. "
            "Остановите лишний экземпляр (Ctrl+C в другом окне) или запустите только один."
        )
        return

    log.error("Ошибка обработки апдейта: %s", error, exc_info=error)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "⚠️ Что-то пошло не так. Попробуйте ещё раз или /start."
            )
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
#  Точка входа
# ---------------------------------------------------------------------------

def main() -> None:
    if not TELEGRAM_BOT_TOKEN or "xxxx" in TELEGRAM_BOT_TOKEN.lower():
        print(
            "[ОШИБКА] Не задан TELEGRAM_BOT_TOKEN.\n"
            "Скопируйте .env.example -> .env и впишите токен от @BotFather."
        )
        return

    logging.getLogger("httpx").setLevel(logging.WARNING)
    application = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("help", cmd_help))
    application.add_handler(CommandHandler("type", cmd_type))
    application.add_handler(CallbackQueryHandler(on_callback))
    application.add_handler(MessageHandler(filters.Document.ALL, on_document))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    application.add_error_handler(on_error)

    log.info("Бот запущен%s. Остановка: Ctrl+C", " (MOCK-режим)" if MOCK_MODE else "")
    try:
        application.run_polling(allowed_updates=Update.ALL_TYPES)
    except Conflict:
        print(
            "\n[ОШИБКА] Токен уже используется другим процессом бота.\n"
            "Закройте лишнее окно с bot.py (Ctrl+C) и запустите снова.\n"
            "Проверить запущенные процессы: Get-Process python"
        )
    except KeyboardInterrupt:
        print("\nБот остановлен.")


if __name__ == "__main__":
    ensure_utf8_console()
    main()
