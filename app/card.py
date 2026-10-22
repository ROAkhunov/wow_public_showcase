"""Карточка канала (T-146, вид M2): слова и форматирование новых блоков.

Витрина ничего не вычисляет. Место в подборках, вывод, заходы рекламодателей,
посты в неделю и подписчики автора приезжают колонками слоя (сборщик T-146).
Здесь только то, что задание оставило витрине: выбор слов и склонения, проверка
«ноль на экране» (плитка с выведенным нулём не ставится), номер страницы
подборки по месту канала и якоря ленты. Шаблон печатает готовое: арифметики
над метриками в нём нет (тест `test_the_card_template_does_no_arithmetic…`).
"""
from __future__ import annotations

import re
from urllib.parse import quote

from app import texts as tx
from app.format import num, pct, plural, signed
from app.settings import PLATFORM_NAMES

#: тематика авторских блогов: у них плашка, «О чём блог» и «блог» вместо «канал».
AUTHOR_SLUG = "авторский-блог"
#: подпись рекламодателя без имени и без ИНН (`_advertiser_label` сборщика).
NO_NAME_LABEL = "рекламодатель не определён"
#: сколько компаний называется в строке возвратов.
RETURNING_SHOWN = 3
#: с какого числа заходов рекламодатель «возвращается».
RETURNED_FROM = 2

ADVERTISER = ("рекламодатель", "рекламодателя", "рекламодателей")
POST = ("пост", "поста", "постов")
PLATFORM_IN = {"tg": "в Telegram", "vk": "во ВКонтакте", "max": "в MAX", "yt": "на YouTube"}

#: группы плиток первого блока и порядок плиток в них.
GROUPS = (("Аудитория", ("subs", "growth")),
          ("Охват", ("views", "posts", "coverage", "er")),
          ("Реклама", ("ads", "views_ad")))
#: сколько плиток помещается справа от аватарки (около 830 px на компьютере):
#: семь — все группы без ER, проверено снимком на 1366 с длинными числами.
#: Больше — группы уходят под аватарку и имя на всю ширину блока.
TILES_BESIDE_MAX = 7


# ── шапка ────────────────────────────────────────────────────────────────────

def is_author(channel: dict) -> bool:
    return any(c["category_slug"] == AUTHOR_SLUG for c in channel.get("categories") or [])


def heading(channel: dict, family: list[dict]) -> str:
    """Вторая часть H1: «площадки автора» при соседях, иначе площадка канала."""
    if len(family) > 1:
        return "площадки автора, реклама и статистика"
    return f"{PLATFORM_NAMES[channel['platform']]}, реклама и статистика"


def author_runs(channel: dict, family: list[dict]) -> dict | None:
    """«Автор ведёт Telegram, ВКонтакте · всего 1,5 млн подписчиков».

    Площадки без повторов в порядке семьи: у автора бывают две площадки одной
    сети, «Telegram, Telegram» не пишем. Подписчиков нет в слое (или пусто) —
    часть «всего …» не выводится, площадки остаются."""
    if len(family) < 2:
        return None
    names = list(dict.fromkeys(PLATFORM_NAMES[s["platform"]] for s in family))
    total = channel.get("family_subscribers")
    shown = tx.short(total) if total is not None else None
    return dict(platforms=", ".join(names), total=shown,
                word=tx.agree(shown, tx.SUBSCRIBER) if shown else None)


# ── место в подборках ────────────────────────────────────────────────────────

def place_url(place: dict, page_size: int) -> str:
    """Страница подборки, где канал стоит: `?page=N` при N > 1."""
    if place["city_slug"]:
        base = f"/city/{quote(place['city_slug'], safe='')}/{place['platform']}"
    else:
        base = f"/category/{quote(place['category_slug'], safe='')}/{place['platform']}"
    page = (place["rank"] - 1) // page_size + 1
    return base + (f"?page={page}" if page > 1 else "")


def topics_line(channel: dict, page_size: int) -> list[dict]:
    """Строка тематик и города: [{name, url, rank, total}], rank пуст без места.

    Тематика с местом ведёт на страницу подборки «тематика × площадка», без
    места — на общую страницу тематики. В конце город, если у канала есть место
    в подборке города."""
    places = channel.get("places") or []
    by_topic = {p["category_slug"]: p for p in places if p["category_slug"]}
    items = []
    for cat in channel.get("categories") or []:
        place = by_topic.get(cat["category_slug"])
        if place:
            items.append(dict(name=cat["category_name"], url=place_url(place, page_size),
                              rank=num(place["rank"]), total=num(place["total"])))
        else:
            items.append(dict(name=cat["category_name"], rank=None, total=None,
                              url=f"/category/{quote(cat['category_slug'], safe='')}"))
    for place in places:
        if place["city_slug"] and place.get("city_name"):
            items.append(dict(name=place["city_name"], url=place_url(place, page_size),
                              rank=num(place["rank"]), total=num(place["total"])))
            break
    return items


# ── плитки ───────────────────────────────────────────────────────────────────

def zero(shown: str | None) -> bool:
    """Ноль так, как он выведен: «0», «0,0%», «+0,0%», «−0,0%»."""
    rest = re.sub(r"[\s+\-−%]", "", shown or "")
    return bool(rest) and set(rest) <= set("0,.")


def tile_groups(channel: dict, show_er: bool) -> list[dict]:
    """Группы плиток первого блока: [{title, tiles}], пустых групп нет.

    Нет значения — нет плитки; плитка, чья выведенная цифра ноль, не ставится;
    подстрочник с нулём снимается. Подстрочник есть только у «Рекламных
    постов». Посты в неделю приезжают готовыми (`posts_week`), при пустом — посты
    в месяц, если они были."""
    c = channel
    tiles: dict[str, dict] = {}

    def put(key, label, value, sub=None, cls=None):
        if value is None or zero(value):
            return
        if sub is not None and zero(re.sub(r"[^\d,.%+−\s-]", "", sub)):
            sub = None
        tiles[key] = dict(label=label, value=value, sub=sub, cls=cls)

    if c.get("subscribers") is not None:
        put("subs", "Подписчики", tx.short(c["subscribers"]))
    if c.get("growth_90d") is not None:
        shown = signed(c["growth_90d"])
        put("growth", "Изменение за 90 дней", shown,
            cls="down" if shown.startswith("−") else "up")
    if c.get("views_organic") is not None:
        put("views", "Просмотры поста", tx.short(c["views_organic"]))
    if c.get("posts_week") is not None:
        put("posts", "Посты в неделю", num(c["posts_week"]))
    elif c.get("posts_30d"):
        put("posts", "Посты в месяц", num(c["posts_30d"]))
    if c.get("coverage_ratio") is not None:
        put("coverage", "Коэффициент охвата", pct(c["coverage_ratio"]))
    if show_er and c.get("er_percent") is not None:
        put("er", "ER", pct(c["er_percent"]))
    if c.get("ad_share_30d") is not None:
        put("ads", "Рекламные посты", num(c.get("ads_30d")), f"{pct(c['ad_share_30d'])} ленты",
            cls=None)
    if c.get("views_ad") is not None:
        put("views_ad", "Охват рекламного поста", tx.short(c["views_ad"]))

    groups = []
    for title, keys in GROUPS:
        found = [tiles[k] for k in keys if k in tiles]
        if found:
            groups.append(dict(title=title, tiles=found))
    return groups


def groups_below(groups: list[dict]) -> bool:
    """Группы плиток не помещаются справа от аватарки: ставить их под ней.

    Решает число плиток, а не ширина: CSS не умеет «если не влезло». Если
    длинные числа не влезут и в семь плиток, группы переносятся строкой ниже
    (components.css), цифра при этом не сжимается и плитки не теряются."""
    return sum(len(g["tiles"]) for g in groups) > TILES_BESIDE_MAX


# ── вывод ────────────────────────────────────────────────────────────────────

def _share(tenths: int) -> str:
    return "почти всех каналов" if tenths >= 10 else f"{tenths} из 10 каналов"


def conclusion(channel: dict) -> list[str]:
    """Фразы вывода по `channel_fact` в порядке rank, слова прототипа T-146.

    Подборку называет только первая фраза: «‹название› ‹в Telegram›», название —
    тематика канала или город строки места с `compare`. Доля рекламы во фразе той
    же точности, что в плитке; выведенный ноль — «Рекламы в ленте за месяц нет»."""
    c = channel
    facts = c.get("facts") or []
    compare = next((p for p in c.get("places") or [] if p.get("compare")), None)
    if not facts or not compare:
        return []
    if compare["city_slug"]:
        name = compare.get("city_name")
    else:
        name = next((cat["category_name"] for cat in c.get("categories") or []
                     if cat["category_slug"] == compare["category_slug"]), None)
    where = f" «{name}» {PLATFORM_IN[compare['platform']]}" if name else ""

    out = []
    for fact in facts:
        tail = f"{_share(fact['tenths'])} подборки{where if not out else ''}."
        kind = fact["kind"]
        if kind == "views" and c.get("views_organic") is not None:
            shown = tx.short(c["views_organic"])
            out.append(f"Обычный пост набирает {shown} {tx.agree(shown, tx.VIEW)}: "
                       f"больше, чем у {tail}")
        elif kind == "posts" and c.get("posts_week") is not None:
            n = c["posts_week"]
            out.append(f"Выходит {num(n)} {plural(n, *POST)} в неделю: чаще, чем у {tail}")
        elif kind == "posts" and c.get("posts_30d"):
            n = c["posts_30d"]
            out.append(f"Выходит {num(n)} {plural(n, *POST)} в месяц: чаще, чем у {tail}")
        elif kind == "ads" and c.get("ad_share_30d") is not None:
            shown = pct(c["ad_share_30d"])
            lead = "Рекламы в ленте за месяц нет" if zero(shown) else f"Реклама {shown} ленты"
            out.append(f"{lead}: меньше, чем у {tail}")
    return out


# ── рекламодатели, которые возвращаются ─────────────────────────────────────

def _period(window) -> str:
    """Как в заголовке «Кто рекламировался»: «за полгода» или «за N дней»."""
    if not window or window == 180:
        return "за полгода"
    return f"за {num(window)} {plural(window, 'день', 'дня', 'дней')}"


def returned(advertiser: dict) -> str | None:
    """«приходил 6 раз» у рекламодателя с заходами от двух, иначе None."""
    n = advertiser.get("visits")
    if not n or n < RETURNED_FROM:
        return None
    return f"приходил {n} {plural(n, *tx.TIMES)}"


def _named(advertiser: dict) -> bool:
    """Юрлицо с названием: не ИП и не подпись из реквизитов."""
    label = advertiser.get("label") or ""
    return (advertiser.get("entity_type") != "fl" and bool(label)
            and not label.startswith("ИНН ") and label != NO_NAME_LABEL)


def returns_line(channel: dict, author: bool) -> dict | None:
    """Строка «Рекламодатели возвращаются в этот блог: …» или None.

    До трёх юрлиц с заходами от двух по названию, по заходам, затем по дате
    последнего поста; хвост «и ещё N» — остальные возвращавшиеся, ИП и
    безымянные тоже (`adv_returning` минус показанные)."""
    back = [a for a in channel.get("advertisers") or []
            if (a.get("visits") or 0) >= RETURNED_FROM and _named(a)]
    if not back:
        return None
    back.sort(key=lambda a: (-a["visits"], -(a["last_placed_at"].timestamp()
                                              if a.get("last_placed_at") else 0)))
    shown = [dict(name=tx.company(a["label"]), visits=a["visits"],
                  times=plural(a["visits"], *tx.TIMES)) for a in back[:RETURNING_SHOWN]]
    more = max((channel.get("adv_returning") or 0) - len(shown), 0)
    return dict(where="в этот блог" if author else "в этот канал", shown=shown,
                more=more, more_word=plural(more, *ADVERTISER),
                period=_period(channel.get("adv_window_days")))


# ── лента ────────────────────────────────────────────────────────────────────

def first_new_post(page: int, feed_first: int, feed_size: int) -> int:
    """Номер первого поста, которого не было на предыдущей странице ленты:
    на второй — следующий за первыми `feed_first`, дальше — начало десятка."""
    return feed_first + 1 if page == 2 else (page - 2) * feed_size + 1
