# AI Client Report Generator

Генератор PDF-отчётов из «сырой» транскрибации диалога.

**Пайплайн:** текст → LLM (структурированный JSON) → HTML-шаблон (Jinja2) → PDF (WeasyPrint).

Инструмент для команд, которые регулярно превращают записи разговоров в готовые документы:
три типа отчёта, Telegram-бот, логирование и обработка ошибок.

---

## Возможности

| Тип отчёта | Что на входе | Что на выходе |
|---|---|---|
| `brief` — **Бриф на портал аналитики** | звонок с заказчиком | клиент, ЛПР, боли, модули, источники данных, роли, сроки, бюджет, риски, следующие шаги |
| `meeting` — **Протокол рабочей встречи** | рабочая встреча | решения, таблица задач (что/кто/когда), открытые вопросы, риски |
| `concept` — **Концепт дизайна дашборда** | обсуждение дизайна | стиль, палитра, структура экрана, KPI + **изображение макета**, встроенное в PDF |

### Откуда берётся картинка в концепте (`IMAGE_SOURCE`)

| Режим | Что делает | Текст на картинке | Стоимость |
|---|---|---|---|
| `ai` (по умолчанию) | генеративная модель по промпту `image_prompt` | английский — читается корректно | платно |
| `mock` | макет рисуется локально через PIL из данных концепта | русский — идеальный | бесплатно |

Почему английский: генеративные модели не воспроизводят кириллицу. Проверено на
`gpt-image-2`, `-2.5-flare/sunburst`, `-2.6-flare/sunburst` — вместо «ВЫРУЧКА»
получается «Ы». Поэтому в режиме `ai` промпт явно требует английские подписи,
и макет остаётся читаемым.

Режим `mock` нужен, когда картинка должна быть на русском или когда нет ключа
к image-API. Он собирается из данных концепта: заголовок из `project`, подписи KPI
из `kpi_widgets`, палитра из `color_palette`. Тёмная тема включается только при
явной формулировке («тёмная тема», «dark theme») — «тёмно-синий акцент» в светлом
макете тёмной темой не считается.

Провайдер для `IMAGE_SOURCE=ai` задаётся в `IMAGE_PROVIDER`:

- `openai` — Images API через `OPENAI_BASE_URL` (model в `IMAGE_MODEL`);
- `kandinsky` — Kandinsky 3.1 (FusionBrain, Сбер), есть бесплатный тариф;
  нужны `KANDINSKY_CLIENT_ID` / `KANDINSKY_CLIENT_SECRET` из личного кабинета.

Дополнительно:

- ✅ **Строгая схема данных** — модель обязана вернуть ровно те ключи, что описаны в `config.py`
- ✅ **Устойчивый парсинг JSON** — снимаются ```` ```json ````-обёртки, вырезается объект, до 3 попыток с «исправляющим» промптом
- ✅ **Логирование** — консоль + `logs/app.log` (ротация 1 МБ × 3) на каждом этапе
- ✅ **Понятные ошибки** — вместо трейсбеков пользователь видит причину и подсказку
- ✅ **Изображение в PDF через `data:` URI** — не ломается на относительных путях
- ✅ **MOCK-режим** — проверка вёрстки без трат на API

---

## Структура проекта

```
ai-report-generator/
├── main.py                     # CLI: транскрибация -> PDF
├── bot.py                      # Telegram-бот (python-telegram-bot 20+)
├── pipeline.py                 # сквозной сценарий, общий для CLI и бота
├── config.py                   # env, пути, реестр типов отчётов и их схемы
├── utils/
│   ├── ai_processor.py         # LLM: промпты, парсинг JSON, валидация, ретраи
│   ├── pdf_generator.py        # Jinja2 -> HTML -> PDF (WeasyPrint)
│   ├── image_generator.py      # генерация изображений (gpt-image-1 / dall-e-3)
│   └── logger.py               # единое логирование
├── templates/
│   ├── base.html               # общий каркас и стили (A4, @page, нумерация страниц)
│   ├── brief.html
│   ├── meeting.html
│   └── concept.html
├── examples/
│   ├── transcript_brief.txt    # пример: звонок с заказчиком
│   ├── transcript_meeting.txt  # пример: рабочая встреча
│   ├── transcript_concept.txt  # пример: обсуждение дизайна
│   └── mock/                   # готовые JSON для MOCK-режима
│       ├── brief.json
│       ├── meeting.json
│       └── concept.json
├── scripts/
│   ├── extract_docx.py         # утилита: текст + картинки из .docx в порядке документа
│   └── make_mock_dashboard.py  # рисует демо-макет дашборда (PNG) без image-API
├── reports/                    # готовые PDF (в git не попадают)
├── logs/                       # app.log
├── output/images/              # сгенерированные изображения
├── .env.example                # шаблон конфигурации
└── requirements.txt
```

---

## Установка

```powershell
# 1. Виртуальное окружение
python -m venv .venv
.\.venv\Scripts\activate

# 2. Зависимости
pip install -r requirements.txt

# 3. Конфигурация
copy .env.example .env
# затем откройте .env и впишите OPENAI_API_KEY (и TELEGRAM_BOT_TOKEN, если нужен бот)
```

WeasyPrint на Windows требует библиотеки Pango/Cairo. В актуальных версиях (>= 62) они
приезжают вместе с wheel-пакетом, поэтому отдельная установка GTK обычно не нужна.
Если при импорте появляется ошибка про `libgobject`, установите
[GTK3 Runtime](https://github.com/tschoonj/GTK-for-Windows-Runtime-Environment-Installer/releases).

---

## Запуск: командная строка

```powershell
# список типов отчётов
python main.py --list

# бриф по звонку
python main.py examples/transcript_brief.txt --type brief

# протокол встречи
python main.py examples/transcript_meeting.txt -t meeting

# концепт дизайна (без платной генерации картинки)
python main.py examples/transcript_concept.txt -t concept --no-image

# проверка вёрстки без обращения к API
python main.py examples/transcript_brief.txt -t brief --mock --preview

# нарисовать тестовый макет дашборда (PNG) без image-API
python scripts/make_mock_dashboard.py

# интерактивный режим (если не указать --type и путь)
python main.py
```

Готовый файл появляется в `reports/`:
`report_<тип>_<клиент/проект>_<ГГГГ-ММ-ДД_ЧЧ-ММ>.pdf`

Коды возврата: `0` — успех, `1` — ошибка обработки, `2` — проблема с входным файлом.

---

## Запуск: Telegram-бот

```powershell
# в .env должен быть TELEGRAM_BOT_TOKEN от @BotFather
python bot.py
```

Сценарий:

1. `/start` → выбор типа отчёта кнопками
2. Отправить `.txt` с транскрибацией (или текст сообщением)
3. Бот показывает прогресс: извлечение данных → генерация изображения → сборка PDF
4. Присылает готовый PDF-файл

Команды: `/start`, `/type`, `/help`.

> **`Conflict: terminated by other getUpdates request`** — это не ошибка кода.
> Telegram разрешает только один активный polling на токен: где-то уже запущен
> второй экземпляр `bot.py`. Остановите его (Ctrl+C), при необходимости проверьте
> висящие процессы: `Get-Process python`. Скрипт выводит это предупреждение одной
> строкой, без стектрейса.

---

## Конфигурация (.env)

| Переменная | Назначение | По умолчанию |
|---|---|---|
| `OPENAI_API_KEY` | ключ API (обязательно) | — |
| `OPENAI_BASE_URL` | адрес OpenAI-совместимого API | `https://api.openai.com/v1` |
| `TEXT_MODEL` | модель извлечения данных | `gpt-4o-mini` |
| `IMAGE_MODEL` | модель генерации изображений | `gpt-image-1` |
| `TELEGRAM_BOT_TOKEN` | токен бота | — |
| `LOG_LEVEL` | `DEBUG` / `INFO` / `WARNING` / `ERROR` | `INFO` |
| `MOCK_MODE` | `1` — не обращаться к LLM | `0` |

Поддерживается любой OpenAI-совместимый шлюз, например ProxyAPI:
`OPENAI_BASE_URL=https://api.proxyapi.ru/openai/v1`.

---

## Как добавить новый тип отчёта

1. Добавьте запись в `REPORT_TYPES` в `config.py` — поля и подсказки для модели.
2. Создайте `templates/<имя>.html` (наследуется от `base.html`).
3. При необходимости положите `examples/mock/<имя>.json` для MOCK-режима.

Больше ничего менять не нужно: промпт, валидация, CLI-меню и кнопки бота
подхватывают новый тип автоматически.

---

## Технические решения

Два места, на которых обычно ломаются подобные генераторы, закрыты явно:

- **JSON от модели**: `extract_json()` + `normalize_data()` + `validate_data()` + повторный
  запрос с описанием ошибки. Модель может вернуть «почти-JSON», лишние ключи или неполную
  схему — пайплайн это переживает и не отдаёт пользователю трейсбек.
- **Изображение в PDF**: файл не передаётся в HTML путём — картинка встраивается как
  `data:image/png;base64,...`, поэтому PDF всегда самодостаточен и не зависит от
  рабочей директории.

---

## Замечания по расходам

Генерация изображений у всех провайдеров платная. Для проверки вёрстки используйте
`--no-image` (CLI) или `MOCK_MODE=1` — оба режима не тратят квоту.

Если нужно посмотреть отчёт **с картинкой**, но без затрат, нарисуйте тестовый макет
локально и подставьте его напрямую:

```powershell
python scripts/make_mock_dashboard.py           # -> output/images/concept_mock.png

python -c "from utils.ai_processor import load_mock; from utils.pdf_generator import generate_report; print(generate_report('concept', load_mock('concept'), image_path='output/images/concept_mock.png'))"
```
