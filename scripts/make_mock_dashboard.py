"""Нарисовать демонстрационный макет дашборда (PNG) без image-API.

Тонкая обёртка над utils/mock_dashboard.py — удобно вызывать из терминала.

Запуск:
    python scripts/make_mock_dashboard.py [выходной_файл]
"""

from __future__ import annotations

import sys
from pathlib import Path

# чтобы работал импорт пакетов проекта при запуске из scripts/
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils.mock_dashboard import draw_dashboard  # noqa: E402


def main(out_path: str) -> None:
    result = draw_dashboard(out_path)
    print(f"Готово: {result}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "output/images/concept_mock.png")
