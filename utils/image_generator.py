"""Генерация изображений для отчёта «Концепт дизайна дашборда».

Провайдер выбирается в .env (IMAGE_PROVIDER):
  * openai    — Images API (gpt-image-2 / dall-e-3) через OpenAI-совместимый прокси;
  * kandinsky — Kandinsky 3.1 (FusionBrain, Сбер), российский, есть бесплатный тариф.

Плюс есть режим IMAGE_SOURCE=mock (см. utils/mock_dashboard.py) — макет рисуется
локально через PIL. Это единственный способ получить на картинке корректные
русские подписи: любая генеративная модель (и OpenAI, и Kandinsky) ломает кириллицу.
"""

from __future__ import annotations

import base64
import time
from pathlib import Path

import requests

from config import (
    IMAGE_MODEL,
    IMAGE_PROVIDER,
    IMAGE_SIZE,
    KANDINSKY_AUTH_URL,
    KANDINSKY_BASE_URL,
    KANDINSKY_CLIENT_ID,
    KANDINSKY_CLIENT_SECRET,
    KANDINSKY_MODEL_ID,
    OUTPUT_IMAGES_DIR,
)
from utils.ai_processor import AIProcessorError, get_client
from utils.logger import setup_logger

log = setup_logger("image_generator")

_SIZE_MAP = {"1024x1024": (1024, 1024), "1024x1536": (1024, 1536), "1536x1024": (1536, 1024)}

# Генеративные модели рисуют кириллицу с ошибками (проверено на gpt-image-2/2.5/2.6),
# поэтому подписи на макете просим по-английски — так текст получается читаемым.
_ENGLISH_TEXT_HINT = (
    " All interface labels and numbers must be typed in English. "
    "Do not use Cyrillic characters anywhere in the image."
)


def _error_detail(exc: Exception) -> str:
    """Достать читаемое тело ошибки API (str(exc) у SDK часто только код)."""
    response = getattr(exc, "response", None)
    if response is not None:
        text = getattr(response, "text", "") or ""
        if text.strip():
            return f"{exc} -> {text.strip()[:500]}"
    return str(exc)


# ---------------------------------------------------------------------------
#  Провайдер: OpenAI-совместимый Images API
# ---------------------------------------------------------------------------

def _generate_openai(prompt: str, size: str, out_path: Path) -> None:
    client = get_client()
    log.info("OpenAI Images: model=%s, size=%s", IMAGE_MODEL, size)
    try:
        result = client.images.generate(model=IMAGE_MODEL, prompt=prompt, size=size, n=1)
    except Exception as exc:  # noqa: BLE001 - прокси отвечают по-разному
        detail = _error_detail(exc)
        hint = ""
        if "model not supported" in detail.lower():
            hint = (
                "\nПодсказка: этой модели нет на ключе. "
                f"Проверьте IMAGE_MODEL в .env (сейчас {IMAGE_MODEL}). "
                "Список доступных: GET {OPENAI_BASE_URL}/models, искать «image»."
            )
        raise AIProcessorError(f"Не удалось сгенерировать изображение: {detail}{hint}") from exc

    item = result.data[0]
    b64 = getattr(item, "b64_json", None)
    url = getattr(item, "url", None)
    if b64:
        out_path.write_bytes(base64.b64decode(b64))
    elif url:
        log.info("Изображение пришло по URL, скачиваю…")
        response = requests.get(url, timeout=120)
        response.raise_for_status()
        out_path.write_bytes(response.content)
    else:
        raise AIProcessorError("API не вернул ни b64_json, ни url")


# ---------------------------------------------------------------------------
#  Провайдер: Kandinsky (FusionBrain)
# ---------------------------------------------------------------------------

def _kandinsky_token() -> str:
    if not KANDINSKY_CLIENT_ID or not KANDINSKY_CLIENT_SECRET:
        raise AIProcessorError(
            "Не заданы KANDINSKY_CLIENT_ID / KANDINSKY_CLIENT_SECRET.\n"
            "Ключи берутся в личном кабинете FusionBrain (раздел API)."
        )

    candidates = [
        KANDINSKY_AUTH_URL,
        "https://api-key.fusionbrain.ai/key/api/v1/authentication/",
        "https://fusionbrain.ai/api/v1/key/api/v1/authentication/",
    ]
    headers = {"X-Client-ID": KANDINSKY_CLIENT_ID, "X-Client-Secret": KANDINSKY_CLIENT_SECRET}
    errors: list[str] = []

    for url in dict.fromkeys(candidates):  # без повторов, порядок сохраняется
        try:
            response = requests.post(url, headers=headers, timeout=60)
            if response.status_code >= 400:
                errors.append(f"{url} -> {response.status_code} {response.text[:120]}")
                continue
            token = response.json().get("access_token")
            if token:
                log.info("Kandinsky: авторизация через %s", url)
                return token
            errors.append(f"{url} -> нет access_token")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url} -> {exc}")

    raise AIProcessorError("Kandinsky: не удалось получить токен.\n" + "\n".join(errors))


# Известные варианты путей API (у FusionBrain их было несколько за историю)
_KANDINSKY_ENDPOINTS = (
    ("{base}/kandinsky/text2image/generate", "{base}/kandinsky/text2image/status/{uuid}"),
    ("{base}/text2image/generate", "{base}/text2image/status/{uuid}"),
)


def _generate_kandinsky(prompt: str, size: str, out_path: Path) -> None:
    """Kandinsky 3.1: запуск генерации -> опрос статуса -> сохранение base64."""
    token = _kandinsky_token()
    width, height = _SIZE_MAP.get(size, (1024, 1024))
    width, height = min(width, 1024), min(height, 1024)  # ограничение бесплатного тарифа

    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "model_id": KANDINSKY_MODEL_ID,
        "query": prompt,
        "width": width,
        "height": height,
        "numImages": 1,
    }

    bases = list(dict.fromkeys([
        KANDINSKY_BASE_URL,
        "https://fusionbrain.ai/api/v1",
        "https://api.fusionbrain.ai/web/api/v1",
    ]))

    uuid = None
    errors: list[str] = []
    for base in bases:
        for run_tpl, _status_tpl in _KANDINSKY_ENDPOINTS:
            url = run_tpl.format(base=base)
            try:
                started = requests.post(url, headers=headers, json=payload, timeout=120)
                if started.status_code >= 400:
                    errors.append(f"{url} -> {started.status_code} {started.text[:120]}")
                    continue
                uuid = started.json().get("uuid")
                if uuid:
                    log.info("Kandinsky: генерация запущена через %s", url)
                    status_url = _status_tpl.format(base=base, uuid=uuid)
                    break
                errors.append(f"{url} -> нет uuid")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{url} -> {exc}")
        if uuid:
            break

    if not uuid:
        raise AIProcessorError(
            "Kandinsky: не удалось запустить генерацию.\n"
            + "\n".join(errors)
            + "\nПроверьте KANDINSKY_BASE_URL в .env или сообщите об ошибке — поправим путь."
        )

    deadline = time.time() + 300
    while time.time() < deadline:
        try:
            result = requests.get(status_url, headers=headers, timeout=60)
            result.raise_for_status()
            data = result.json()
        except Exception as exc:  # noqa: BLE001
            raise AIProcessorError(f"Kandinsky: ошибка опроса статуса — {exc}") from exc

        status = str(data.get("status", "")).upper()
        if status == "DONE":
            images = data.get("images") or []
            if not images:
                raise AIProcessorError("Kandinsky: генерация завершена, но изображений нет")
            out_path.write_bytes(base64.b64decode(images[0]))
            return
        if status in {"FAIL", "CENSORED", "ERROR"}:
            hint = " (запрос заблокирован модерацией — переформулируйте промпт)" if status == "CENSORED" else ""
            raise AIProcessorError(f"Kandinsky: генерация не удалась, статус {status}{hint}")
        time.sleep(3)

    raise AIProcessorError("Kandinsky: превышено время ожидания (5 минут)")


# ---------------------------------------------------------------------------
#  Публичная функция
# ---------------------------------------------------------------------------

def generate_image(prompt: str, *, size: str | None = None, out_dir: Path | None = None) -> Path:
    """Сгенерировать изображение по промпту и вернуть путь к PNG-файлу."""
    prompt = (prompt or "").strip()
    if not prompt:
        raise AIProcessorError("Пустой промпт для генерации изображения")

    out_dir = Path(out_dir) if out_dir else OUTPUT_IMAGES_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"concept_{IMAGE_PROVIDER}_{time.strftime('%Y-%m-%d_%H-%M-%S')}.png"
    size = size or IMAGE_SIZE

    log.info("Провайдер изображений: %s", IMAGE_PROVIDER)
    prompt = prompt + _ENGLISH_TEXT_HINT
    log.debug("Промпт: %s", prompt)

    if IMAGE_PROVIDER == "kandinsky":
        _generate_kandinsky(prompt, size, out_path)
    elif IMAGE_PROVIDER == "openai":
        _generate_openai(prompt, size, out_path)
    else:
        raise AIProcessorError(
            f"Неизвестный IMAGE_PROVIDER={IMAGE_PROVIDER!r}. Допустимо: openai, kandinsky."
        )

    log.info("Изображение сохранено: %s (%.1f КБ)", out_path, out_path.stat().st_size / 1024)
    return out_path
