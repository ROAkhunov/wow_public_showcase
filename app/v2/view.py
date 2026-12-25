"""Слова и форматы нового фронта. Шаблоны печатают готовое.

Правила показа — `docs/showcase-spec-live-site.md`, раздел «Новый фронт»: прочерк
вместо нуля, просмотры рекламы приблизительно, прирост со знаком, «не нашли»
вместо нуля рекламодателей.
"""
from __future__ import annotations

import math
from datetime import date, datetime
from urllib.parse import quote

from app import texts as tx
from app.format import MONTHS, NBSP, num, plural
from app.links import wow_url
from app.settings import PLATFORM_CODES, PLATFORM_NAMES

MINUS = "−"
IN_PLATFORM = {"tg": "в Telegram", "vk": "во ВКонтакте", "max": "в MAX", "yt": "на YouTube"}
FOR_PLATFORM = {"tg": "для Telegram", "vk": "для ВКонтакте", "max": "для MAX", "yt": "для YouTube"}
SHORT_MONTHS = ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")

#: «каналов про …» — винительный падеж. Нет темы в словаре — «в теме „…“».
ABOUT = {
    "новости-и-сми": "про новости и СМИ", "региональные": "с региональными новостями",
    "хобби-отдых-и-развлечения": "про хобби, отдых и развлечения",
    "дети-семья-и-отношения": "про детей, семью и отношения", "мода-и-шопинг": "про моду и шопинг",
    "юмор-и-мемы": "с юмором и мемами", "образ-жизни": "про образ жизни",
    "работа-и-вакансии": "про работу и вакансии", "еда-и-кафе": "про еду и кафе",
    "туризм-и-путешествия": "про туризм и путешествия", "образование": "про образование",
    "бизнес": "про бизнес", "красота-и-косметика": "про красоту и косметику",
    "здоровье-и-медицина": "про здоровье и медицину", "искусство-и-культура": "про искусство и культуру",
    "игры": "про игры", "рукоделие-и-полезные-советы": "про рукоделие и полезные советы",
    "спорт": "про спорт", "мотивация-и-саморазвитие": "про мотивацию и саморазвитие",
    "наука-и-технологии": "про науку и технологии", "сфера-ит": "про ИТ", "психология": "про психологию",
    "историческое-и-познавательное": "про историю и познавательное",
    "скидки-и-акции": "про скидки и акции", "театр-кино-и-аниме": "про театр, кино и аниме",
    "дизайн-интерьеров-дом-и-сад": "про интерьер, дом и сад", "автомобили": "про автомобили",
    "экономика-и-финансы": "про экономику и финансы", "книги-и-чтение": "про книги и чтение",
    "строительство-и-ремонт": "про строительство и ремонт", "дизайн-и-фотография": "про дизайн и фотографию",
    "маркетинг": "про маркетинг", "политика": "про политику", "животные": "про животных",
    "музыка-и-танцы": "про музыку и танцы", "инвестиции": "про инвестиции",
    "фитнес-тренировки-и-медитация": "про фитнес, тренировки и медитацию",
    "юриспруденция": "про право и юристов", "магия-и-эзотерика": "про магию и эзотерику",
    "недвижимость": "про недвижимость", "жизнь-за-границей": "про жизнь за границей",
    "религия": "про религию",
}


# ── числа и даты ─────────────────────────────────────────────────────────────

def _dec(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def short(value) -> str:
    """«18 545», от 100 тыс. «110 тыс.», от миллиона «1,1 млн»."""
    if value is None:
        return "—"
    n = abs(value)
    sign = MINUS if value < 0 else ""
    if n >= 999_500:
        text = _dec(n / 1_000_000)
        return f"{sign}{text.removesuffix(',0')}{NBSP}млн"
    if n >= 100_000:
        return f"{sign}{round(n / 1000)}{NBSP}тыс."
    return sign + num(round(n))


def about(value) -> str:
    """Приблизительное число для рекламы: «9 тыс.», «1,3 тыс.», «540»."""
    n = int(value)
    if n >= 999_500:
        return short(n)
    if n >= 9_950:
        return f"{round(n / 1000)}{NBSP}тыс."
    if n >= 1_000:
        return f"{_dec(n / 1000).removesuffix(',0')}{NBSP}тыс."
    return str(round(n, -1) if n >= 100 else n)


def percent(value) -> str:
    """Доля: «7,3%», от ста целым."""
    if value is None:
        return "—"
    return f"{num(round(value))}%" if value >= 99.95 else f"{_dec(value)}%"


def share(value) -> str:
    return "—" if value is None else f"{round(value)}%"


def signed(value) -> str:
    """Прирост со знаком; выведенный ноль без знака."""
    if value is None:
        return "—"
    shown = _dec(abs(value))
    if shown == "0,0":
        return "0%"
    return f"{'+' if value > 0 else MINUS}{shown}%"


def delta(value) -> str:
    if value is None:
        return "—"
    return ("+" if value > 0 else "") + short(value)


def grow_class(value) -> str:
    """Зелёный от +10%, красный от −5%, между ними обычный текст."""
    return "" if value is None else "good" if value >= 10 else "bad" if value <= -5 else ""


def as_date(value) -> date | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    return value.date() if isinstance(value, datetime) else value


def day(value) -> str:
    """«18 декабря»; прошлый год — с годом."""
    d = as_date(value)
    if not d:
        return "—"
    tail = f" {d.year}" if d.year != date.today().year else ""
    return f"{d.day} {MONTHS[d.month - 1]}{tail}"


def day_short(value) -> str:
    d = as_date(value)
    return f"{d.day} {SHORT_MONTHS[d.month - 1]}" if d else "—"


def times(k: float) -> str:
    """Во сколько раз: «в 2,3 раза», «в 20 раз», «в полтора раза»."""
    if k < 1.75:
        return "в полтора раза"
    if k < 9.5:
        shown = _dec(k).removesuffix(",0")
        return f"в {shown} {'раза' if ',' in shown else plural(int(shown), 'раз', 'раза', 'раз')}"
    n = round(k)
    return f"в {num(n)} {plural(n, 'раз', 'раза', 'раз')}"


# ── адреса ───────────────────────────────────────────────────────────────────

def channel_url(row: dict) -> str:
    return f"/{row['platform']}/{quote(row['uname'], safe='')}"


def topic_url(slug: str, platform: str | None = None) -> str:
    return f"/category/{quote(slug, safe='')}" + (f"/{platform}" if platform else "")


def city_url(slug: str, platform: str | None = None) -> str:
    return f"/city/{quote(slug, safe='')}" + (f"/{platform}" if platform else "")


def order_url(row: dict, place: str) -> str:
    return wow_url(row["slug"], f"v2_{place}", row["blogger_id"])


# ── строка таблицы ───────────────────────────────────────────────────────────

def bar(rate: float | None, usual: float | None) -> dict | None:
    """Полоса «Видят пост»: 24 точки — вдвое, край — в четыре раза и больше."""
    if not rate or not usual:
        return None
    k = rate / usual
    raw = 24 * math.log2(k)
    width = 0 if abs(k - 1) <= 0.05 else max(4, min(48, round(abs(raw))))
    return dict(low=raw < 0, width=width, left=48 - width if raw < 0 else 48,
                cut=None if abs(raw) <= 48 else 6 if raw < 0 else 88,
                tip=f"Пост видят {percent(rate)} подписчиков, обычно {percent(usual)}")


def initials(name: str) -> str:
    letters = [ch for ch in name if ch.isalnum()]
    return "".join(letters[:2]).upper() or "·"


def row(r: dict, usual: dict, place: str = "table") -> dict:
    """Всё, что печатает строка таблицы. `usual` — обычные показатели площадок."""
    norm = usual.get(r["platform"]) or {}
    who = " · ".join(filter(None, ("@" + r["username"], r["city"], r["readers"] or r["about"])))
    return dict(
        r, url=channel_url(r), code=PLATFORM_CODES[r["platform"]], who=who, initials=initials(r["name"]),
        views_shown=short(r["views"]), ad_shown=about(r["views_ad"]) if r["views_ad"] else None,
        rate_shown=percent(r["rate"]), bar=bar(r["rate"], norm.get("rate")),
        over=bool(r["rate"] and r["rate"] > 100), subs_shown=short(r["subs"]),
        grow_shown=signed(r["g90"]), grow_class=grow_class(r["g90"]),
        ret_shown=f"{r['ret']} {plural(r['ret'], 'вернулась', 'вернулись', 'вернулись')}" if r["ret"] else None,
        order=order_url(r, place) if r["slug"] else None)


def table(rows: list[dict], usual: dict, *, default_order: bool = False, place: str = "table",
          previous_tier: int | None = None) -> list[dict]:
    """Строки таблицы. Перед первым каналом, который заказать нельзя, — разделитель."""
    out, before = [], previous_tier
    for r in rows:
        item = row(r, usual, place)
        item["divider"] = default_order and r["tier"] == 2 and before is not None and before < 2
        before = r["tier"]
        out.append(item)
    return out


# ── заголовок подбора ────────────────────────────────────────────────────────

def topic_about(topic: dict) -> str:
    return ABOUT.get(topic["slug"]) or f"в теме «{topic['name']}»"


def heading(total: int, *, platform: str | None, city: dict | None, topic: dict | None) -> str:
    """«каналов Казани про еду и кафе на YouTube»: число печатается отдельно."""
    parts = [plural(total, "канал", "канала", "каналов")]
    if city:
        parts.append(city["name_gen"])
    if topic:
        parts.append(topic_about(topic))
    if platform:
        parts.append(IN_PLATFORM[platform])
    return " ".join(parts)


# ── страница канала ──────────────────────────────────────────────────────────

def _versus(value, base, higher="выше", lower="ниже", tail="") -> tuple[str, str]:
    """(вывод словами, класс). Разница до 15% — «как обычно»."""
    if not value or not base:
        return "", "dim"
    k = value / base
    if 1 / 1.15 <= k <= 1.15:
        return f"как обычно {tail}".strip(), "dim"
    if k > 1:
        word = f"{times(k)} {higher}" if k >= 1.45 else higher
        return f"{word}, чем {tail}".strip(), "good"
    word = f"{times(1 / k)} {lower}" if 1 / k >= 1.45 else lower
    return f"{word}, чем {tail}".strip(), "dim"


def _growth_verdict(value, usual) -> str:
    if value is None or usual is None:
        return ""
    gap = value - usual
    if abs(gap) <= 0.3:
        return "как у обычного канала"
    if value < 0 and gap < 0:
        return "теряет быстрее обычного"
    if value < 0:
        return "теряет медленнее обычного"
    return "растёт быстрее обычного" if gap > 0 else "растёт медленнее обычного"


def market(c: dict, topic: dict | None, in_topic: dict, in_platform: dict) -> dict:
    """Таблица «Сравнение с рынком»: канал, тема на той же площадке, вся площадка."""
    pf = c["platform"]
    base, where = ((in_topic, "в теме") if in_topic.get("views") else
                   (in_platform, IN_PLATFORM[pf]))
    lines = []

    def add(name, value, theme, whole, verdict="", cls="dim"):
        lines.append(dict(name=name, value=value, topic=theme if theme != "—" else None,
                          platform=whole if whole != "—" else None, verdict=verdict, cls=cls))

    if c["views"] is not None:
        add("Просмотров у обычного поста", short(c["views"]), short(in_topic.get("views")),
            short(in_platform.get("views")), *_versus(c["views"], base.get("views"), tail=where))
        if c["views_ad"]:
            k = c["views"] / c["views_ad"] or None
            verdict = ("" if k is None else "почти как у обычного поста" if 0.87 <= k <= 1.15 else
                       f"{times(k) if k >= 1.45 else 'немного'} меньше, чем у обычного поста" if k > 1 else
                       f"{times(1 / k) if 1 / k >= 1.45 else 'немного'} больше, чем у обычного поста")
            add("Просмотров у рекламного поста", "≈" + about(c["views_ad"]),
                short(in_topic.get("views_ad")), short(in_platform.get("views_ad")), verdict)
        if c["rate"] is not None:
            add("Видят пост, % подписчиков", percent(c["rate"]), percent(in_topic.get("rate")),
                percent(in_platform.get("rate")),
                *_versus(c["rate"], in_platform.get("rate"), tail="обычно " + IN_PLATFORM[pf]))
            lines[-1]["verdict"] = lines[-1]["verdict"].replace("как обычно обычно", "как обычно")
    if c["g28"] is not None:
        verdict = _growth_verdict(c["g28"], in_platform.get("g28"))
        add("Прирост за 28 дней", signed(c["g28"]), signed(in_topic.get("g28")),
            signed(in_platform.get("g28")), verdict, grow_class(c["g28"]) or "dim")
    add("Рекламодатели за полгода", str(c["adv"]) if c["adv"] else "не нашли",
        f"есть у {share(in_topic['with_ads'])}" if in_topic.get("with_ads") is not None else "—",
        f"есть у {share(in_platform['with_ads'])}" if in_platform.get("with_ads") is not None else "—")
    return dict(lines=lines, topic=topic["name"] if topic and in_topic else None,
                where=IN_PLATFORM[pf], platform=PLATFORM_NAMES[pf])


def headline(c: dict, usual: float | None) -> dict:
    """Главный вывод карточки: {text, mark, tail}."""
    pf = c["platform"]
    if c["views"] is None:
        n = c["subs_delta_90d"]
        if n is None or c["g90"] is None:
            return dict(text=f"{short(c['subs'])} {plural_short(c['subs'])}", mark=None)
        if signed(c["g90"]) == "0%":
            return dict(text="Число подписчиков почти не меняется", mark=None)
        return dict(text=f"Подписчиков стало {'больше' if n > 0 else 'меньше'}",
                    mark=f"на {short(abs(n))} за 90 дней")
    seen = (f"Обычный пост видят {percent(c['rate'])} подписчиков" if c["rate"] and c["rate"] <= 100 else
            "Посты видят и неподписчики" if c["rate"] else f"Обычный пост видят {short(c['views'])} человек")
    if c["views"] and c["views_ad"]:
        k = c["views"] / c["views_ad"]
        if 0.87 <= k <= 1.15:
            return dict(text=f"{seen}, рекламный собирает", mark="почти столько же")
        if k > 1:
            return dict(text=f"{seen}, рекламный собирает", mark=f"{times(k)} меньше" if k >= 1.45 else "немного меньше")
        return dict(text=f"{seen}, рекламный собирает", mark=f"{times(1 / k)} больше" if 1 / k >= 1.45 else "немного больше")
    if c["rate"] and usual and c["rate"] <= 100:
        k = c["rate"] / usual
        word = "как обычно" if 1 / 1.15 <= k <= 1.15 else "выше обычного" if k > 1 else "ниже обычного"
        return dict(text=f"{seen}, {FOR_PLATFORM[pf]} это {word}", mark=None)
    return dict(text=seen, mark=None)


def plural_short(value) -> str:
    shown = short(value)
    return tx.agree(shown, tx.SUBSCRIBER)


def scale(c: dict, usual: float | None) -> dict | None:
    """Точки «реклама, обычный пост, подписчики» на сжатой шкале. Слиплись — картинки нет."""
    points = [("a", "рекламный пост", c["views_ad"]), ("v", "обычный пост", c["views"]),
              ("s", "подписчики", c["subs"])]
    points = [(k, label, v) for k, label, v in points if v]
    if len(points) < 2 or not c["views"]:
        return None
    logs = [math.log(v) for _, _, v in points]
    low, high = min(logs), max(logs)
    if high - low < 0.5:
        return None

    def at(v):
        return round(14 + 72 * (math.log(v) - low) / (high - low), 1)

    placed = [dict(kind=k, label=label, at=at(v)) for k, label, v in points]
    order = sorted(p["at"] for p in placed)
    if any(b - a < 22 for a, b in zip(order, order[1:])):
        return None
    typical = (c["subs"] or 0) * (usual or 0) / 100
    mark = at(typical) if typical >= 1 else None
    a, b = at(c["views"]), at(c["subs"]) if c["subs"] else None
    return dict(points=placed, line=(min(a, b), round(abs(b - a), 1)) if b else None,
                usual=mark if mark and 0 < mark < 100 else None, usual_n=short(typical) if typical >= 1 else None)


def spark(history: list[dict]) -> dict | None:
    points = [(as_date(r["point_date"]), r["subscribers"]) for r in history if r.get("subscribers")]
    if len(points) < 3:
        return None
    start, days = points[0][0], (points[-1][0] - points[0][0]).days or 1
    low, high = min(v for _, v in points), max(v for _, v in points)
    span = (high - low) or 1
    line = " ".join(f"{100 * (d - start).days / days:.1f},{94 - 88 * (v - low) / span if high > low else 50:.1f}"
                    for d, v in points)
    return dict(points=line, first=points[0][1], last=points[-1][1],
                since=day_short(points[0][0]), until=day_short(points[-1][0]),
                label=f"Подписчики: с {num(points[0][1])} до {num(points[-1][1])}")


def visits_text(n: int | None) -> str:
    n = n or 1
    return f"{n} {plural(n, 'раз', 'раза', 'раз')}"
