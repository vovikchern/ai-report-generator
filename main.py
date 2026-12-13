"""AI Client Report Generator — CLI.

Примеры запуска:
    python main.py --list
    python main.py examples/transcript_brief.txt --type brief
    python main.py examples/transcript_meeting.txt -t meeting
    python main.py examples/transcript_concept.txt -t concept --no-image
    python main.py examples/transcript_brief.txt -t brief --mock     # без обращения к API
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from config import MOCK_MODE, REPORT_TYPES, TEXT_MODEL, get_report_type
from pipeline import generate_report_from_transcript, read_transcript
from utils.ai_processor import AIProcessorError
from utils.logger import ensure_utf8_console, setup_logger

log = setup_logger("main")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Генератор PDF-отчётов из транскрибации диалога (ИИ + Jinja2 + WeasyPrint)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("transcript", nargs="?", help="путь к .txt с транскрибацией")
    parser.add_argument(
        "-t", "--type",
        choices=list(REPORT_TYPES),
        help="тип отчёта (если не указан — интерактивное меню)",
    )
    parser.add_argument("-o", "--out", type=Path, default=None, help="папка для готовых PDF (по умолчанию reports/)")
    parser.add_argument("--mock", action="store_true", default=MOCK_MODE, help="не обращаться к LLM, взять examples/mock/<type>.json")
    parser.add_argument("--no-image", action="store_true", help="не генерировать изображение (для типа concept)")
    parser.add_argument("--preview", action="store_true", help="дополнительно сохранить HTML-превью")
    parser.add_argument("--list", action="store_true", help="показать доступные типы отчётов и выйти")
    return parser


def print_types() -> None:
    print("\nДоступные типы отчётов:\n")
    for key, spec in REPORT_TYPES.items():
        image = " + изображение" if spec["needs_image"] else ""
        print(f"  {key:<10} {spec['title']}{image}")
        print(f"  {'':<10} {spec['short']}\n")


def choose_type_interactively() -> str | None:
    keys = list(REPORT_TYPES)
    print("\nВыберите тип отчёта:")
    for i, key in enumerate(keys, start=1):
        print(f"  {i}. {REPORT_TYPES[key]['title']}")
    print("  0. Выход")
    raw = input("\nНомер: ").strip()
    if raw in {"0", ""}:
        return None
    if raw.isdigit() and 1 <= int(raw) <= len(keys):
        return keys[int(raw) - 1]
    if raw in REPORT_TYPES:
        return raw
    print("Не понял выбор.")
    return None


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.list:
        print_types()
        return 0

    # --- Тип отчёта ---
    report_type = args.type
    if not report_type:
        print_types()
        report_type = choose_type_interactively()
        if not report_type:
            print("Отменено.")
            return 0

    spec = get_report_type(report_type)

    # --- Транскрибация ---
    if not args.transcript:
        path_raw = input("Путь к файлу транскрибации (.txt): ").strip().strip('"')
        if not path_raw:
            print("Путь не указан.")
            return 2
        args.transcript = path_raw

    try:
        transcript = read_transcript(args.transcript)
    except (FileNotFoundError, AIProcessorError) as exc:
        log.error("%s", exc)
        print(f"\n[ОШИБКА] {exc}")
        return 2

    # --- Пайплайн ---
    print(f"\n▶ Тип отчёта: {spec['title']}")
    print(f"▶ Модель: {TEXT_MODEL}{' (MOCK)' if args.mock else ''}")
    print(f"▶ Транскрибация: {args.transcript}\n")

    try:
        pdf_path, data = generate_report_from_transcript(
            transcript,
            report_type,
            mock=args.mock,
            with_image=not args.no_image,
            out_dir=args.out,
        )
    except AIProcessorError as exc:
        log.error("Пайплайн остановлен: %s", exc)
        print(f"\n[ОШИБКА] {exc}")
        print("Подробности — в logs/app.log")
        return 1
    except Exception as exc:  # noqa: BLE001 - верхний уровень: показать и не пугать трейсом
        log.exception("Непредвиденная ошибка")
        print(f"\n[НЕПРЕДВИДЕННАЯ ОШИБКА] {type(exc).__name__}: {exc}")
        print("Подробности — в logs/app.log")
        return 1

    if args.preview:
        from utils.pdf_generator import save_html_preview

        save_html_preview(report_type, data)
        print("  HTML-превью сохранено в reports/")

    print("\n" + "─" * 58)
    print(f"  PDF: {pdf_path}")
    for key in ("client_name", "company", "topic", "project"):
        if key in data and data[key]:
            print(f"  {key}: {data[key]}")
            break
    print("─" * 58)
    return 0


if __name__ == "__main__":
    ensure_utf8_console()
    sys.exit(main())
