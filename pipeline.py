"""Сквозной сценарий: сырой текст -> данные ИИ -> (картинка) -> PDF.

Единая точка входа для CLI (main.py) и Telegram-бота (bot.py),
чтобы логика не дублировалась.
"""

from __future__ import annotations

from pathlib import Path

from config import IMAGE_SOURCE, OUTPUT_IMAGES_DIR, get_report_type
from utils.ai_processor import AIProcessorError, process_dialog_with_ai
from utils.logger import setup_logger
from utils.pdf_generator import generate_report

log = setup_logger("pipeline")

# Значения, которыми модель обозначает «в тексте этого нет»
_PLACEHOLDERS = {
    "", "—", "-", "не обсуждались", "не обсуждалась", "не обсуждалось",
    "не указано", "не указана", "не указан", "нет данных", "n/a",
}


def _is_empty_extraction(data: dict, spec: dict) -> bool:
    """Все поля пустые/заглушки — значит, во входных данных нечего разбирать."""
    for name, (ftype, _hint) in spec["fields"].items():
        value = data.get(name)
        if ftype == "str":
            if str(value or "").strip().lower() not in _PLACEHOLDERS:
                return False
        elif value:
            return False
    return True


def generate_report_from_transcript(
    transcript: str,
    report_type: str,
    *,
    mock: bool = False,
    with_image: bool = True,
    out_dir: str | Path | None = None,
    progress_cb=None,
) -> tuple[Path, dict]:
    """Прогнать полный пайплайн и вернуть (путь к PDF, извлечённые данные).

    progress_cb: необязательный callable(str) для уведомлений (например, в Telegram).
    """
    spec = get_report_type(report_type)

    def notify(message: str) -> None:
        log.info(message)
        if progress_cb is not None:
            try:
                progress_cb(message)
            except Exception:  # noqa: BLE001 - уведомления не должны ломать пайплайн
                log.debug("progress_cb упал", exc_info=True)

    # 1. Извлечение структуры
    notify("🧠 Извлекаю структурированные данные через ИИ…")
    data = process_dialog_with_ai(transcript, report_type, mock=mock)

    if _is_empty_extraction(data, spec):
        raise AIProcessorError(
            "Из текста не удалось извлечь ни одного поля — похоже, это не транскрибация "
            "разговора. Пришлите файл с диалогом (или вставьте текст беседы)."
        )

    # 2. Изображение (только для «концепта»)
    image_path: Path | None = None
    if spec["needs_image"] and with_image:
        try:
            if IMAGE_SOURCE == "mock":
                notify("🖼 Рисую макет дашборда локально (русские подписи)…")
                from utils.mock_dashboard import draw_dashboard_for_concept

                image_path = draw_dashboard_for_concept(data, OUTPUT_IMAGES_DIR)
            else:
                notify("🎨 Генерирую изображение по описанию концепции…")
                from utils.image_generator import generate_image

                image_path = generate_image(str(data.get("image_prompt", "")))
        except AIProcessorError as exc:
            log.error("Изображение не сгенерировано: %s", exc)
            notify("⚠️ Изображение не сгенерировано — отчёт соберу без картинки")
    elif spec["needs_image"]:
        notify("⏭ Генерация изображения отключена флагом --no-image")

    # 3. PDF
    notify("📄 Собираю HTML-шаблон и конвертирую в PDF…")
    pdf_path = generate_report(report_type, data, image_path=image_path, output_dir=out_dir)

    notify(f"✅ Отчёт готов: {pdf_path.name}")
    return pdf_path, data


def read_transcript(path: str | Path) -> str:
    """Прочитать транскрибацию: UTF-8, при неудаче — cp1251 (типичный «блокнот»)."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Файл транскрибации не найден: {path}")
    for encoding in ("utf-8", "utf-8-sig", "cp1251"):
        try:
            text = path.read_text(encoding=encoding)
            log.info("Транскрибация прочитана: %s (%s, %s симв.)", path.name, encoding, len(text))
            return text
        except UnicodeDecodeError:
            continue
    raise AIProcessorError(f"Не удалось определить кодировку файла {path.name}")
