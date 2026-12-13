"""Единая настройка логирования: консоль + файл logs/app.log с ротацией."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from config import LOG_LEVEL, LOGS_DIR

_CONFIGURED = False
_FMT = "%(asctime)s | %(levelname)-7s | %(name)-18s | %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"


def setup_logger(name: str = "app") -> logging.Logger:
    """Инициализировать (однократно) корневой логгер и вернуть именованный."""
    global _CONFIGURED

    if not _CONFIGURED:
        root = logging.getLogger()
        root.setLevel(getattr(logging, LOG_LEVEL, logging.INFO))

        # Консоль. Wrapper нужен, чтобы кириллица не падала в cp1251-консоли Windows.
        console = logging.StreamHandler(stream=sys.stdout)
        console.setFormatter(logging.Formatter(_FMT, _DATEFMT))
        root.addHandler(console)

        # Файл с ротацией: 1 МБ x 3
        file_handler = RotatingFileHandler(
            LOGS_DIR / "app.log",
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(logging.Formatter(_FMT, _DATEFMT))
        root.addHandler(file_handler)

        # Приглушаем болтливые сторонние логгеры
        logging.getLogger("openai").setLevel(logging.WARNING)
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)
        logging.getLogger("telegram").setLevel(logging.INFO)
        # WeasyPrint и fontTools на INFO пишут сотни строк про подмножества шрифтов
        logging.getLogger("weasyprint").setLevel(logging.ERROR)
        logging.getLogger("fontTools").setLevel(logging.ERROR)
        _CONFIGURED = True

    return logging.getLogger(name)


def ensure_utf8_console() -> None:
    """Принудительно включить UTF-8 в stdout/stderr (Windows: эмодзи и кириллица).

    Важно: при перенаправлении вывода через пайплайн PowerShell 5.1 может
    декодировать его в cp866 и показать «кракозябры» — это ограничение самого
    PowerShell, на запись логов в файл и на содержимое PDF не влияет.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass
