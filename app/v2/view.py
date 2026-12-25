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
from app.links import consult_url, wow_url
from app.search import normalize, stem, words
from app.settings import PLATFORM_CODES, PLATFORM_NAMES, PLATFORMS
from app.topics import city_heading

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


#: подсказки к цифрам. На странице каждая стоит один раз, строки ссылаются на неё.
TIPS = {
    "views": "Сколько просмотров обычно набирает пост за последние 30 дней. Рекламные посты считаем "
             "отдельно, они строкой ниже.",
    "ad": "Обычно по рекламным постам, которые мы нашли по маркировке. Размещений могло быть больше.",
    "rate": "Какая доля подписчиков видит обычный пост. Черта посередине: обычный канал той же площадки. "
            "Полоса вправо: видят больше, влево: меньше.",
    "subs": "Число подписчиков на дату последнего обновления, {date}.",
    "grow": "Насколько изменилось число подписчиков за 90 дней. Зелёный: рост от 10%, красный: падение от 5%. "
            "Скачки больше чем в десять раз не показываем: обычно это смена канала под тем же адресом.",
    "adv": "Сколько компаний размещали здесь рекламу за полгода. Находим их по маркировке, поэтому часть "
           "размещений могли не увидеть.",
    "ret": "Эти компании покупали рекламу здесь больше одного раза за полгода.",
    "max": "В MAX просмотры видны не у всех каналов. Смотрите на прирост и рекламодателей.",
    "noviews": "Просмотров этого канала нет в открытых данных.",
    "none": "Рекламы с маркировкой за полгода не нашли. Немаркированные посты мы не видим.",
    "own": "Этого канала нет в каталоге WOWBLOGGER. На странице канала можно оставить заявку.",
    "more": "Автор ведёт каналы и на других площадках.",
    "rank": "Среди каналов этой темы на той же площадке.",
    "rank_city": "Среди каналов этого города на той же площадке.",
    "pass": "Это предположение по последним публикациям, а не статистика аудитории.",
    "found": "Посты с маркировкой рекламы, которые мы нашли за полгода. Их могло быть больше.",
    "visits": "Сколько раз компания начинала размещаться. Посты подряд считаем за один раз.",
    "median": "У половины каналов больше, у половины меньше. Считаем по каналам от 1 000 подписчиков.",
    "with_ads": "Каналы, где за полгода нашли хотя бы один пост с маркировкой рекламы.",
    "growing": "Каналы, у которых за 28 дней прибавилось подписчиков.",
    "g28": "Насколько изменилось число подписчиков за 28 дней.",
    "sum": "Сложили просмотры каналов, у которых они известны. Одни и те же люди могут читать несколько каналов.",
    "csv": "Таблица с адресом, площадкой, подписчиками, просмотрами и рекламодателями.",
    "list": "Если очистить данные браузера, список пропадёт. Сохраните ссылку или CSV.",
}
TABLE_TIPS = ("views", "ad", "rate", "subs", "grow", "adv", "ret", "max", "noviews", "none", "own", "more",
              "sum", "csv")


def tips(keys, built_at) -> list[tuple[str, str]]:
    return [(k, TIPS[k].replace("{date}", day(built_at))) for k in dict.fromkeys(keys)]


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


def rough(value) -> int | None:
    """То же приближение, что `about`, но числом: для таблицы CSV."""
    return int(float(f"{int(value):.2g}")) if value else None


def percent(value) -> str:
    """Доля: «7,3%», от ста целым."""
    if value is None:
        return "—"
    if value > 1_000:
        return f">{NBSP}1{NBSP}000%"
    return f"{num(round(value))}%" if value >= 99.95 else f"{_dec(value)}%"


def share(value) -> str:
    return "—" if value is None else f"{round(value)}%"


def signed(value) -> str:
    """Прирост со знаком; выведенный ноль без знака."""
    if value is None:
        return "—"
    shown = _dec(abs(value)) if abs(value) < 99.95 else num(round(abs(value)))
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
    if k > 100:
        return "больше чем в 100 раз"       # в 358 раз — это уже не оценка
    n = round(k)
    return f"в {num(n)} {plural(n, 'раз', 'раза', 'раз')}"


# ── адреса ───────────────────────────────────────────────────────────────────

def channel_url(row: dict) -> str:
    return f"/{row['platform']}/{quote(row['uname'], safe='')}"


def topic_url(slug: str, platform: str | None = None) -> str:
    return f"/category/{quote(slug, safe='')}" + (f"/{platform}" if platform else "")


def city_url(slug: str, platform: str | None = None) -> str:
    return f"/city/{quote(slug, safe='')}" + (f"/{platform}" if platform else "")


HOSTS = {"tg": ("t.me",), "vk": ("vk.com", "vk.ru"), "max": ("max.ru",), "yt": ("www.youtube.com", "youtube.com")}


def source_url(row: dict, url: str | None) -> str | None:
    """Сам канал на своей площадке. У части каналов в базе стоит ссылка на чужой каталог:
    в Telegram адрес собираем сами, в MAX по имени канала его не узнать, ссылки нет."""
    if url and url.startswith("https://") and url.split("/")[2].lower() in HOSTS[row["platform"]]:
        return url
    return f"https://t.me/{row['username']}" if row["platform"] == "tg" else None


def order_url(row: dict, place: str) -> str:
    """Заказ канала; нет его в каталоге WOWBLOGGER — заявка на консультацию."""
    if not row["slug"]:
        return consult_url(f"{row['platform']}/{row['uname']}", f"v2_{place}_request")
    return wow_url(row["slug"], f"v2_{place}", row["blogger_id"])


# ── строка таблицы ───────────────────────────────────────────────────────────

def bar(rate: float | None, usual: float | None, platform: str) -> dict | None:
    """Полоса «Видят пост»: 24 точки — вдвое, край — в четыре раза и больше."""
    if not rate or not usual:
        return None
    k = rate / usual
    raw = 24 * math.log2(k)
    width = 0 if abs(k - 1) <= 0.05 else max(4, min(48, round(abs(raw))))
    return dict(low=raw < 0, width=width, left=48 - width if raw < 0 else 48,
                cut=None if abs(raw) <= 48 else 6 if raw < 0 else 88,
                tip=f"Пост видят {percent(rate)} подписчиков, обычно {IN_PLATFORM[platform]} {percent(usual)}."
                    + (" Его смотрят и те, кто не подписан." if rate > 100 else ""))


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
        rate_shown=percent(r["rate"]), bar=bar(r["rate"], norm.get("rate"), r["platform"]),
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


# ── страница списка: заголовок, крошки, блоки ─────────────────────────────────
HOME_H1 = "Каналы для рекламы в Telegram, ВКонтакте, MAX и YouTube"


def _counts_line(group: dict) -> str:
    return tx._and([f"{num(group[p]['channels'])} {IN_PLATFORM[p]}" for p in PLATFORMS if group.get(p)])


def page_words(kind: str, group: dict, *, platform: str | None, place: dict | None, theme: dict | None,
               page: int, total: int, built_at, size: int = 50) -> dict:
    """h1, title, описание, подзаголовок и крошки подборки.

    h1 и title — из `app/texts.py`, те же, что у прежнего вида: под них страницы
    уже стоят в поиске. Описание без слов про число постов."""
    counts = {p: group[p]["channels"] for p in PLATFORMS if group.get(p)}
    stats = group.get(platform or "") or {}
    facts = []
    if stats.get("views"):
        facts.append(f"обычный пост набирает {short(stats['views'])} {tx.agree(short(stats['views']), tx.VIEW)}")
    if stats.get("with_ads"):
        facts.append(f"рекламу за полгода размещали в {share(stats['with_ads'])} каналов")
    phrase = ", ".join(facts)
    phrase = phrase[:1].upper() + phrase[1:] + "." if phrase else ""
    channels = f"{num(total)} {plural(total, 'канал', 'канала', 'каналов')}"
    if kind == "topic":
        made = (tx.pair_texts(theme["slug"], theme["name"], platform, total, phrase) if platform else
                tx.category_texts(theme["name"], total, counts, phrase))
        url = topic_url(theme["slug"], platform)
        trail = [("Тематики", "/topics"), (theme["name"], topic_url(theme["slug"]))]
        lead = "Канал может стоять в нескольких темах."
    elif kind == "city":
        made = (tx.city_pair_texts(city_heading(platform, place["name_gen"]), platform, place["name_gen"], total,
                                   phrase) if platform else
                tx.city_texts(place["name_gen"], total, counts, phrase))
        url = city_url(place["slug"], platform)
        trail = [("Города", "/cities"), (place["name"], city_url(place["slug"]))]
        lead = "Здесь каналы, которые пишут о городе."
    elif platform:
        made = tx.platform_texts(platform, total, built_at)
        made["description"] = (f"{channels} {IN_PLATFORM[platform]}: сколько человек видят пост и кто покупал "
                               f"рекламу. {phrase}").strip()
        url, trail = f"/{platform}", [("Подбор каналов", "/")]
        lead = "Сколько человек видят пост, кто уже покупал рекламу и кто пришёл снова."
    else:
        made = dict(h1=HOME_H1, title="Каналы для рекламы в Telegram, ВКонтакте, MAX и YouTube: "
                                      "охваты и рекламодатели · Fomobase")
        lead = (f"{channels}: сколько человек видят пост, кто уже покупал рекламу и кто пришёл снова. "
                "Бесплатно и без регистрации.")
        made["description"] = lead
        url, trail = "/", []
    if kind != "all" or platform:
        by = _counts_line(group) if not platform and len(counts) > 1 else ""
        lead = f"{channels}{': ' + by if by else f' {IN_PLATFORM[platform]}' if platform else ''}. {lead}"
    if platform:
        trail.append((PLATFORM_NAMES[platform], url))
    title, description = made["title"], made["description"]
    if page > 1:
        trail = [*(trail or [("Подбор каналов", "/")]), (f"Страница {num(page)}", None)]
        title = f"{made['h1']}, страница {page} — Fomobase"
        description = (f"{made['h1']}, страница {page}: каналы {num((page - 1) * size + 1)}–"
                       f"{num(min(page * size, total))} из {num(total)}.")
        lead = ""
    elif trail:
        trail[-1] = (trail[-1][0], None)
    return dict(h1=made["h1"], title=title, description=description, lead=lead, trail=trail, url=url)


def sizes(stats: dict | None, link, q) -> list[dict]:
    """Разбивка подборки по размеру каналов: ссылки на тот же список с условием."""
    if not stats:
        return []
    parts = (("Больше 100 тыс. подписчиков", "big", dict(subs_min=100_000)),
             ("От 10 до 100 тыс.", "mid", dict(subs_min=10_000, subs_max=99_999)),
             ("До 10 тыс.", "small", dict(subs_max=9_999)))
    return [dict(name=name, n=stats[key], url=link(q.but(ranges=ranges))) for name, key, ranges in parts
            if stats[key]]


def about_block(kind: str, q, group: dict, whole: dict, largest: list[dict], companies: list[dict], *,
                theme: dict | None, place: dict | None) -> dict | None:
    """«Реклама в каналах про …»: только из посчитанных цифр. Нет цифры — нет предложения."""
    stats = group.get(q.platform or "")
    if not stats:
        return None
    what = topic_about(theme) if kind == "topic" else place["name_gen"]
    there = f"{what} {IN_PLATFORM[q.platform]}" if q.platform else what
    n = stats["channels"]
    by = "" if q.platform else _counts_line(group)
    text = [f"В базе {num(n)} {plural(n, 'канал', 'канала', 'каналов')} {there}"
            + (f": {by}." if by and len([p for p in PLATFORMS if group.get(p)]) > 1 else ".")]
    base = (whole.get(q.platform or "") or {}).get("with_ads")
    if stats["with_ads"]:
        text.append(f"За полгода рекламу размещали в {share(stats['with_ads'])} из них"
                    + (f", а {'во всей базе' if not q.platform else 'в целом ' + IN_PLATFORM[q.platform]} "
                       f"в {share(base)}." if base is not None else "."))
    if stats["views"]:
        shown = short(stats["views"])
        text.append(f"Обычный пост набирает {shown} {tx.agree(shown, tx.VIEW)}.")
    if stats["audience"]:
        text.append(f"Всего у этих каналов {short(stats['audience'])} {plural_short(stats['audience'])}: одни и те же "
                    "люди могут быть подписаны на несколько.")
    asked = []
    if stats["views"]:
        answer = f"Обычно {short(stats['views'])} {tx.agree(short(stats['views']), tx.VIEW)}: " \
                 "у половины каналов от 1 000 подписчиков больше, у половины меньше."
        if (not q.platform and group.get("max")) or q.platform == "max":
            answer += " В MAX просмотры видны не у всех каналов."
        asked.append((f"Сколько просмотров набирает пост в каналах {there}?", answer))
    if stats["companies"]:
        k = stats["companies"]
        answer = f"За полгода нашли {num(k)} {plural(k, 'компанию', 'компании', 'компаний')}."
        if not q.platform and len(companies) > 1:
            answer += " Чаще всего встречаются " + tx._and([c["name"] for c in companies]) + "."
        asked.append((f"Кто покупает рекламу в каналах {there}?", answer))
    asked.append(("Как заказать рекламу?", "Нажмите «Заказать» в строке канала, заказ оформляется на WOWBLOGGER. "
                                           "Канала нет в каталоге: оставьте заявку на его странице."))
    return dict(title=f"Реклама в каналах {there}", text=" ".join(text), asked=asked, largest=[
        dict(name=r["name"], url=channel_url(r), subs=f"{short(r['subs'])} {plural_short(r['subs'])}")
        for r in largest])


def mark_hits(rows: list[dict], text: str) -> None:
    """Строка выдачи поиска, где слово нашлось не в названии: говорим, где именно."""
    asked = [stem(w) for w in words(text)]
    for r in rows:
        head = normalize(f"{r['name']} {r['username']}")
        about_text = normalize(r["about"])
        if asked and not any(w in head for w in asked) and any(w in about_text for w in asked):
            r["who"] = f"Нашли в описании: {r['about']}"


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
    if signed(value) == "0%":
        return "почти не меняется"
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

    def add(name, value, theme, whole, verdict="", cls="dim", tip=None):
        lines.append(dict(name=name, tip=tip, value=value, topic=theme if theme != "—" else None,
                          platform=whole if whole != "—" else None, verdict=verdict, cls=cls))

    if c["views"] is not None:
        add("Просмотров у обычного поста", short(c["views"]), short(in_topic.get("views")),
            short(in_platform.get("views")), *_versus(c["views"], base.get("views"), tail=where), tip="views")
        if c["views_ad"]:
            k = c["views"] / c["views_ad"] or None
            verdict = ("" if k is None else "почти как у обычного поста" if 0.87 <= k <= 1.15 else
                       f"{times(k) if k >= 1.45 else 'немного'} меньше, чем у обычного поста" if k > 1 else
                       f"{times(1 / k) if 1 / k >= 1.45 else 'немного'} больше, чем у обычного поста")
            add("Просмотров у рекламного поста", "≈" + about(c["views_ad"]),
                short(in_topic.get("views_ad")), short(in_platform.get("views_ad")), verdict, tip="ad")
        if c["rate"] is not None:
            add("Видят пост, % подписчиков", percent(c["rate"]), percent(in_topic.get("rate")),
                percent(in_platform.get("rate")),
                *_versus(c["rate"], in_platform.get("rate"), tail="обычно " + IN_PLATFORM[pf]), tip="rate")
            lines[-1]["verdict"] = lines[-1]["verdict"].replace("как обычно обычно", "как обычно")
    if c["g28"] is not None:
        verdict = _growth_verdict(c["g28"], in_platform.get("g28"))
        add("Прирост за 28 дней", signed(c["g28"]), signed(in_topic.get("g28")),
            signed(in_platform.get("g28")), verdict, grow_class(c["g28"]) or "dim", "g28")
    add("Рекламодатели за полгода", str(c["adv"]) if c["adv"] else "не нашли",
        f"есть у {share(in_topic['with_ads'])}" if in_topic.get("with_ads") is not None else "—",
        f"есть у {share(in_platform['with_ads'])}" if in_platform.get("with_ads") is not None else "—", tip="adv")
    return dict(lines=lines, topic=topic["name"] if topic and in_topic else None,
                where=IN_PLATFORM[pf], platform=PLATFORM_NAMES[pf])


PEOPLE = ("человек", "человека", "человек")


def headline(c: dict, usual: float | None) -> dict:
    """Главный вывод карточки: {text, mark, tail}."""
    pf = c["platform"]
    if c["views"] is None and c["subs"] is None:
        return dict(text="Просмотров и подписчиков этого канала нет в открытых данных", mark=None)
    if c["views"] is None:
        n = c["subs_delta_90d"]
        if n is None or c["g90"] is None:
            return dict(text=f"{short(c['subs'])} {plural_short(c['subs'])}", mark=None)
        if not n or signed(c["g90"]) == "0%":
            return dict(text="Число подписчиков почти не меняется", mark=None)
        return dict(text=f"Подписчиков стало {'больше' if n > 0 else 'меньше'}", bad=n < 0,
                    mark=f"на {short(abs(n))} за 90 дней")
    seen = (f"Обычный пост видят {percent(c['rate'])} подписчиков" if c["rate"] and c["rate"] <= 100 else
            "Посты видят и неподписчики" if c["rate"] else f"Обычный пост видят {short(c['views'])} {tx.agree(short(c['views']), PEOPLE)}")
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
                usual=mark if mark and 0 < mark < 100 else None, usual_n=short(typical).removesuffix(".") if typical >= 1 else None)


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


def full_day(value) -> str:
    """Дата с годом: сводку цитируют отдельно от страницы."""
    d = as_date(value)
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}" if d else "—"


def channel_facts(c: dict, theme: dict | None, placements: int, built_at, ads: int = 0) -> list[tuple]:
    """«Канал в цифрах»: (параметр, значение, ссылка). Чего в базе нет, того нет и в списке."""
    pf = c["platform"]
    rows = [("Площадка", PLATFORM_NAMES[pf], f"/{pf}"), ("Адрес", "@" + c["username"], None)]
    if theme:
        rows.append(("Тема", theme["name"], topic_url(theme["slug"], pf)))
    if c["city"]:
        rows.append(("Город", c["city"], city_url(c["city_slug"], pf) if c["city_slug"] else None))
    if c["subs"] is not None:
        rows.append(("Подписчики", num(c["subs"]), None))
    if c["views"] is not None:
        rows.append(("Обычный охват поста", f"{num(round(c['views']))} {tx.agree(num(round(c['views'])), tx.VIEW)}", None))
    if c["rate"] is not None:
        rows.append(("ERR, охват к подписчикам", percent(c["rate"]), None))
    # Рекламный пост без опознанного рекламодателя в размещения не входит, но и «не нашли» сказать нельзя.
    rows.append(("Размещений с маркировкой за полгода",
                 num(placements) if placements else "рекламодателя не определили" if ads else "не нашли", None))
    if c["adv"]:
        rows.append(("Рекламодателей за полгода", num(c["adv"]), None))
    rows.append(("Данные обновлены", full_day(built_at), None))
    return rows


def profile_ld(origin: str, c: dict, text: str, source: str | None, image: str | None, changed) -> dict:
    """ProfilePage: чья это страница, где сам канал и сколько у него подписчиков."""
    url = origin + channel_url(c)
    who = {"@type": "Organization", "@id": url + "#channel", "name": c["name"], "alternateName": "@" + c["username"],
           "url": url}
    if source:
        who["sameAs"] = [source]
    if text:
        who["description"] = " ".join(text.split())
    if image:
        who["image"] = origin + image
    if c["subs"] is not None:
        who["interactionStatistic"] = {"@type": "InteractionCounter", "interactionType": "https://schema.org/FollowAction",
                                       "userInteractionCount": c["subs"]}
    return {"@context": "https://schema.org", "@type": "ProfilePage", "url": url, "name": c["name"],
            "dateModified": as_date(changed).isoformat(), "inLanguage": "ru", "mainEntity": who}


def channel_description(c: dict, text: str) -> str:
    """Описание страницы канала для поиска: только то, что есть в базе."""
    out = f"{c['name']}: " + (f"{short(c['subs'])} {plural_short(c['subs'])}" if c["subs"] is not None
                              else f"канал {IN_PLATFORM[c['platform']]}")
    if c["views"] is not None:
        out += f", пост видят {short(c['views'])}"
    out = out.removesuffix(".") + "."
    if c["adv"]:
        out += (f" За полгода {plural(c['adv'], 'рекламировалась', 'рекламировались', 'рекламировались')} "
                f"{c['adv']} {plural(c['adv'], 'компания', 'компании', 'компаний')}.")
    text = " ".join((text or "").split())
    if len(text) > 80:
        text = text[:80].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"
    return f"{out} {text}".strip()
