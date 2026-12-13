"""Центральная конфигурация приложения.

Читает переменные окружения из .env, объявляет пути и реестр типов отчётов.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")

# --- Пути ---------------------------------------------------------------
TEMPLATES_DIR = BASE_DIR / "templates"
REPORTS_DIR = BASE_DIR / "reports"
LOGS_DIR = BASE_DIR / "logs"
EXAMPLES_DIR = BASE_DIR / "examples"
MOCK_DIR = EXAMPLES_DIR / "mock"
OUTPUT_IMAGES_DIR = BASE_DIR / "output" / "images"

for _p in (REPORTS_DIR, LOGS_DIR, EXAMPLES_DIR, MOCK_DIR, OUTPUT_IMAGES_DIR):
    _p.mkdir(parents=True, exist_ok=True)

# --- LLM ----------------------------------------------------------------
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip()
TEXT_MODEL = os.getenv("TEXT_MODEL", "gpt-4o-mini").strip()
IMAGE_MODEL = os.getenv("IMAGE_MODEL", "gpt-image-2").strip()
# Широкий кадр: дашборд — горизонтальный интерфейс, квадрат смотрится в отчёте плохо
IMAGE_SIZE = os.getenv("IMAGE_SIZE", "1536x1024").strip()

# Источник картинки для отчёта «Концепт дизайна»:
#   ai   — генеративная модель (кириллица на картинке ломается, используем «арт без текста»)
#   mock — локальная отрисовка макета через PIL: идеальный русский текст
IMAGE_SOURCE = os.getenv("IMAGE_SOURCE", "ai").strip().lower()

# Провайдер генерации при IMAGE_SOURCE=ai: openai | kandinsky
IMAGE_PROVIDER = os.getenv("IMAGE_PROVIDER", "openai").strip().lower()

# Kandinsky 3.1 (FusionBrain, Сбер): бесплатный тариф для некоммерческих задач,
# ключи — в личном кабинете FusionBrain (раздел «API»).
KANDINSKY_CLIENT_ID = os.getenv("KANDINSKY_CLIENT_ID", "").strip()
KANDINSKY_CLIENT_SECRET = os.getenv("KANDINSKY_CLIENT_SECRET", "").strip()
KANDINSKY_MODEL_ID = int(os.getenv("KANDINSKY_MODEL_ID", "4"))  # 4 = Kandinsky 3.1

# У FusionBrain за историю менялось несколько адресов API, поэтому основной адрес
# задаётся в .env, а модуль умеет перебирать известные варианты.
KANDINSKY_AUTH_URL = os.getenv(
    "KANDINSKY_AUTH_URL", "https://api-key.fusionbrain.ai/key/api/v1/authentication/"
).strip()
KANDINSKY_BASE_URL = os.getenv("KANDINSKY_BASE_URL", "https://fusionbrain.ai/api/v1").rstrip("/")

# --- Telegram -----------------------------------------------------------
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()

# --- Приложение ---------------------------------------------------------
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").strip().upper()
MOCK_MODE = os.getenv("MOCK_MODE", "0").strip() in {"1", "true", "True", "yes"}

# =======================================================================
#  Реестр типов отчётов
# =======================================================================
# fields: имя поля -> (тип, подсказка для модели)
#   типы: "str" | "list[str]" | "list[dict]"
# ВНИМАНИЕ: порядок ключей = порядок в промпте и в шаблоне.

REPORT_TYPES: dict[str, dict] = {
    "brief": {
        "key": "brief",
        "title": "Бриф на портал аналитики",
        "short": "Бриф по звонку с заказчиком",
        "template": "brief.html",
        "needs_image": False,
        "fields": {
            "client_name": ("str", "ФИО собеседника (заказчика)"),
            "role": ("str", "должность заказчика (если названа)"),
            "company": ("str", "название компании заказчика"),
            "contact": ("str", "телефон/почта/telegram, если упоминались"),
            "mood": ("str", "настроение клиента одним словом: позитивный / нейтральный / настороженный / требовательный"),
            "topic": ("str", "тема разговора кратко (до 12 слов)"),
            "main_request": ("str", "главный запрос клиента: 2–4 предложения от третьего лица"),
            "current_pains": ("list[str]", "текущие боли и проблемы клиента (3–6 пунктов)"),
            "desired_modules": ("list[str]", "желаемые модули/разделы портала (например: дашборд, договоры, ФОТ)"),
            "data_sources": ("list[str]", "источники данных, которые упоминались (1С, Excel, база и т.п.)"),
            "integrations": ("list[str]", "нужные интеграции и внешние системы"),
            "access_roles": ("list[str]", "роли и разграничение доступа, если обсуждались"),
            "deadline": ("str", "желаемые сроки (как сказал клиент; если не названы — \"не обсуждались\")"),
            "budget": ("str", "бюджет/стоимость (если не названы — \"не обсуждались\")"),
            "risks": ("list[str]", "риски и открытые вопросы со стороны заказчика (2–4 пункта)"),
            "next_steps": ("list[str]", "следующие шаги: что и кто делает дальше (3–5 пунктов)"),
        },
    },
    "meeting": {
        "key": "meeting",
        "title": "Протокол рабочей встречи",
        "short": "Протокол встречи по проекту",
        "template": "meeting.html",
        "needs_image": False,
        "fields": {
            "topic": ("str", "тема встречи кратко"),
            "date_mentioned": ("str", "дата/период, если упоминались в разговоре, иначе \"не указана\""),
            "participants": ("list[str]", "участники встречи (имя — роль)"),
            "summary": ("str", "краткое содержание встречи: 3–5 предложений"),
            "decisions": ("list[str]", "принятые решения (3–6 пунктов)"),
            "tasks": ("list[dict]", "задачи: каждая как объект с ключами task, owner, due"),
            "open_questions": ("list[str]", "открытые вопросы, требующие уточнения"),
            "risks": ("list[str]", "риски и блокеры"),
            "next_steps": ("list[str]", "следующие шаги и дата следующей встречи"),
        },
    },
    "concept": {
        "key": "concept",
        "title": "Концепт дизайна дашборда",
        "short": "Концепт дизайна + AI-макет",
        "template": "concept.html",
        "needs_image": True,
        "fields": {
            "project": ("str", "название проекта/портала"),
            "audience": ("str", "для кого дашборд: роли пользователей"),
            "style_description": ("str", "описание визуального стиля: 3–5 предложений (минимализм, плотность, акценты, типографика)"),
            "color_palette": ("list[str]", "цветовая палитра: 4–6 цветов в формате \"Название — HEX\""),
            "layout": ("list[str]", "структура экрана сверху вниз: блоки и их назначение"),
            "kpi_widgets": ("list[str]", "ключевые показатели (KPI), которые должны быть на дашборде"),
            "image_prompt": ("str", "промпт на английском для генерации макета дашборда (описать layout и стиль; все подписи в макете — на английском, кириллицу модели рисуют с ошибками)"),
            "recommendations": ("list[str]", "рекомендации по реализации UI (3–5 пунктов)"),
            "next_steps": ("list[str]", "следующие шаги"),
        },
    },
}

REPORT_TYPE_KEYS = list(REPORT_TYPES.keys())


def get_report_type(key: str) -> dict:
    """Вернуть спецификацию типа отчёта или бросить ValueError."""
    key = (key or "").strip().lower()
    if key not in REPORT_TYPES:
        raise ValueError(
            f"Неизвестный тип отчёта: {key!r}. Доступные: {', '.join(REPORT_TYPE_KEYS)}"
        )
    return REPORT_TYPES[key]
