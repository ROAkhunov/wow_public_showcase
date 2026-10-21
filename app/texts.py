"""Слова подборок (T-160.1): числа и согласование, заголовки страниц, фразы вывода.

Витрина здесь ничего не считает. Сборщик кладёт в `landing_*` готовые цифры,
факты вывода и их ключи (вид, направление, сила, вариант), а этот модуль
подбирает к ним слова: «вдвое», «тг-канала», «по Telegram». Сравнения, доли и
медианы приезжают колонками, здесь только форматирование и выбор формы слова.

Правила текстов — T-160.1, п. 6 (по отчёту T-160.1A «Тексты подборок под поиск»).
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

from markupsafe import Markup, escape

from app.format import BRAND, NBSP, date_ru
from app.settings import PLATFORM_NAMES, PLATFORMS
from app.topics import pair_heading

MINUS = "−"  # U+2212: минус в приросте, не дефис

#: потолок длины title подборки (T-160.1, п. 6.2). У карточки свой, 70.
TITLE_MAX = 60

# ── формы слов: (1, 2–4, 5+) ─────────────────────────────────────────────────

CHANNEL = ("канал", "канала", "каналов")
IN_CHANNEL = ("канале", "каналах", "каналах")
POST = ("пост", "поста", "постов")
VIEW = ("просмотр", "просмотра", "просмотров")
SUBSCRIBER = ("подписчик", "подписчика", "подписчиков")
COMPANY = ("компания", "компании", "компаний")
GROUP = ("группа", "группы", "групп")
TIMES = ("раз", "раза", "раз")
PODBORKA = ("подборка", "подборки", "подборок")
TOPIC = ("тематика", "тематики", "тематик")
CITY = ("город", "города", "городов")
LOCAL_TG = ("местный тг-канал", "местных тг-канала", "местных тг-каналов")
LOCAL_CHANNEL = ("местный канал", "местных канала", "местных каналов")

#: слова площадок (п. 6.1): H1, title площадки руками и слово при числе —
#: (формы, хвост после слова) в подзаголовке и в description, у местных
#: каналов города то же с прилагательным.
PLATFORM_WORDS = {
    "tg": dict(
        h1="Telegram-каналы",
        title="Каталог Telegram-каналов с охватами и рекламой",
        sub=(("тг-канал", "тг-канала", "тг-каналов"), ""),
        desc=(("Telegram-канал", "Telegram-канала", "Telegram-каналов"), ""),
        local_sub=(LOCAL_TG, ""),
        local_desc=(("местный Telegram-канал", "местных Telegram-канала",
                     "местных Telegram-каналов"), ""),
        what="с охватом поста, долей рекламы"),
    "vk": dict(
        h1="Группы ВКонтакте",
        title="Каталог групп ВКонтакте с охватами и рекламой",
        sub=(("сообщество", "сообщества", "сообществ"), " ВК"),
        desc=(GROUP, " ВКонтакте"),
        local_sub=(("местное сообщество", "местных сообщества", "местных сообществ"), " ВК"),
        local_desc=(("местная группа", "местные группы", "местных групп"), " ВКонтакте"),
        what="с охватом поста, долей рекламы"),
    "max": dict(
        h1="Каналы MAX",
        title="Каталог каналов MAX: подписчики, посты и реклама",
        sub=(CHANNEL, " в Максе"),
        desc=(CHANNEL, " MAX"),
        local_sub=(LOCAL_CHANNEL, " в Максе"),
        local_desc=(LOCAL_CHANNEL, " MAX"),
        # У MAX охвата на витрине нет (T-102): вместо него частота постов.
        what="с частотой постов, долей рекламы"),
    "yt": dict(
        h1="YouTube-каналы",
        title="Каталог YouTube-каналов с охватами и рекламой",
        sub=(("YouTube-канал", "YouTube-канала", "YouTube-каналов"), ""),
        desc=(("YouTube-канал", "YouTube-канала", "YouTube-каналов"), ""),
        local_sub=(("местный YouTube-канал", "местных YouTube-канала",
                    "местных YouTube-каналов"), ""),
        local_desc=(("местный YouTube-канал", "местных YouTube-канала",
                     "местных YouTube-каналов"), ""),
        what="с охватом поста, долей рекламы"),
}

#: база сравнения `landing_stats.base` → (в фразе «по …», в «Как посчитано»).
BASES = {
    "": ("всем площадкам", "все площадки"),
    "tg": ("Telegram", "весь Telegram"),
    "vk": ("ВКонтакте", "весь ВКонтакте"),
    "max": ("MAX", "весь MAX"),
    "yt": ("YouTube", "весь YouTube"),
    "local:tg": ("городским Telegram-каналам", "местные Telegram-каналы всех городов"),
    "local:vk": ("городским группам ВКонтакте", "местные группы ВКонтакте всех городов"),
    "local:max": ("городским каналам MAX", "местные каналы MAX всех городов"),
    "local": ("городам", "местные каналы всех городов"),
}

#: сила отличия словом (`landing_fact.band`).
BANDS = {"notable": "заметно", "x1_5": "в полтора раза", "x2": "вдвое", "x3": "втрое"}


# ── числа ────────────────────────────────────────────────────────────────────

def _dec(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _round(value, digits: int = 0) -> Decimal:
    """До ближайшего, половина вверх (от нуля): у `round` Питона банковское."""
    return _dec(value).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)


def _plain(value: Decimal) -> str:
    """Неотрицательное число без лишнего: «12», «9,5», «1 130»; «,0» отбрасывается."""
    text = f"{value:f}"
    whole, _, frac = text.partition(".")
    frac = frac.rstrip("0")
    whole = f"{int(whole):,}".replace(",", NBSP)
    return f"{whole},{frac}" if frac else whole


def number(value) -> str:
    """Целое с неразрывным пробелом в разрядах: 1130 → «1 130»."""
    if value is None:
        return "—"
    rounded = _round(value)
    return (MINUS if rounded < 0 else "") + _plain(abs(rounded))


def _percent_abs(value) -> Decimal:
    """Модуль процента по правилу вывода: от 10 целым, ниже с одним знаком."""
    magnitude = abs(_dec(value))
    return _round(magnitude, 0 if magnitude >= 10 else 1)


def percent(value) -> str:
    """Доля в процентах: «33%», «5,4%», «6%». Сборщик кладёт уже проценты."""
    if value is None:
        return "—"
    shown = _percent_abs(value)
    sign = MINUS if _dec(value) < 0 and shown else ""
    return f"{sign}{_plain(shown)}%"


def shown_sign(value) -> int:
    """Знак прироста, как он выведен: «0%» это ноль, даже если в колонке 0,03."""
    shown = _percent_abs(value)
    if not shown:
        return 0
    return 1 if _dec(value) > 0 else -1


def signed_percent(value) -> str:
    """Прирост всегда со знаком, минус настоящий: «+1,5%», «−0,3%», «0%»."""
    if value is None:
        return "—"
    sign = {1: "+", -1: MINUS, 0: ""}[shown_sign(value)]
    return f"{sign}{_plain(_percent_abs(value))}%"


def posts_number(value) -> str:
    """Медиана постов: целым, если дробной части нет, иначе с одним знаком."""
    if value is None:
        return "—"
    return _plain(abs(_round(value, 1)))


def short(value) -> str:
    """Число в срезе: до 10 000 целиком, дальше «12 тыс.», «1,2 млн»."""
    if value is None:
        return "—"
    n = abs(_dec(value))
    sign = MINUS if _dec(value) < 0 else ""
    thousands = _round(n / 1000)
    if n >= 1_000_000 or thousands >= 1000:
        return f"{sign}{_plain(_round(n / 1_000_000, 1))} млн"
    if n >= 10_000:
        return f"{sign}{_plain(thousands)} тыс."
    return sign + number(n)


def agree(shown: str, forms: tuple[str, str, str]) -> str:
    """Форма слова при числе, как оно выведено.

    Сокращённое («12 тыс.», «1,2 млн») как 5: «12 тыс. подписчиков». Дробное
    («9,5») как 2–4: «9,5 поста». Целое по последним цифрам.
    """
    one, few, many = forms
    if "тыс." in shown or "млн" in shown:
        return many
    if "," in shown:
        return few
    digits = "".join(ch for ch in shown if ch.isdigit())
    n = int(digits or 0)
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def with_count(n, forms: tuple[str, str, str]) -> str:
    """«1 131 канал», «3 местных тг-канала»."""
    shown = number(n)
    return f"{shown} {agree(shown, forms)}"


def _counted(n, word: tuple[tuple[str, str, str], str]) -> str:
    forms, tail = word
    return with_count(n, forms) + tail


def _and(items: list[str]) -> str:
    """«Telegram, ВКонтакте и MAX»: последние два через «и»."""
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " и " + items[-1]


def dative(n, one: str, many: str) -> str:
    """«по 1 тематике», «по 2 тематикам», «по 11 городам»."""
    n = int(n or 0)
    return one if n % 10 == 1 and n % 100 != 11 else many


# ── имя компании ─────────────────────────────────────────────────────────────

def company(label: str | None) -> str:
    """Имя компании в выводе и в чипах (п. 6.4).

    В подписи бывает несколько имён одного юрлица — берётся первое (до «; » и до
    «", »). Несколько кавычек подряд считаются одной (`ООО ""X"` → `ООО «X»`).
    Прямые кавычки по вложенности: внешние «», внутренние „“. Открывающая —
    та, перед которой начало строки, пробел или скобка; на глубине 0 ещё и
    любая, за которой буква или цифра (`ООО"ЗЮКВАТЕСТ"` → `ООО «ЗЮКВАТЕСТ»`);
    на глубине 1 и дальше ещё и кавычка между буквами, если правее в строке
    есть ещё кавычка (`ООО "СЗ"X"` → `ООО «СЗ „X“»`). Перед такой открывающей
    ставится пробел. Прочая кавычка на глубине 0 лишняя и выбрасывается
    (`ООО X"` → `ООО X`), незакрытые закрываются в конце. Имена не склоняются.
    """
    text = label or ""
    text = text.split("; ", 1)[0]
    cut = text.find('", ')
    if cut >= 0:
        text = text[:cut + 1]
    text = " ".join(text.split())
    text = re.sub(r'"{2,}', '"', text)
    out, depth = [], 0
    for i, ch in enumerate(text):
        if ch != '"':
            out.append(ch)
            continue
        before = text[i - 1] if i else ""
        after = text[i + 1] if i + 1 < len(text) else ""
        opens = not before or before.isspace() or before in "([{«„"
        glued = (depth == 0 and after.isalnum()) or (
            depth > 0 and before.isalnum() and after.isalnum() and '"' in text[i + 1:])
        if opens or glued:
            if not opens:
                out.append(" ")
            out.append("«" if depth == 0 else "„")
            depth += 1
        elif depth:
            depth -= 1
            out.append("»" if depth == 0 else "“")
        # на глубине 0 прочая кавычка лишняя, её нет
    while depth:
        depth -= 1
        out.append("»" if depth == 0 else "“")
    return "".join(out)


# ── заголовки страниц (п. 6.1, 6.2) ──────────────────────────────────────────

def _title(h1: str, page: int, *, category_name: str | None = None) -> str:
    """`{H1} — Fomobase`; длиннее 60 — «ВК» вместо «ВКонтакте», всё ещё длиннее —
    у тематики «{Рубрика}: каналы и группы», у остальных H1 без бренда; и после
    этого длиннее — по последнему пробелу до 60 знаков, без многоточия и без
    висящих «,», «:», «·», «—» (решение по умолчанию 39)."""
    if page > 1:
        return f"{h1}, страница {page} — {BRAND}"
    full = f"{h1} — {BRAND}"
    if len(full) <= TITLE_MAX:
        return full
    shorter = full.replace("ВКонтакте", "ВК")
    if len(shorter) <= TITLE_MAX:
        return shorter
    if category_name is not None:
        title = f"{category_name}: каналы и группы — {BRAND}"
    else:
        title = h1.replace("ВКонтакте", "ВК")
    if len(title) <= TITLE_MAX:
        return title
    return _cut_title(title)


_CLOSE = {"«": "»", "„": "“"}


def _cut_title(title: str) -> str:
    """По последнему пробелу так, чтобы строка вместе с закрывающими кавычками
    уместилась в 60: незакрытая «» в title не остаётся. Без многоточия, без
    висящих «,», «:», «·», «—» и открывающей кавычки в конце."""
    limit = TITLE_MAX
    while limit > 0:
        head = title[:limit + 1]
        space = head.rfind(" ")
        head = (head[:space] if space > 0 else title[:limit]).rstrip(" ,:·—«„")
        opened = []
        for ch in head:
            if ch in _CLOSE:
                opened.append(ch)
            elif opened and ch == _CLOSE[opened[-1]]:
                opened.pop()
        tail = "".join(_CLOSE[ch] for ch in reversed(opened))
        if len(head) + len(tail) <= TITLE_MAX:
            return head + tail
        limit -= 1
    return title[:TITLE_MAX]


def _describe(first: str, phrase: str) -> str:
    """Первое предложение и фраза rank 1 вывода, если она есть."""
    return f"{first}. {phrase}" if phrase else f"{first}."


def platform_texts(platform: str, total: int, built_at, page: int = 1) -> dict:
    w = PLATFORM_WORDS[platform]
    title = f"{w['title']} — {BRAND}" if page == 1 else _title(w["h1"], page)
    return dict(
        h1=w["h1"], title=title,
        subtitle=f"В базе {_counted(total, w['sub'])}, список по числу подписчиков",
        description=(f"{_counted(total, w['desc'])} {w['what']} и рекламодателями по "
                     f"маркировке. Без регистрации, данные на {date_ru(built_at)}."))


def category_texts(name: str, total: int, counts: dict[str, int], phrase: str,
                   page: int = 1) -> dict:
    """Тематика на всех площадках. `counts` — каналы тематики по площадкам."""
    present = [p for p in PLATFORMS if counts.get(p)]
    names = [PLATFORM_NAMES[p] for p in present]
    h1 = f"{name}: каналы в {_and(names)}" if present else f"{name}: каналы"
    if len(present) == 1:
        subtitle = f"{with_count(total, CHANNEL)}, все в {names[0]}"
    elif present:
        top = max(present, key=lambda p: (counts[p], -PLATFORMS.index(p)))
        subtitle = (f"{with_count(total, CHANNEL)} на {len(present)} площадках, больше "
                    f"всего в {PLATFORM_NAMES[top]}: {number(counts[top])}")
    else:
        subtitle = with_count(total, CHANNEL)
    first = f"{with_count(total, CHANNEL)} рубрики «{name}»"
    if present:
        first += ": " + ", ".join(f"{PLATFORM_NAMES[p]} {number(counts[p])}" for p in present)
    return dict(h1=h1, title=_title(h1, page, category_name=name), subtitle=subtitle,
                description=_describe(first, phrase))


def pair_texts(slug: str, name: str, platform: str, total: int, phrase: str,
               page: int = 1) -> dict:
    w = PLATFORM_WORDS[platform]
    h1 = pair_heading(slug, name, platform)
    return dict(
        h1=h1, title=_title(h1, page),
        subtitle=f"{_counted(total, w['sub'])} рубрики «{name}», по числу подписчиков",
        description=_describe(f"{_counted(total, w['desc'])} рубрики «{name}»", phrase))


def city_pair_texts(h1: str, platform: str, name_gen: str, total: int, phrase: str,
                    page: int = 1) -> dict:
    w = PLATFORM_WORDS[platform]
    return dict(
        h1=h1, title=_title(h1, page),
        subtitle=f"{_counted(total, w['local_sub'])}, по числу подписчиков",
        description=_describe(f"{_counted(total, w['local_desc'])} {name_gen}", phrase))


def city_texts(name_gen: str, total: int, counts: dict[str, int], phrase: str,
               page: int = 1) -> dict:
    """Общая страница города: местные каналы tg, vk, max; площадка без каналов не
    пишется."""
    h1 = f"Каналы и группы {name_gen}"
    n_tg, n_vk, n_max = (counts.get(p) or 0 for p in ("tg", "vk", "max"))
    in_sub, in_desc = [], []
    if n_tg:
        in_sub.append(f"{number(n_tg)} в Telegram")
        in_desc.append(f"{number(n_tg)} в Telegram")
    if n_vk:
        in_sub.append(_counted(n_vk, (GROUP, " ВКонтакте")))
        in_desc.append(_counted(n_vk, (GROUP, " ВКонтакте")))
    if n_max:
        in_sub.append(f"{number(n_max)} в MAX")
        in_desc.append(_counted(n_max, (CHANNEL, " MAX")))
    subtitle = with_count(total, LOCAL_CHANNEL)
    if in_sub:
        subtitle += ": " + ", ".join(in_sub)
    first = f"Местные каналы {name_gen} в одном списке"
    if in_desc:
        first += ": " + ", ".join(in_desc)
    return dict(h1=h1, title=_title(h1, page), subtitle=subtitle,
                description=_describe(first, phrase))


# ── фразы вывода (п. 6.4) ────────────────────────────────────────────────────

def _strength(fact: dict) -> str:
    band = fact.get("band")
    if band == "xn" and fact.get("band_n"):
        n = number(fact["band_n"])
        return f"в {n} {agree(n, TIMES)}"
    return BANDS.get(band, "заметно")


_GROWTH_STATE = {1: "подписчиков прибавляют", -1: "подписчиков теряют",
                 0: "число подписчиков не меняется"}


def _fact_parts(fact: dict, stats: dict) -> list:
    """Предложение факта кусками: строки и ссылка на канал `(href, имя)`.

    Пустой список — фразы нет (`near`, неизвестный вид, нет цифр): лучше
    промолчать, чем напечатать «None».
    """
    kind, direction = fact.get("kind"), fact.get("direction")
    variant = int(fact.get("variant") or 0) % 2
    base = BASES.get(stats.get("base") or "", BASES[""])[0]
    v, b = fact.get("value"), fact.get("base_value")
    m = _strength(fact)

    if kind in ("ads", "views", "posts", "growth"):
        if direction not in ("above", "below") or v is None or b is None:
            return []
    up = direction == "above"

    if kind == "ads":
        x, y = percent(v), percent(b)
        if up:
            text = (f"Реклама здесь {m} плотнее, чем в среднем по {base}: размещения за "
                    f"полгода были у {x} каналов против {y}.",
                    f"Рекламу здесь берут {m} чаще, чем по {base}: за полгода она была у "
                    f"{x} каналов, в среднем у {y}.")
        else:
            text = (f"Рекламы здесь {m} меньше, чем в среднем по {base}: размещения за "
                    f"полгода были у {x} каналов против {y}.",
                    f"Рекламу здесь берут {m} реже: за полгода она была у {x} каналов, в "
                    f"среднем по {base} у {y}.")
        return [text[variant]]

    if kind == "views":
        x, y = number(v), number(b)
        views = agree(x, VIEW)
        if up:
            text = (f"Посты здесь читают {m} лучше обычного: медианный охват {x} против "
                    f"{y} по {base}.",
                    f"Охват поста здесь {m} выше, чем по {base}: медиана {x} {views} "
                    f"против {y}.")
        else:
            text = (f"Охват здесь {m} ниже, чем по {base}: медиана {x} {views} на пост "
                    f"против {y}.",
                    f"Посты здесь читают {m} хуже обычного: медианный охват {x} против "
                    f"{y} по {base}.")
        return [text[variant]]

    if kind == "posts":
        x, y = posts_number(v), posts_number(b)
        posts = agree(x, POST)
        if up:
            text = (f"Каналы здесь пишут {m} чаще: медиана {x} {posts} в месяц против {y} "
                    f"по {base}.",
                    f"Публикуют здесь чаще обычного: у типичного канала {x} {posts} в "
                    f"месяц, в среднем по {base} {y}.")
        else:
            text = (f"Пишут здесь {m} реже: медиана {x} {posts} в месяц против {y} по "
                    f"{base}.",
                    f"Публикуют здесь реже обычного: у типичного канала {x} {posts} в "
                    f"месяц, в среднем по {base} {y}.")
        return [text[variant]]

    if kind == "growth":
        x, y = signed_percent(v), signed_percent(b)
        sx, sy = shown_sign(v), shown_sign(b)
        if sx > 0 and sy > 0:
            faster = "быстрее" if up else "медленнее"
            text = (f"Растут здесь {faster}, чем по {base}: медианный прирост за 28 дней "
                    f"{x} против {y}.",
                    f"Подписчиков здесь прибавляют {faster} обычного: медиана за 28 дней "
                    f"{x} против {y} по {base}.")
            return [text[variant]]
        if sx < 0 and sy < 0:
            less = "меньше" if up else "больше"
            return [f"Подписчиков здесь теряют {less}, чем по {base}: медиана за 28 дней "
                    f"{x} против {y}."]
        return [f"Здесь {_GROWTH_STATE[sx]}, а в среднем по {base} {_GROWTH_STATE[sy]}: "
                f"медиана за 28 дней {x} против {y}."]

    if kind == "biggest":
        name = _name(fact.get("ch_name"))
        if not name or v is None or b is None:
            return []
        s = number(v)
        href = None
        if fact.get("ch_platform") and fact.get("ch_username_lower"):
            href = f"/{fact['ch_platform']}/{fact['ch_username_lower']}"
        return ["Крупнейший канал подборки ", (href, name),
                f": {s} {agree(s, SUBSCRIBER)}, это {percent(b)} аудитории всего списка."]

    if kind == "adv":
        label = company(fact.get("label")) if fact.get("label") else None
        n = number(v) if v is not None else None
        channels = f"{n} {agree(n, CHANNEL)}" if n else None
        c = number(stats.get("companies") or 0)
        companies = f"{c} {agree(c, COMPANY)}"
        # Хвост у компании без имени (решение по умолчанию 42): при 1 и 2
        # каналах у первой компании он честный, от 3 (имя скрыто) или без
        # значения — хвоста нет, фраза кончается на компаниях.
        tail = {1: ", каждая в одном канале", 2: ", у каждой один-два канала"}.get(
            v if v is None else int(v), "")
        if direction in ("leader", "local_leader") and not (label and channels):
            return []
        if direction == "single" and not channels:
            return []
        if direction == "leader":
            text = (f"Чаще других здесь размещается {label}: {channels} за полгода.",
                    f"Главный рекламодатель подборки: {label}, {channels} за полгода.")
            return [text[variant]]
        if direction == "local_leader":
            text = (f"Заметнее, чем по {base}, здесь размещается {label}: {channels} за "
                    "полгода.",
                    f"Здесь чаще обычного размещается {label}: {channels} за полгода.")
            return [text[variant]]
        if direction == "scattered":
            if label and channels:
                text = (f"Рекламодателей много, и никто не выделяется: {companies} за "
                        f"полгода, у самой частой, {label}, {channels}.",
                        f"Компаний-рекламодателей за полгода {c}, самая заметная из них "
                        f"{label}: {channels}.")
            else:
                text = (f"Рекламодателей много, и никто не выделяется: {companies} за "
                        f"полгода{tail}.",
                        f"Компаний-рекламодателей за полгода {c}{tail}.")
            return [text[variant]]
        if direction == "few":
            if label and channels:
                return [f"Рекламодателей за полгода немного: {companies}, чаще других "
                        f"{label}, {channels}."]
            return [f"Рекламодателей за полгода немного: {companies}{tail}."]
        if direction == "single":
            if label:
                return [f"За полгода здесь рекламировалась одна компания: {label}, "
                        f"{channels}."]
            # Компания без имени не называется (решение по умолчанию 38).
            return [f"За полгода здесь рекламировалась одна компания, в {n} "
                    f"{agree(n, IN_CHANNEL)}."]
        if direction == "ip_only":
            k = number(stats.get("ip_count") or 0)
            where = number(stats.get("ip_channels") or 0)
            return [f"Компании здесь за полгода не рекламировались, были только ИП: {k} в "
                    f"{where} {agree(where, IN_CHANNEL)}."]
        if direction == "none":
            return ["Маркированной рекламы за полгода здесь не нашли."]
    return []


def fact_text(fact: dict, stats: dict) -> str:
    """Фраза факта простым текстом (description)."""
    return "".join(p if isinstance(p, str) else p[1] for p in _fact_parts(fact, stats))


def fact_html(fact: dict, stats: dict) -> Markup:
    """Фраза факта для блока: имя крупнейшего канала — ссылка на карточку."""
    out = []
    for p in _fact_parts(fact, stats):
        if isinstance(p, str):
            out.append(escape(p))
        elif p[0]:
            out.append(Markup('<a href="{}">{}</a>').format(p[0], p[1]))
        else:
            out.append(escape(p[1]))
    return Markup("").join(out)


def first_phrase(landing: dict | None) -> str:
    """Фраза rank 1 вывода для description, или пусто без цифр подборки.

    Rank 1 это сравнение или крупнейший канал, рекламная фраза первой не
    бывает; если всё же она — пусто: имён компаний в description нет.
    """
    if not landing or not landing["facts"]:
        return ""
    fact = landing["facts"][0]
    if fact.get("kind") == "adv":
        return ""
    return fact_text(fact, landing["stats"])


# ── блок «Что в подборке» (п. 6.5) ───────────────────────────────────────────

SLICES = (
    ("growth", "Быстрее всех растут", "прирост подписчиков за 28 дней"),
    ("reach", "Самый большой охват", "охват обычного поста"),
    ("abs", "Больше всех прибавили", "новых подписчиков за 28 дней"),
    ("clean", "Меньше всего рекламы", "доля рекламных постов за 30 дней"),
)


def _name(value) -> str:
    """Имя канала во фразе и в срезе: без пробелов по краям."""
    return (value or "").strip()


def _subscribers(value) -> str | None:
    """Подпись «N подписчиков»; без числа подписчиков подписи нет."""
    if value is None:
        return None
    shown = short(value)
    return f"{shown} {agree(shown, SUBSCRIBER)}"


def _slice_item(kind: str, row: dict) -> dict:
    if kind == "growth":
        value = signed_percent(row["growth_28d"])
        note = (f"+{short(row['subs_delta_28d'])} за 28 дней"
                if row.get("subs_delta_28d") is not None else None)
    elif kind == "reach":
        value, note = short(row["views_organic"]), _subscribers(row["subscribers"])
    elif kind == "abs":
        value, note = f"+{short(row['subs_delta_28d'])}", _subscribers(row["subscribers"])
    else:
        value = (f"реклама {percent(row['ad_share_30d'])}" if row.get("ad_share_30d")
                 else "без рекламы")
        posts = number(row.get("posts_30d") or 0)
        note = f"{posts} {agree(posts, POST)}"
        if row.get("views_organic"):
            note += f", охват {short(row['views_organic'])}"
    return dict(href=f"/{row['platform']}/{row['username_lower']}",
                name=_name(row["display_name"]) or row["username"], value=value, note=note,
                up=kind in ("growth", "abs"))


def digest(landing: dict, built_at) -> dict:
    """Всё, что печатает блок «Что в подборке», готовыми строками."""
    stats = landing["stats"]
    sentences = [fact_html(f, stats) for f in landing["facts"]]
    lead = Markup(" ").join(s for s in sentences if s)
    by_kind: dict[str, list] = {}
    for row in landing["slices"]:
        by_kind.setdefault(row["kind"], []).append(row)
    slices = [dict(kind=kind, title=title, hint=hint,
                   items=[_slice_item(kind, r) for r in by_kind[kind]])
              for kind, title, hint in SLICES if by_kind.get(kind)]
    chips = [f"{company(a['label'])} · {number(a['channels'])}"
             for a in landing["advertisers"]]
    ip_tail = None
    if chips and stats.get("ip_count"):
        where = number(stats.get("ip_channels") or 0)
        ip_tail = (f"и ещё {number(stats['ip_count'])} ИП в {where} "
                   f"{agree(where, IN_CHANNEL)}")
    base = BASES.get(stats.get("base") or "", BASES[""])[1]
    how = (f"База сравнения: {base}. Реклама по маркировке erid за 180 дней, охват и "
           f"посты за 30 дней, рост подписчиков за 28 дней. Данные на {date_ru(built_at)}.")
    return dict(lead=lead, slices=slices, chips=chips, ip_tail=ip_tail, how=how)
