"""Спарклайн подписчиков: точки истории → координаты для inline-SVG.

Клиентского JS на страницах нет по решению об архитектуре, поэтому график
рисуется на сервере обычным `<path>`. Это не расчёт метрики: сами точки уже
посчитаны сборщиком, здесь только перевод чисел в координаты картинки.

Меньше трёх точек — графика нет вовсе (спека): пустой график хуже отсутствующего.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

WIDTH, HEIGHT, PAD = 900, 150, 26
MIN_POINTS = 3

# Линия живёт не по всей рабочей полосе, а с отступами от её краёв: воздух
# сверху, чтобы пик не упирался в рамку, и подложка снизу, чтобы даже
# плоский ряд не касался дна заливки (T-107).
_LINE_TOP_FRAC = 0.10
_LINE_BOTTOM_FRAC = 0.35

# Минимальный размах шкалы: без него доли процента растягиваются на всю
# полосу линии и читаются как обвал (T-107). Доля от максимума ряда,
# применяется симметрично вокруг середины фактического размаха.
_MIN_SPAN_FRAC = 0.03


@dataclass(frozen=True)
class Sparkline:
    line: str
    area: str
    first_date: date
    last_date: date
    minimum: int
    maximum: int

    @property
    def flat(self) -> bool:
        """Размах истории меньше `_MIN_SPAN_FRAC` от максимума (T-146).

        Мини-график карточки такой ряд не рисует: шкала растянута до того же
        минимального размаха, и линия выходит ровной полосой без смысла. Это
        геометрия картинки, а не метрика, поэтому флаг здесь, а не в слое."""
        return self.maximum - self.minimum < _MIN_SPAN_FRAC * self.maximum


def sparkline(history: list[dict]) -> Sparkline | None:
    points = [(row["point_date"], row["subscribers"]) for row in history
              if row.get("subscribers")]
    if len(points) < MIN_POINTS:
        return None

    values = [v for _, v in points]
    low, high = min(values), max(values)

    scale_low, scale_high = low, high
    min_span = _MIN_SPAN_FRAC * high
    if high - low < min_span:
        center = (high + low) / 2
        scale_low, scale_high = center - min_span / 2, center + min_span / 2
    span = scale_high - scale_low

    step = (WIDTH - PAD * 2) / (len(points) - 1)
    line_top = PAD + _LINE_TOP_FRAC * (HEIGHT - PAD * 2)
    line_bottom = HEIGHT - PAD - _LINE_BOTTOM_FRAC * (HEIGHT - PAD * 2)

    def x(i: int) -> float:
        return PAD + i * step

    def y(v: int) -> float:
        return line_bottom - (v - scale_low) / span * (line_bottom - line_top)

    line = " ".join(
        f"{'M' if i == 0 else 'L'}{x(i):.1f},{y(v):.1f}" for i, (_, v) in enumerate(points))
    area = f"{line} L{x(len(points) - 1):.1f},{HEIGHT - PAD} L{x(0):.1f},{HEIGHT - PAD} Z"
    return Sparkline(line, area, points[0][0], points[-1][0], low, high)


# ── доля рекламы по неделям (T-213.6) ────────────────────────────────────────
# Только геометрия: точки и отрезки в координатах viewBox. SVG тянется по
# ширине блока, поэтому подписи в нём не рисуются, они стоят разметкой.
SHARE_WIDTH = 600
SHARE_HEIGHT = 140
_SHARE_PAD_X = 8
SHARE_PAD_Y = 9  # подписи шкалы стоят вровень с верхней и нижней линиями


@dataclass(frozen=True)
class ShareChart:
    line: str                              # "" если соединять нечего
    dots: list[tuple[str, date, float]]    # путь точки, неделя, доля в %
    marks: list[tuple[str, float, date]]   # путь пунктира, его место в %, дата
    top: int                               # верх шкалы, %; низ всегда 0
    first_week: date
    last_week: date


def _share_top(values: list[float]) -> int:
    ceiling = max(values, default=0) * 1.15
    step = 1 if ceiling <= 5 else 5 if ceiling <= 40 else 10
    return max(step, math.ceil(ceiling / step) * step)


def share_chart(weeks: list[dict], rule_days: list[date]) -> ShareChart | None:
    """График площадки по закрытым неделям, по возрастанию недели.

    Неделя без доли точки не даёт, и линия на ней рвётся. Пунктир смены правил
    стоит между неделей, закрытой до смены, и первой закрытой после."""
    if not weeks:
        return None
    top = _share_top([w["share"] for w in weeks if w["share"] is not None])
    count = len(weeks)

    def x(i: int) -> float:
        if count == 1:
            return SHARE_WIDTH / 2
        return _SHARE_PAD_X + i * (SHARE_WIDTH - _SHARE_PAD_X * 2) / (count - 1)

    def y(value: float) -> float:
        return SHARE_HEIGHT - SHARE_PAD_Y - value / top * (SHARE_HEIGHT - SHARE_PAD_Y * 2)

    line, dots, run = [], [], []
    for i, week in enumerate(weeks + [{"share": None}]):
        if week["share"] is None:
            if len(run) > 1:
                line.append("M" + " L".join(run))
            run = []
            continue
        at = f"{x(i):.1f},{y(week['share']):.1f}"
        run.append(at)
        dots.append((f"M{at} h0", week["week"], week["share"]))

    marks = []
    for day in rule_days:
        after = next((i for i, w in enumerate(weeks) if w["closed_on"] >= day), None)
        if after == 0:
            continue  # вся показанная история посчитана уже по новым правилам
        at = SHARE_WIDTH - _SHARE_PAD_X / 3 if after is None else (x(after - 1) + x(after)) / 2
        marks.append((f"M{at:.1f},0 V{SHARE_HEIGHT}", round(100 * at / SHARE_WIDTH, 1), day))

    return ShareChart(" ".join(line), dots, marks, top,
                      weeks[0]["week"], weeks[-1]["week"])
