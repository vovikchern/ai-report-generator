"""Извлечение структурированных данных из «сырого» текста через LLM.

Основной сценарий:
    data = process_dialog_with_ai(transcript, "brief")

Что делает модуль:
  * формирует промпт со строгой JSON-схемой под конкретный тип отчёта;
  * просит модель отвечать в режиме JSON (response_format=json_object);
  * устойчиво парсит ответ (снимает ```json-обёртки, лечит «почти-JSON»);
  * валидирует поля по схеме и при необходимости делает один «исправляющий» запрос.

Модель регулярно возвращает «почти-JSON»: обёрнутый в markdown, с лишними ключами или
с сокращённой схемой. Поэтому здесь ретраи, нормализация и валидация — а не один
`json.loads()` в лоб.
"""

from __future__ import annotations

import json
import re
from typing import Any

from openai import OpenAI

from config import (
    MOCK_DIR,
    OPENAI_API_KEY,
    OPENAI_BASE_URL,
    TEXT_MODEL,
    get_report_type,
)
from utils.logger import setup_logger

log = setup_logger("ai_processor")

MAX_TRANSCRIPT_CHARS = 60_000  # защита от переполнения контекста
MAX_ATTEMPTS = 3


class AIProcessorError(RuntimeError):
    """Ошибка получения валидных данных от модели."""


# ---------------------------------------------------------------------------
#  Промпты
# ---------------------------------------------------------------------------

_SYSTEM_TEMPLATE = """Ты — ассистент, который превращает транскрибацию разговора \
в строго структурированные данные для генерации PDF-отчёта «{title}».

ПРАВИЛА:
1. Отвечай ТОЛЬКО валидным JSON-объектом. Без markdown, без ```, без комментариев.
2. Используй ровно перечисленные ниже ключи — ни одного лишнего, ни одного пропущенного.
3. Факты бери только из транскрибации. Если факта нет — строка "не обсуждались" \
или пустой список [] (не выдумывай).
4. Пиши по-русски, кратко и по делу, без воды и без оценок.
5. Списки — массивы строк; для полей с объектами — массив объектов с указанными ключами.

СХЕМА ОТВЕТА:
{schema}
"""

_SCHEMA_HINTS = {
    "list[str]": 'массив строк',
    "list[dict]": 'массив объектов',
    "str": 'строка',
}


def _build_schema_block(spec: dict) -> str:
    lines = ["{"]
    fields = spec["fields"]
    for i, (name, (ftype, hint)) in enumerate(fields.items()):
        comma = "," if i < len(fields) - 1 else ""
        if ftype == "list[dict]":
            lines.append(f'  "{name}": [{{"task": "...", "owner": "...", "due": "..."}}]{comma}   // {hint}')
        elif ftype == "list[str]":
            lines.append(f'  "{name}": ["..."]{comma}   // {hint}')
        else:
            lines.append(f'  "{name}": "..."{comma}   // {hint}')
    lines.append("}")
    return "\n".join(lines)


def _build_system_prompt(spec: dict) -> str:
    return _SYSTEM_TEMPLATE.format(title=spec["title"], schema=_build_schema_block(spec))


# ---------------------------------------------------------------------------
#  Клиент OpenAI-совместимого API
# ---------------------------------------------------------------------------

def get_client() -> OpenAI:
    """Создать клиента. Работает и с OpenAI напрямую, и с ProxyAPI/GigaChat-прокси."""
    if not OPENAI_API_KEY:
        raise AIProcessorError(
            "Не задан OPENAI_API_KEY. Скопируй .env.example в .env и впиши ключ."
        )
    log.debug("Создаю клиента OpenAI: base_url=%s", OPENAI_BASE_URL)
    return OpenAI(api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL, timeout=120.0)


# ---------------------------------------------------------------------------
#  Парсинг и нормализация
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def extract_json(raw: str) -> dict[str, Any]:
    """Достать JSON-объект из ответа модели, даже если он завёрнут в текст."""
    if not raw or not raw.strip():
        raise AIProcessorError("Модель вернула пустой ответ")

    text = _FENCE_RE.sub("", raw.strip())

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Запасной путь: вырезаем от первой { до последней }
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise AIProcessorError(f"В ответе нет JSON-объекта: {raw[:300]!r}") from None
        candidate = text[start : end + 1]
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError as exc:
            raise AIProcessorError(
                f"Не удалось разобрать JSON ({exc.msg}, позиция {exc.pos}): "
                f"{candidate[:300]!r}"
            ) from exc

    if not isinstance(data, dict):
        raise AIProcessorError(f"Ожидался JSON-объект, получено: {type(data).__name__}")
    return data


def normalize_data(data: dict[str, Any], spec: dict) -> dict[str, Any]:
    """Привести данные к схеме: добить пропуски, привести типы, убрать лишние ключи."""
    result: dict[str, Any] = {}
    for name, (ftype, _hint) in spec["fields"].items():
        value = data.get(name)

        if ftype == "str":
            if value is None:
                value = "не обсуждались"
            elif isinstance(value, (list, tuple)):
                value = "; ".join(str(v) for v in value)
            elif isinstance(value, dict):
                value = "; ".join(f"{k}: {v}" for k, v in value.items())
            result[name] = str(value).strip()

        elif ftype == "list[str]":
            result[name] = _as_str_list(value)

        elif ftype == "list[dict]":
            result[name] = _as_dict_list(value)

        else:  # неизвестный тип — оставляем как есть
            result[name] = value
    return result


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [p.strip(" -•\t") for p in re.split(r"[\n;]+|(?<=\.)\s{2,}", value)]
        return [p for p in parts if p]
    if isinstance(value, dict):
        return [f"{k}: {v}" for k, v in value.items()]
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            if isinstance(item, dict):
                out.append("; ".join(f"{k}: {v}" for k, v in item.items()))
            elif item is not None:
                out.append(str(item).strip())
        return [i for i in out if i]
    return [str(value)]


def _as_dict_list(value: Any) -> list[dict[str, str]]:
    if not value:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return [{"task": str(value), "owner": "не назначен", "due": "не указан"}]

    out: list[dict[str, str]] = []
    for item in value:
        if isinstance(item, dict):
            out.append(
                {
                    "task": str(item.get("task") or item.get("задача") or "—").strip(),
                    "owner": str(item.get("owner") or item.get("ответственный") or "не назначен").strip(),
                    "due": str(item.get("due") or item.get("срок") or "не указан").strip(),
                }
            )
        elif item:
            out.append({"task": str(item).strip(), "owner": "не назначен", "due": "не указан"})
    return out


def validate_data(data: dict[str, Any], spec: dict) -> list[str]:
    """Вернуть список проблем. Пустой список — данные валидны."""
    problems: list[str] = []
    for name, (ftype, _hint) in spec["fields"].items():
        if name not in data:
            problems.append(f"отсутствует ключ '{name}'")
            continue
        value = data[name]
        if ftype == "str" and not isinstance(value, str):
            problems.append(f"'{name}' должен быть строкой, а не {type(value).__name__}")
        elif ftype.startswith("list") and not isinstance(value, list):
            problems.append(f"'{name}' должен быть массивом, а не {type(value).__name__}")
    extra = set(data) - set(spec["fields"])
    if extra:
        problems.append(f"лишние ключи: {', '.join(sorted(extra))}")
    return problems


# ---------------------------------------------------------------------------
#  Основной сценарий
# ---------------------------------------------------------------------------

def _chat(client: OpenAI, system_prompt: str, user_prompt: str) -> str:
    """Один запрос к модели. Если прокси не умеет response_format — повторяем без него."""
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    try:
        response = client.chat.completions.create(
            model=TEXT_MODEL,
            messages=messages,
            temperature=0.2,
            response_format={"type": "json_object"},
        )
    except Exception as exc:  # noqa: BLE001 - прокси бывают капризными
        if "response_format" in str(exc).lower() or "json_object" in str(exc).lower():
            log.warning("API не поддерживает response_format, повторяю без него: %s", exc)
            response = client.chat.completions.create(
                model=TEXT_MODEL,
                messages=messages,
                temperature=0.2,
            )
        else:
            raise

    content = (response.choices[0].message.content or "").strip()
    usage = getattr(response, "usage", None)
    if usage is not None:
        log.debug("Токены: prompt=%s completion=%s", usage.prompt_tokens, usage.completion_tokens)
    return content


def process_dialog_with_ai(transcript: str, report_type: str, *, mock: bool = False) -> dict[str, Any]:
    """Транскрибация -> структурированный dict по схеме указанного отчёта."""
    spec = get_report_type(report_type)
    log.info("Тип отчёта: %s (%s)", spec["key"], spec["title"])

    if mock:
        log.warning("MOCK-режим: данные берутся из %s", MOCK_DIR)
        return load_mock(report_type)

    transcript = (transcript or "").strip()
    if not transcript:
        raise AIProcessorError("Транскрибация пуста")
    if len(transcript) > MAX_TRANSCRIPT_CHARS:
        log.warning(
            "Транскрибация обрезана с %s до %s символов (лимит контекста)",
            len(transcript),
            MAX_TRANSCRIPT_CHARS,
        )
        transcript = transcript[:MAX_TRANSCRIPT_CHARS]

    client = get_client()
    system_prompt = _build_system_prompt(spec)
    user_prompt = (
        f"Транскрибация разговора:\n\n\"\"\"\n{transcript}\n\"\"\"\n\n"
        f"Верни JSON-объект строго по схеме для отчёта «{spec['title']}»."
    )

    last_error = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        log.info("Запрос к LLM, попытка %s/%s (model=%s)", attempt, MAX_ATTEMPTS, TEXT_MODEL)
        try:
            raw = _chat(client, system_prompt, user_prompt)
            log.debug("Сырой ответ модели (%s симв.): %s", len(raw), raw[:500])
            data = normalize_data(extract_json(raw), spec)
            problems = validate_data(data, spec)
            if not problems:
                log.info("Данные извлечены и валидны")
                return data
            last_error = "; ".join(problems)
            log.warning("Ответ не прошёл валидацию: %s", last_error)
        except AIProcessorError as exc:
            last_error = str(exc)
            log.warning("Не удалось обработать ответ: %s", exc)
        except Exception as exc:  # noqa: BLE001 - сеть/авторизация/квоты
            last_error = f"{type(exc).__name__}: {exc}"
            log.error("Ошибка обращения к API: %s", last_error)
            if attempt >= MAX_ATTEMPTS:
                raise AIProcessorError(f"Ошибка API после {attempt} попыток: {last_error}") from exc

        if attempt < MAX_ATTEMPTS:
            user_prompt = (
                f"{user_prompt}\n\nПредыдущий ответ был некорректен: {last_error}.\n"
                "Верни ТОЛЬКО исправленный валидный JSON-объект по схеме."
            )

    raise AIProcessorError(f"Не удалось получить валидный JSON за {MAX_ATTEMPTS} попыток: {last_error}")


def load_mock(report_type: str) -> dict[str, Any]:
    """Готовые данные из examples/mock/<type>.json (для проверки вёрстки без API)."""
    spec = get_report_type(report_type)
    path = MOCK_DIR / f"{spec['key']}.json"
    if not path.exists():
        raise AIProcessorError(f"Нет мок-данных: {path}")
    with open(path, "r", encoding="utf-8") as f:
        return normalize_data(json.load(f), spec)
