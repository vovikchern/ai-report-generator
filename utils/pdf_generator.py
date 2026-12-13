"""Рендер HTML-шаблона (Jinja2) и конвертация в PDF (WeasyPrint)."""

from __future__ import annotations

import base64
import binascii
import mimetypes
import re
import time
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from weasyprint import HTML

from config import REPORTS_DIR, TEMPLATES_DIR, get_report_type
from utils.logger import setup_logger

log = setup_logger("pdf_generator")

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "c",
    "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

# Единое окружение Jinja2
_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


def _datetime_filter(value: str, fmt: str = "%d.%m.%Y %H:%M") -> str:
    """Форматирование ISO-строки. При ошибке возвращает исходное значение."""
    try:
        from datetime import datetime

        return datetime.fromisoformat(str(value)).strftime(fmt)
    except (ValueError, TypeError):
        return str(value)


def _hex_color_filter(value: str, fallback: str = "#cbd5e1") -> str:
    """Вытащить HEX-цвет из строки вида «Акцент — #2563EB»."""
    match = re.search(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})\b", str(value))
    return f"#{match.group(1)}" if match else fallback


_env.filters["dt"] = _datetime_filter
_env.filters["hex_color"] = _hex_color_filter


# ---------------------------------------------------------------------------
#  Утилиты
# ---------------------------------------------------------------------------

def slugify(text: str, fallback: str = "report", max_len: int = 40) -> str:
    """Безопасное имя файла: транслит кириллицы, только [a-z0-9_-]."""
    text = (text or "").strip().lower()
    text = "".join(_TRANSLIT.get(ch, ch) for ch in text)
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return (text or fallback)[:max_len].strip("-") or fallback


def image_to_data_uri(image_path: str | Path) -> str | None:
    """Встроить изображение в HTML как data:URI.

    WeasyPrint плохо работает с относительными путями к изображениям: при смене
    рабочей директории картинка молча пропадает из PDF. data:URI делает HTML
    самодостаточным, и результат не зависит от того, откуда запущен процесс.
    """
    path = Path(image_path)
    if not path.exists() or not path.is_file():
        log.warning("Изображение для PDF не найдено: %s", path)
        return None
    mime, _ = mimetypes.guess_type(path.name)
    if mime is None or not mime.startswith("image/"):
        mime = "image/png"
    try:
        payload = base64.b64encode(path.read_bytes()).decode("ascii")
    except (OSError, binascii.Error) as exc:
        log.error("Не удалось прочитать изображение %s: %s", path, exc)
        return None
    log.info("Изображение встроено в HTML (%s, %.1f КБ)", path.name, path.stat().st_size / 1024)
    return f"data:{mime};base64,{payload}"


# ---------------------------------------------------------------------------
#  Основные функции
# ---------------------------------------------------------------------------

def render_html(report_type: str, data: dict, image_path: str | Path | None = None) -> str:
    """Отрендерить HTML-отчёт по типу и данным."""
    spec = get_report_type(report_type)
    context = dict(data)
    context.update(
        {
            "report_title": spec["title"],
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
    )
    if image_path:
        context["image_data_uri"] = image_to_data_uri(image_path)

    log.info("Рендер шаблона %s", spec["template"])
    template = _env.get_template(spec["template"])
    return template.render(**context)


def html_to_pdf(html: str, output_path: str | Path) -> Path:
    """Сконвертировать HTML-строку в PDF-файл."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    log.info("WeasyPrint: HTML -> PDF (%s)", output_path.name)
    HTML(string=html, base_url=str(TEMPLATES_DIR)).write_pdf(str(output_path))
    log.info("PDF сохранён: %s (%.1f КБ)", output_path, output_path.stat().st_size / 1024)
    return output_path


def build_report_filename(report_type: str, data: dict[str, object]) -> str:
    """report_<type>_<slug>_<YYYY-MM-DD_HH-MM>.pdf"""
    anchor = data.get("client_name") or data.get("project") or data.get("topic") or "report"
    return f"report_{report_type}_{slugify(str(anchor))}_{time.strftime('%Y-%m-%d_%H-%M')}.pdf"


def generate_report(
    report_type: str,
    data: dict,
    *,
    image_path: str | Path | None = None,
    output_dir: str | Path | None = None,
) -> Path:
    """Полный цикл: данные -> HTML -> PDF. Возвращает путь к файлу."""
    output_dir = Path(output_dir) if output_dir else REPORTS_DIR
    html = render_html(report_type, data, image_path=image_path)
    out_file = output_dir / build_report_filename(report_type, data)
    return html_to_pdf(html, out_file)


def save_html_preview(report_type: str, data: dict, *, image_path: str | Path | None = None) -> Path:
    """Сохранить HTML рядом с PDF — удобно для отладки вёрстки в браузере."""
    html = render_html(report_type, data, image_path=image_path)
    out = REPORTS_DIR / f"preview_{report_type}.html"
    out.write_text(html, encoding="utf-8")
    log.info("HTML-превью: %s", out)
    return out
