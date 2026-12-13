"""Локальная отрисовка макета дашборда (PIL) — без обращения к image-API.

Зачем: генеративные модели уверенно рисуют интерфейс, но кириллицу ломают —
вместо «ВЫРУЧКА» выходит «Ы». Поэтому для отчётов на русском макет собирается
кодом, а данные берутся из ответа модели:

  * название        <- project
  * подписи KPI     <- kpi_widgets
  * палитра, тема   <- color_palette + style_description (тёмная/светлая, акцент)
  * тип графика     <- layout / style_description (по часам или по месяцам)
  * вид таблицы     <- layout (машины или объекты)
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1400, 640
FONTS_DIR = Path("C:/Windows/Fonts")

LIGHT = {
    "bg": "#F8FAFC",
    "card": "#FFFFFF",
    "border": "#E2E8F0",
    "ink": "#0F172A",
    "muted": "#64748B",
    "faint": "#94A3B8",
    "row": "#F1F5F9",
    "accent": "#1E3A8A",
    "accent_text": "#1E3A8A",
    "neg": "#B91C1C",
    "pos": "#15803D",
    "chip": "#EFF6FF",
    "pill_late_bg": "#FEE2E2", "pill_late_fg": "#B91C1C",
    "pill_wait_bg": "#FEF9C3", "pill_wait_fg": "#A16207",
    "pill_ok_bg": "#DCFCE7", "pill_ok_fg": "#15803D",
    "logo_fg": "#FFFFFF",
}

DARK = {
    "bg": "#0F172A",
    "card": "#1E293B",
    "border": "#334155",
    "ink": "#F8FAFC",
    "muted": "#CBD5E1",
    "faint": "#94A3B8",
    "row": "#273449",
    "accent": "#F97316",
    "accent_text": "#FDBA74",
    "neg": "#F87171",
    "pos": "#4ADE80",
    "chip": "#334155",
    "pill_late_bg": "#4C1D1D", "pill_late_fg": "#FCA5A5",
    "pill_wait_bg": "#4A3A11", "pill_wait_fg": "#FCD34D",
    "pill_ok_bg": "#14432A", "pill_ok_fg": "#86EFAC",
    "logo_fg": "#0F172A",
}

DEFAULT_KPIS = ["ВЫРУЧКА", "ЗАДОЛЖЕННОСТЬ", "КРЕДИТОРКА", "КАССОВЫЙ РАЗРЫВ"]
DEFAULT_VALUES = ["48,2 млн ₽", "12,7 млн ₽", "9,4 млн ₽", "−2,1 млн ₽"]
DEFAULT_DELTAS = [
    ("▲ 6,1% к прошлому месяцу", "pos"),
    ("▲ 4,3% рост", "neg"),
    ("▼ 2,0% снижение", "pos"),
    ("▲ риск 14 дней", "neg"),
]

_ACCENT_WORDS = ("акцент", "основн", "фирменн", "primary", "оранж", "син", "бирюз", "фиолет")
_NEG_WORDS = ("негатив", "красн", "отриц", "danger", "тревог", "просроч")
_POS_WORDS = ("позитив", "зелён", "зелен", "успех", "success")


# ---------------------------------------------------------------------------
#  Тема
# ---------------------------------------------------------------------------

def _luminance(hex_color: str) -> float:
    value = hex_color.lstrip("#")
    if len(value) != 6:
        return 0.5
    r, g, b = (int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _mix(hex_color: str, other: str, ratio: float) -> str:
    """Смешать два цвета (ratio=0 -> первый, 1 -> второй)."""
    a, b = hex_color.lstrip("#"), other.lstrip("#")
    if len(a) != 6 or len(b) != 6:
        return hex_color
    out = []
    for i in (0, 2, 4):
        ca, cb = int(a[i:i + 2], 16), int(b[i:i + 2], 16)
        out.append(f"{round(ca + (cb - ca) * ratio):02x}")
    return "#" + "".join(out)


def _is_dark_theme(style_description: str) -> bool:
    """Тёмная тема — только если это сказано явно.

    Важно не путать с «тёмно-синий акцент»: такой цвет встречается в светлых
    макетах, и раньше из-за него весь отчёт становился тёмным.
    """
    style = (style_description or "").lower()
    explicit = re.search(
        r"т[её]мн\w*\s+(тем|фон|режим|оформл|интерфейс|палитр|цвет)"
        r"|dark\s+(theme|mode|background|ui|palette)"
        r"|ночн\w*\s+смен",
        style,
    )
    return bool(explicit)


def build_theme(style_description: str, color_palette: list[str] | None) -> tuple[dict, bool]:
    """Собрать палитру макета. Возвращает (цвета, тёмная_ли_тема)."""
    is_dark = _is_dark_theme(style_description)

    theme = dict(DARK if is_dark else LIGHT)

    for item in color_palette or []:
        text = str(item).lower()
        match = re.search(r"#([0-9a-fA-F]{6})\b", text)
        if not match:
            continue
        hex_color = f"#{match.group(1)}"
        if any(word in text for word in _ACCENT_WORDS):
            theme["accent"] = hex_color
        elif any(word in text for word in _NEG_WORDS):
            theme["neg"] = hex_color
        elif any(word in text for word in _POS_WORDS):
            theme["pos"] = hex_color

    # тонкая полоса/маркер может быть любой яркости, а вот текст — читаемым,
    # поэтому для текста при необходимости притемняем/осветляем акцент
    if is_dark:
        theme["accent_text"] = _mix(theme["accent"], "#FFFFFF", 0.35)
    else:
        theme["accent_text"] = theme["accent"] if _luminance(theme["accent"]) < 0.55 else _mix(theme["accent"], "#000000", 0.45)

    return theme, is_dark


# ---------------------------------------------------------------------------
#  Разбор смысловых подсказок из ответа модели
# ---------------------------------------------------------------------------

def _is_hourly(text: str) -> bool:
    text = (text or "").lower()
    return any(word in text for word in ("по часам", "часов", "смен", "hourly"))


def _is_machines(text: str) -> bool:
    text = (text or "").lower()
    return any(word in text for word in ("машин", "транспорт", "выезд", "рейс"))


# ---------------------------------------------------------------------------
#  Шрифты
# ---------------------------------------------------------------------------

def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    for candidate in (name, "segoeui.ttf"):
        path = FONTS_DIR / candidate
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def _fit_text(draw, text: str, max_width: int, bold: bool = False,
              start_size: int = 13, min_size: int = 8) -> ImageFont.FreeTypeFont:
    """Подобрать размер шрифта, чтобы текст влез в блок."""
    for size in range(start_size, min_size - 1, -1):
        f = _font("segoeuib.ttf" if bold else "segoeui.ttf", size)
        box = draw.textbbox((0, 0), text, font=f)
        if box[2] - box[0] <= max_width:
            return f
    return _font("segoeuib.ttf" if bold else "segoeui.ttf", min_size)


def _overlap(a: tuple, b: tuple) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


# ---------------------------------------------------------------------------
#  Отрисовка
# ---------------------------------------------------------------------------

def draw_dashboard(
    out_path: str | Path,
    *,
    title: str = "Сводка по объектам",
    subtitle: str = "Демонстрационный макет · данные условные",
    kpis: list[str] | None = None,
    color_palette: list[str] | None = None,
    style_description: str = "",
    hints: str = "",
) -> Path:
    """Нарисовать макет дашборда и сохранить PNG."""
    theme, is_dark = build_theme(style_description, color_palette)
    c = theme
    labels = [str(k).upper()[:26] for k in (kpis or DEFAULT_KPIS)][:4]
    while len(labels) < 4:
        labels.append(DEFAULT_KPIS[len(labels)])

    hourly = _is_hourly(hints) or _is_hourly(style_description)
    machines = _is_machines(hints)

    # Значения-заглушки подбираем под смысл экрана
    if machines or hourly:
        values = ["126", "48", "3", "82%"]
        deltas = [
            ("▲ 12 к прошлой смене", "pos"),
            ("▼ 5 шт. остатка", "pos"),
            ("▲ 2 рейса", "neg"),
            ("▲ загрузка 82%", "neg"),
        ]
    else:
        values = DEFAULT_VALUES
        deltas = DEFAULT_DELTAS

    img = Image.new("RGB", (W, H), c["bg"])
    d = ImageDraw.Draw(img)

    f_cap = _font("segoeui.ttf", 12)
    f_logo = _font("segoeuib.ttf", 17)
    f_sub = _font("segoeui.ttf", 14)
    f_section = _font("segoeuib.ttf", 14)
    f_cell = _font("segoeui.ttf", 15)
    f_pill = _font("segoeuib.ttf", 12)
    f_axis = _font("segoeui.ttf", 12)

    def card(box, radius=14):
        d.rounded_rectangle(box, radius=radius, fill=c["card"], outline=c["border"], width=1)

    # ---------------- сайдбар ----------------
    card((24, 24, 284, H - 24))
    d.rounded_rectangle((48, 48, 78, 78), radius=8, fill=c["accent"])
    d.text((56, 56), "AI", font=f_logo, fill=c["logo_fg"])
    d.text((90, 57), "ПОРТАЛ", font=f_logo, fill=c["accent_text"])

    side_title = "МАШИНЫ" if machines else "ОБЪЕКТЫ"
    d.text((48, 108), side_title, font=f_cap, fill=c["faint"])
    items = [("Все " + side_title.lower(), "12", True), ("Группа 1", "4", False),
             ("Группа 2", "3", False), ("Группа 3", "2", False)]
    y = 134
    for name, count, active in items:
        if active:
            d.rounded_rectangle((40, y - 6, 268, y + 26), radius=8, fill=c["chip"])
        d.text((52, y), name, font=f_cell, fill=c["accent_text"] if active else c["muted"])
        d.text((240, y + 2), count, font=f_axis, fill=c["faint"])
        y += 38

    d.text((48, y + 16), "ПЕРИОД", font=f_cap, fill=c["faint"])
    y += 42
    for name, active in (("Текущая дата", True), ("Конец месяца", False)):
        if active:
            d.rounded_rectangle((40, y - 6, 268, y + 26), radius=8, fill=c["chip"])
        d.text((52, y), name, font=f_cell, fill=c["accent_text"] if active else c["muted"])
        y += 38

    # ---------------- заголовок ----------------
    d.text((316, 34), title,
           font=_fit_text(d, title, 700, bold=True, start_size=30, min_size=18), fill=c["ink"])
    d.text((316, 76), subtitle, font=f_sub, fill=c["faint"])

    periods = ["Смена", "Сутки", "Неделя"] if hourly else ["Неделя", "Месяц", "Квартал"]
    active_period = periods[0] if hourly else periods[1]
    px = W - 40 - 292
    for p in periods:
        box = (px, 40, px + 88, 76)
        if p == active_period:
            d.rounded_rectangle(box, radius=8, fill=c["accent"])
            color = c["logo_fg"]
        else:
            d.rounded_rectangle(box, radius=8, fill=c["card"], outline=c["border"], width=1)
            color = c["muted"]
        d.text((px + 18, 51), p, font=f_cap, fill=color)
        px += 96

    # ---------------- KPI ----------------
    x0, y0, gap = 316, 112, 14
    cw = (W - 40 - x0 - gap * 3) // 4
    for i, label in enumerate(labels):
        x = x0 + i * (cw + gap)
        card((x, y0, x + cw, y0 + 108))
        d.rectangle((x, y0 + 14, x + 3, y0 + 94), fill=c["neg"] if i == 3 else c["accent"])
        d.text((x + 20, y0 + 16), label,
               font=_fit_text(d, label, cw - 40, start_size=12, min_size=9), fill=c["muted"])
        d.text((x + 20, y0 + 42), values[i],
               font=_fit_text(d, values[i], cw - 40, bold=True, start_size=30, min_size=16),
               fill=c["ink"])
        delta, tone = deltas[i]
        d.text((x + 20, y0 + 84), delta,
               font=_fit_text(d, delta, cw - 40, start_size=11, min_size=8), fill=c[tone])

    # ---------------- график ----------------
    chart = (316, 236, 940, H - 24)
    card(chart)
    chart_title = "ОТГРУЗКИ ПО ЧАСАМ" if hourly else "ДИНАМИКА ПО МЕСЯЦАМ"
    chart_hint = ("Пик нагрузки отмечен · штук в час" if hourly
                  else "Выручка (сплошная) и задолженность (пунктир), млн ₽")
    d.text((340, 256), chart_title, font=f_section, fill=c["accent_text"])
    d.text((340, 278), chart_hint,
           font=_fit_text(d, chart_hint, 560, start_size=12, min_size=9), fill=c["faint"])

    gx0, gy0, gx1, gy1 = 340, 310, 916, 552
    for i in range(5):
        gy = gy0 + i * (gy1 - gy0) / 4
        d.line((gx0, gy, gx1, gy), fill=c["border"], width=1)

    main_series = ([0.18, 0.15, 0.22, 0.45, 0.52, 0.60, 0.58, 0.55, 0.62, 0.71, 0.66, 0.40]
                   if hourly else
                   [0.42, 0.50, 0.46, 0.62, 0.58, 0.71, 0.68, 0.82, 0.78, 0.92])
    second_series = None if hourly else [0.28, 0.32, 0.36, 0.38, 0.45, 0.49, 0.55, 0.59, 0.65, 0.70]

    def pts(values):
        n = len(values) - 1
        return [(gx0 + i * (gx1 - gx0) / n, gy1 - v * (gy1 - gy0)) for i, v in enumerate(values)]

    if second_series is not None:
        dashed = pts(second_series)
        for i in range(len(dashed) - 1):
            x_start, y_start = dashed[i]
            x_end, y_end = dashed[i + 1]
            mid = ((x_start + x_end) / 2, (y_start + y_end) / 2)
            d.line((x_start, y_start, mid[0], mid[1]), fill=c["neg"], width=2)

    d.line(pts(main_series), fill=c["accent"], width=4, joint="curve")

    if hourly:
        peak = max(range(len(main_series)), key=lambda i: main_series[i])
        px_peak, py_peak = pts(main_series)[peak]
        d.ellipse((px_peak - 6, py_peak - 6, px_peak + 6, py_peak + 6), fill=c["accent"])
        d.text((px_peak - 28, py_peak - 30), "ПИК", font=f_cap, fill=c["accent_text"])
        ticks = ["00", "04", "08", "12", "16", "20"]
    else:
        ticks = ["мар", "май", "июл", "сен", "ноя"]

    step = (gx1 - gx0) / (len(ticks) - 1)
    for i, label in enumerate(ticks):
        d.text((gx0 + i * step - 8, gy1 + 14), label, font=f_axis, fill=c["faint"])

    # ---------------- таблица ----------------
    table = (956, 236, W - 24, H - 24)
    card(table)
    if machines:
        t_title, t_hint = "МАШИНЫ", "Статус и время выезда"
        headers = ("МАШИНА", "ВЫЕЗД", "СТАТУС")
        rows = [
            ("А123ВС", "—", "просрочка", "late"),
            ("В456ЕК", "14:20", "на погрузке", "wait"),
            ("С789МН", "15:05", "в графике", "ok"),
            ("Е321ОР", "16:40", "в графике", "ok"),
            ("К654ТУ", "18:10", "в графике", "ok"),
        ]
    else:
        t_title, t_hint = "СТАТУС ОПЛАТ", "Топ объектов по задолженности"
        headers = ("ОБЪЕКТ", "ДОЛГ", "СТАТУС")
        rows = [
            ("Объект 1", "5,4", "просрочка", "late"),
            ("Объект 2", "3,1", "ожидание", "wait"),
            ("Объект 3", "2,2", "ожидание", "wait"),
            ("Объект 4", "1,3", "в графике", "ok"),
            ("Объект 5", "0,7", "в графике", "ok"),
        ]

    d.text((980, 256), t_title, font=f_section, fill=c["accent_text"])
    d.text((980, 278), t_hint, font=f_axis, fill=c["faint"])

    d.text((980, 306), headers[0], font=f_axis, fill=c["muted"])
    d.text((1200, 306), headers[1], font=f_axis, fill=c["muted"])
    d.text((1288, 306), headers[2], font=f_axis, fill=c["muted"])
    d.line((980, 328, W - 48, 328), fill=c["border"], width=1)

    ry = 342
    for name, value_text, pill_text, tone in rows:
        d.text((980, ry), name, font=f_cell, fill=c["ink"])
        d.text((1200, ry), value_text,
               font=_fit_text(d, value_text, 70, start_size=15, min_size=11), fill=c["ink"])

        box = d.textbbox((0, 0), pill_text, font=f_pill)
        pw = box[2] - box[0] + 20
        d.rounded_rectangle((1288, ry - 3, 1288 + pw, ry + 19), radius=9, fill=c[f"pill_{tone}_bg"])
        d.text((1298, ry + 1), pill_text, font=f_pill, fill=c[f"pill_{tone}_fg"])
        d.line((980, ry + 32, W - 48, ry + 32), fill=c["row"], width=1)
        ry += 42

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def draw_dashboard_for_concept(data: dict, out_dir: str | Path) -> Path:
    """Собрать макет из данных отчёта «концепт»."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"concept_mock_{time.strftime('%Y-%m-%d_%H-%M-%S')}.png"

    layout = data.get("layout") or []
    hints = " ".join(str(x) for x in layout) + " " + str(data.get("audience") or "")

    title = str(data.get("project") or "Сводка по объектам")
    title = re.split(r"\s+[—-]\s+", title)[0].strip() or "Сводка по объектам"

    return draw_dashboard(
        out,
        title=title[:44],
        subtitle="Макет по описанию концепции · данные условные",
        kpis=data.get("kpi_widgets") or None,
        color_palette=data.get("color_palette") or None,
        style_description=str(data.get("style_description") or ""),
        hints=hints,
    )
