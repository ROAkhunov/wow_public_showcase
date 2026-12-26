"""Открытый состав сайта: какие адреса стоят в карте (T-163).

Один список у двух потребителей: у карты сайта (`/sitemap-sections.xml`,
`/sitemap-channels-N.xml`) и у отправителя IndexNow (`deploy/indexnow_sender.py`).
Копия отбора у отправителя однажды разошлась бы с картой, поэтому оба берут
адреса отсюда. Модуль не знает о веб-приложении: на входе `Showcase`, на выходе
пути и номера файлов.

Порогами и правилами отбора подборок модуль владеет сам, `app.main` их
импортирует: тот же отбор повторяет сборщик, считая первые страницы подборок
(`_index_sections_sql`, T-160), правка здесь — правка там.
"""
from __future__ import annotations

import re
from urllib.parse import quote

#: посадочная «площадка + тематика» (T-83) получает свой адрес и место в карте
#: сайта, только если в паре набирается столько каналов. Замер на проде 04.09:
#: пар с данными 157, из них 132 переваливают этот порог. Тонкую страницу
#: краулеру лучше не показывать вовсе — адрес отвечает 404.
#: Тот же порог у страницы тематики без площадки (T-156): ниже него страница
#: открывается людям по ссылке из карточки, но идёт с `noindex, follow` и в
#: карту сайта не попадает. На дампе 08.10 у 12 тематик из 60 меньше десяти
#: каналов, у семи ровно один.
MIN_LANDING_CHANNELS = 10

#: 18+ — тематика со слагом `18` (T-160). Её подборки открываются людям, но идут
#: с `noindex, follow` и в карту разделов не попадают; карточки 18+ закрывает
#: сборщик (`index_grp` у них всегда пуст).
ADULT_CATEGORY = "18"

#: страница «Все подборки» (T-160.1): ссылки ровно на подборки карты разделов.
HUB_URL = "/podborki"
# Доля рекламы по неделям (T-213.6). Адрес не меняется: на него ссылаются СМИ.
REKLAMA_URL = "/reklama-v-telegram"

#: площадки, у которых есть городские страницы; по ним же общая страница
#: города `/city/<slug>` (T-137). YT здесь нет: на дампе 24.09 у него не больше
#: семи местных каналов на город, до порога не дотягивает ни один.
CITY_PLATFORMS = ("tg", "vk", "max")

#: номера файлов карты карточек (T-160). Номер закреплён за группой, чтобы файл
#: не менял смысл от волны к волне: 1–4 — first на tg, vk, max, yt, 5 — indexed,
#: волна wave-<N> — под номером N + 4. Таблица номеров — `deploy/README.md`.
FIRST_FILES = ("tg", "vk", "max", "yt")
INDEXED_FILE = 5
WAVE_FILE_SHIFT = 4
_WAVE = re.compile(r"wave-([2-9]|[1-9][0-9]+)")


def file_group(number: int) -> tuple[str, str | None] | None:
    """Группа и площадка файла карты по его номеру."""
    if 1 <= number <= len(FIRST_FILES):
        return "first", FIRST_FILES[number - 1]
    if number == INDEXED_FILE:
        return "indexed", None
    if number > INDEXED_FILE:
        return f"wave-{number - WAVE_FILE_SHIFT}", None
    return None


def group_files(state) -> list[int]:
    """Номера файлов непустых групп по порядку: пустая группа в индекс карты не
    идёт, её номер отвечает 404."""
    numbers = [n for n, platform in enumerate(FIRST_FILES, start=1)
               if state.size("first", platform)]
    if state.size("indexed"):
        numbers.append(INDEXED_FILE)
    waves = {int(m.group(1)) for m in (_WAVE.fullmatch(g) for g, _ in state.counts) if m}
    return numbers + [n + WAVE_FILE_SHIFT for n in sorted(waves)]


def category_url(slug: str, platform: str) -> str:
    return f"/category/{quote(slug, safe='')}/{platform}"


def city_url(slug: str, platform: str | None = None) -> str:
    base = f"/city/{quote(slug, safe='')}"
    return f"{base}/{platform}" if platform else base


def channel_path(platform: str, username_lower: str) -> str:
    """Адрес карточки в карте сайта. Кодирование то же, что у фильтра
    `urlencode` Jinja, которым карта собиралась до T-163: `/` не трогается."""
    return f"/{platform}/{quote(username_lower, safe='/')}"


def city_pages(rows: list[dict]) -> list[dict]:
    """Пары «площадка + город», у которых есть своя страница: площадка из
    тех, что умеет витрина, и местных каналов не меньше порога посадочной."""
    return [r for r in rows
            if r["platform"] in CITY_PLATFORMS and r["channels"] >= MIN_LANDING_CHANNELS]


def city_totals(rows: list[dict]) -> dict[str, dict]:
    """Города с цифрами по площадкам общей страницы (T-137).

    Строки «все площадки» у города в дампе нет, поэтому сумма складывается из
    пар tg, vk, max. `city_section` считается сборщиком по тем же местным
    каналам, что и порог страницы, так что сумма с ним сходится.
    """
    out: dict[str, dict] = {}
    for r in rows:
        if r["platform"] not in CITY_PLATFORMS:
            continue
        city = out.setdefault(r["city_slug"], {"slug": r["city_slug"], "name": r["name"],
                                               "channels": 0, "platforms": 0})
        city["channels"] += r["channels"]
        city["platforms"] += 1 if r["channels"] else 0
    return out


def build_section_map(db) -> dict:
    """Подборки карты разделов (`sitemap-sections.xml`) по порядку.

    Каждая подборка — `kind` (platform, category, pair, city_pair, city), `url`,
    `channels` и ключ: `platform`, `slug`, `city`. Главная в список не входит,
    есть ли она в карте — `root`. Страница «Все подборки» подборкой не считается.
    """
    rows = db.sections()
    root = any(r["platform"] == "" and r["category_slug"] == "" and r["channels"]
               for r in rows)
    entries = []
    for row in rows:
        platform, slug, count = row["platform"], row["category_slug"], row["channels"]
        # Пустой раздел в карту не идёт: приглашать краулера на пустую
        # страницу незачем. Подборки 18+ тоже (T-160): они вне индекса.
        if not count or slug == ADULT_CATEGORY:
            continue
        item = dict(platform=platform, slug=slug, city="", channels=count,
                    name=row.get("category_name"))
        if platform and not slug:
            entries.append(dict(item, kind="platform", url=f"/{platform}"))
        elif slug and not platform and count >= MIN_LANDING_CHANNELS:
            entries.append(dict(item, kind="category",
                                url=f"/category/{quote(slug, safe='')}"))
        elif slug and platform and count >= MIN_LANDING_CHANNELS:
            entries.append(dict(item, kind="pair", url=category_url(slug, platform)))
    # Города (T-134): только пары с собственной страницей.
    city_rows = db.city_sections()
    entries += [dict(kind="city_pair", url=city_url(r["city_slug"], r["platform"]),
                     platform=r["platform"], slug="", city=r["city_slug"],
                     channels=r["channels"], name=r["name"])
                for r in city_pages(city_rows)]
    # Общая страница города (T-137), кроме городов с каналами на одной
    # площадке: её список совпадает со страницей этой площадки.
    entries += [dict(kind="city", url=city_url(c["slug"]), platform="", slug="",
                     city=c["slug"], channels=c["channels"], name=c["name"])
                for c in sorted(city_totals(city_rows).values(), key=lambda c: c["slug"])
                if c["channels"] >= MIN_LANDING_CHANNELS and c["platforms"] > 1]
    return dict(root=root, entries=entries, sections=rows, city_rows=city_rows)


def section_paths(section_map: dict) -> list[str]:
    """Пути файла `sitemap-sections.xml` по порядку: главная, «Все подборки»,
    подборки. «Все подборки» стоит, только если есть хоть одна подборка."""
    paths = ["/"] if section_map["root"] else []
    if section_map["entries"]:
        paths.append(HUB_URL)
    return paths + [e["url"] for e in section_map["entries"]]


def section_file_paths(section_map: dict) -> list[str]:
    """Всё содержимое `sitemap-sections.xml`: подборки и отдельные страницы."""
    return section_paths(section_map) + [REKLAMA_URL]


def file_rows(db, state, number: int, chunk: int) -> list[dict]:
    """Карточки файла карты `sitemap-channels-<number>.xml` при открытом
    составе (`state.active`): группа файла по id, не больше `chunk`."""
    group = file_group(number)
    if not group or not state.size(*group):
        return []
    return db.sitemap_group(*group, limit=chunk)


class SchemaMoved(RuntimeError):
    """Живая схема сменилась, пока собирался список: он смесь двух дампов."""


def open_paths(db, chunk: int) -> tuple[str, list[str] | None]:
    """Весь открытый состав сайта: пути подборок и карточек ровно как в карте.

    Возвращает имя схемы, по которой собран состав, и пути. Путей нет (`None`),
    если в живом дампе нет отметки открытых карточек (`index_state().active`
    ложно): тогда карта отдаёт все карточки кусками по id, и открытым составом
    это не является. Ротация схемы посреди сборки — `SchemaMoved`.
    """
    state = db.index_state()
    if not state.active:
        return state.schema, None
    paths = section_file_paths(build_section_map(db))
    for number in group_files(state):
        paths += [channel_path(r["platform"], r["username_lower"])
                  for r in file_rows(db, state, number, chunk)]
    if db.build().schema != state.schema:
        raise SchemaMoved(state.schema)
    return state.schema, paths
