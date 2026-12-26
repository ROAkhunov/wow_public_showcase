"""Микросервис публичной витрины (T-61): адреса, шаблоны, заголовки для краулера.

Страницы отдаются готовым серверным HTML без единой строчки клиентского JS —
решение об архитектуре: каталог неинтерактивен, а краулеру и Core Web Vitals так
лучше всего. Отсюда же inline-SVG вместо графика на JS.

Адреса каналов (`/tg/example_channel`) переигрывать нельзя: смена адресов после
индексации обнуляет накопленный индекс, а он и есть цель направления.
"""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from datetime import timezone
from email.utils import format_datetime, parsedate_to_datetime
from functools import partial
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse, PlainTextResponse,
                               RedirectResponse, Response)
from fastapi.templating import Jinja2Templates

from app import card
from app import format as fmt
from app import jsonld
from app import report as rep
from app import search as srch
from app import texts as tx
from app.chart import SHARE_HEIGHT, SHARE_PAD_Y, SHARE_WIDTH, share_chart, sparkline
from app.db import Page, Showcase, ShowcaseBusy, ShowcaseUnavailable, pages_in
from app.links import wow_url
from app.query import (FLAGS, RANGES, SEARCH_SORT_NAMES, SEARCH_URL, SORT_NAMES, SORTS,
                       Filters, SearchQuery, parse, parse_search)
from app.settings import PLATFORM_CODES, PLATFORM_NAMES, PLATFORMS, Settings, from_env
from app.llms import llms_text
from app.topics import CITY_HEADINGS, city_heading
from app.v2.app import UiSwitch, create_front
from app.sitemap import (ADULT_CATEGORY, CITY_PLATFORMS, HUB_URL, MIN_LANDING_CHANNELS,
                         REKLAMA_URL, build_section_map, category_url, channel_path, city_pages,
                         city_totals, city_url, file_group, file_rows, group_files,
                         section_file_paths)

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "design-system"

log = logging.getLogger("showcase")

#: значение X-Robots-Tag, когда сайт открыт, но страница в индекс не нужна.
FOLLOW_ONLY = "noindex, follow"
CLOSED = "noindex, nofollow"

#: что из дизайн-системы отдаётся наружу. Каталог целиком монтировать нельзя:
#: рядом с этими файлами лежат `specimen.html` и превью компонентов, а это
#: лишние индексируемые страницы на публичном домене.
PUBLIC_ASSETS = ("index.css", "tokens.css", "components.css", "fonts/fonts.css",
                 "favicon.svg", "favicon.ico", "apple-touch-icon.png", "og-cover.png",
                 "v2/v2.css", "v2/v2.js", "v2/analytics.js", "v2/mark.svg",
                 "v2/favicon.ico", "v2/apple-touch-icon.png", "v2/max.png")


#: сколько тематик стоит в колонке фильтров без раскрытия «Показать все»
#: (T-66, разбор скриншотов PO 23.08).
CATEGORIES_PINNED = 12

#: сколько похожих каналов стоит в подвале карточки.
SIMILAR_LIMIT = 8
#: через сколько секунд вернуться, если все соединения с базой заняты (503).
BUSY_RETRY_AFTER = 30

#: страницы города (T-134): заголовок по площадкам, `{}` это город в
#: родительном падеже. Порядок ключей задаёт и выбор площадки при
#: равенстве на `/city/<slug>`. YT здесь нет: на дампе 24.09 у него не больше
#: семи местных каналов на город, до порога не дотягивает ни один. Строка под
#: заголовком и описание с T-160.1 собираются в `texts.city_pair_texts`.
CITY_TEXTS = CITY_HEADINGS


# Площадки городских страниц (`CITY_PLATFORMS`) живут в `app.sitemap`: по ним
# отбираются подборки карты. Заголовки выше обязаны покрывать ровно их.
assert tuple(CITY_TEXTS) == CITY_PLATFORMS

#: сколько городов стоит в колонке фильтров без раскрытия «Показать все»
#: (T-137). Остальные под `details`, по алфавиту, с поиском.
CITIES_PINNED = 10


#: страница «Все подборки» (T-160.1): ссылки ровно на подборки карты разделов.
HUB_NAME = "Все подборки"

#: сколько карточек тематик и городов видно на «Все подборки» без «Ещё»:
#: два ряда по четыре на десктопе (решение PO 20.10 по прототипу).
#: параметры нового вида, которых не было в прежнем (`app.v2.query`): в robots.txt закрыты.
V2_CLOSED = ("city", "rate_min", "rate_max", "grow_min", "grow_max", "adv_min", "adv_max", "order", "ret",
             "adviews", "product", "dir", "kind")

HUB_PINNED = 8


def city_title(platform: str, name_gen: str) -> str:
    return city_heading(platform, name_gen)


#: звено крошек короче стольких букв Яндекс из цепочки выбрасывает (T-160.1).
CRUMB_MIN_LETTERS = 4


def city_crumb(name: str) -> str:
    """Город в крошках: «г. Уфа», если в имени меньше четырёх букв."""
    letters = sum(ch.isalpha() for ch in name)
    return f"г. {name}" if letters < CRUMB_MIN_LETTERS else name


def alphabetical(city: dict) -> str:
    return city["name"].lower().replace("ё", "е")


def city_choices(rows: list[dict], platform: str | None) -> list[dict]:
    """Города колонки фильтров (T-137), от крупного к мелкому.

    С площадкой это пары этой площадки от порога, то есть ровно те, у которых
    есть `/city/<slug>/<platform>`. Без площадки это города с общей страницей.
    """
    if platform:
        found = [{"slug": r["city_slug"], "name": r["name"], "channels": r["channels"]}
                 for r in rows
                 if r["platform"] == platform and r["channels"] >= MIN_LANDING_CHANNELS]
    else:
        found = [c for c in city_totals(rows).values()
                 if c["channels"] >= MIN_LANDING_CHANNELS]
    return sorted(found, key=lambda c: (-c["channels"], alphabetical(c)))


def split_cities(cities: list[dict], selected: str | None) -> tuple[list[dict], list[dict]]:
    """Видимые города колонки и хвост под `details`.

    Первые CITIES_PINNED по числу каналов, хвост по алфавиту: в нём ищут
    глазами по названию. Выбранный город виден всегда, как выбранная тематика.
    """
    visible = cities[:CITIES_PINNED]
    rest = sorted(cities[CITIES_PINNED:], key=alphabetical)
    if selected and not any(c["slug"] == selected for c in visible):
        visible = visible + [c for c in rest if c["slug"] == selected]
        rest = [c for c in rest if c["slug"] != selected]
    return visible, rest


def split_categories(categories: list[dict], selected: str | None) -> tuple[list[dict], list[dict]]:
    """Видимые тематики колонки и остальные под `<details>`.

    Первые {CATEGORIES_PINNED} по числу каналов видны всегда. Выбранная
    тематика видна тоже всегда, даже если по счёту она в хвосте: иначе человек
    не понимает, где стоит текущий выбор (DoD T-66).
    """
    visible = categories[:CATEGORIES_PINNED]
    rest = categories[CATEGORIES_PINNED:]
    if selected and not any(c["category_slug"] == selected for c in visible):
        for i, c in enumerate(rest):
            if c["category_slug"] == selected:
                visible = visible + [c]
                rest = rest[:i] + rest[i + 1:]
                break
    return visible, rest


def positive_int(raw: str) -> int | None:
    """Целое из строки адреса, или None, если это не номер.

    Проверяется ASCII, а не только `isdigit`: юникодные «цифры» вроде `²` и `⁵`
    ему подходят, а `int()` их уже не берёт — и `?page=²` отвечал бы пятисоткой
    вместо 404. Это тот же класс, что 422 на `/sitemap-abc.xml`: краулеру на
    неизвестный адрес нужна страница 404, а не ошибка сервера.
    """
    if not (raw.isascii() and raw.isdigit()):
        return None
    number = int(raw)
    return number if number >= 1 else None


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or from_env()
    app = FastAPI(title="Fomobase", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.db = Showcase(settings.dsn, settings.pool_min, settings.pool_max,
                            settings.pool_wait, settings.author_links)

    app.state.search = srch.Index(settings.search_index)

    templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
    templates.env.filters.update(num=fmt.num, pct=fmt.pct, signed=fmt.signed,
                                 date_ru=fmt.date_ru, week_ru=fmt.week_ru, clip=fmt.clip,
                                 clip_lines=fmt.clip_lines,
                                 strip_ad_contacts=fmt.strip_ad_contacts,
                                 reach=fmt.reach, reach_promise=fmt.reach_promise)
    templates.env.globals.update(plural=fmt.plural, platform_names=PLATFORM_NAMES,
                                 platform_codes=PLATFORM_CODES, platforms=PLATFORMS,
                                 city_platforms=CITY_PLATFORMS, max_back=rep.MAX_BACK,
                                 settings=settings, wow_url=wow_url, tx=tx,
                                 hub_url=HUB_URL, channel_path=channel_path,
                                 search_url=SEARCH_URL, suggest_min=srch.SUGGEST_MIN)
    app.state.templates = templates

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        app.state.db.close()

    app.router.lifespan_context = lifespan

    @app.middleware("http")
    async def robots_header(request: Request, call_next):
        """Один переключатель на весь сайт, как требует спека.

        Закрыт — `noindex` на каждом ответе. Открыт — в индекс идут карточки и
        первые страницы разделов, а вторая и дальше отдают `noindex, follow`:
        краулер проходит их насквозь до карточек, а клонов в индексе не копится.
        """
        response = await call_next(request)
        if settings.noindex:
            response.headers["X-Robots-Tag"] = CLOSED
        elif getattr(request.state, "robots", None):
            response.headers["X-Robots-Tag"] = request.state.robots
        return response

    def render(request: Request, template: str, status: int = 200, **context) -> HTMLResponse:
        # Форма, «спасибо», политика и 404 служат обоим видам: у нового своя обёртка.
        layout = "v2/base.html" if request.scope.get("fb_ui") else "base.html"
        return templates.TemplateResponse(
            request=request, name=template, status_code=status,
            context={"noindex": settings.noindex, "layout": layout, **context})

    def not_found(request: Request, what: str = "Страница не найдена") -> HTMLResponse:
        return render(request, "404.html", status=404, what=what)

    def freshness(build) -> dict:
        """Заголовки давности страницы. Всё содержимое сайта меняется разом —
        новой сборкой дампа, поэтому и метка у страниц общая: имя схемы."""
        # Время сборки приезжает в часовом поясе базы, а в заголовке HTTP
        # время только по Гринвичу — иначе format_datetime отказывается его
        # печатать вовсе.
        return {"ETag": f'W/"{build.schema}"',
                "Last-Modified": format_datetime(build.built_at.astimezone(timezone.utc),
                                                 usegmt=True)}

    def unchanged(request: Request, marks: dict) -> Response | None:
        """Ответ 304, если у краулера уже есть эта версия страницы.

        Обход каталога это 143 тысячи страниц каждый раз заново; условный
        запрос экономит краулеру выкачку, а нам отдачу.
        """
        asked = request.headers.get("if-none-match")
        if asked == marks["ETag"]:
            return Response(status_code=304, headers=marks)
        if asked:
            # Метка другая — страница другая, даже если дата та же: так бывает
            # после возврата из нового вида (RFC 9110, 13.1.3).
            return None
        since = request.headers.get("if-modified-since")
        if since:
            try:
                if parsedate_to_datetime(since) >= parsedate_to_datetime(marks["Last-Modified"]):
                    return Response(status_code=304, headers=marks)
            except (TypeError, ValueError):
                return None
        return None

    def page_number(request: Request) -> int | None:
        """Номер страницы из `?page=`, или None, если такой страницы не бывает.

        Мусор, ноль и отрицательные — это несуществующий адрес, а не первая
        страница: подставив первую, мы завели бы бесконечное число адресов с
        одинаковым содержанием (US19).
        """
        return positive_int(request.query_params.get("page", "1"))

    def catalog_page(request: Request, *, kind: str, base_url: str,
                     platform: str | None = None, category: str | None = None,
                     category_name: str | None = None,
                     section: str | None = None, counts: dict | None = None,
                     landing: bool = False, city: dict | None = None):
        """Один ход всех каталожных страниц: номер → адрес → выборка → рендер.

        Каталог, раздел площадки и раздел категории отличаются только заголовком
        и условием выборки, поэтому пагинация, её 404 и нормализация адреса
        живут в одном месте.

        `kind` — тип подборки для текстов, крошек и блока «Что в подборке»
        (T-160.1): root, platform, category, pair, city_pair, city. `city` —
        строка справочника городов (слаг, имя, родительный падеж).

        Порядок проверок важен: номер страницы разбирается ПЕРВЫМ. Мусор в нём
        означает несуществующую страницу, и адрес с мусором в двух местах должен
        отдавать 404 сразу, а не редиректиться перед этим.
        """
        n = page_number(request)
        if n is None:
            return not_found(request, "Такой страницы каталога нет")

        # Канонический адрес собирается заново и сравнивается со строкой
        # запроса целиком. Так одним правилом закрываются и мусор в значении, и
        # пустые поля формы, и переставленные ключи, и чужие метки кампаний:
        # список один, и адрес у него один.
        # На городе тематика работает параметром (T-137), срезается `?cat=`
        # только там, где тематика уже задана адресом.
        filters, _ = parse(request.query_params, allow_category=category is None)
        # `?cat=` склеенного дубля (T-160.1) переезжает на основную тематику
        # сразу каноническим адресом: его могли запомнить робот и закладки.
        if filters.category:
            main = app.state.db.category_main(filters.category)
            if main:
                moved = Filters(filters.ranges, filters.flags, main, filters.sort)
                return RedirectResponse(moved.url(base_url, n), status_code=301)
        if request.url.query != filters.query(n):
            return RedirectResponse(filters.url(base_url, n), status_code=301)

        city_slug = city["city_slug"] if city else None
        page = app.state.db.catalog(platform=platform, category=category,
                                    page=n, size=settings.page_size, filters=filters,
                                    city=city_slug,
                                    platforms=CITY_PLATFORMS if city else None)
        # Страница за последней — такой же несуществующий адрес, как неизвестный
        # канал: пустой список со статусом 200 краулер копил бы себе в индекс.
        if n > page.pages and (n > 1 or page.total):
            return not_found(request, "Такой страницы каталога нет")
        # Фильтрованный адрес в индекс не идёт: написаний много, содержимое
        # пересекается. Проходить насквозь краулеру никто не мешает, но и
        # ссылок туда для него нет (`nofollow` плюс `robots.txt`).
        if page.number > 1 or filters.active:
            request.state.robots = FOLLOW_ONLY
        build = app.state.db.build()
        # Тематика известна не у всех: под фильтром по ней исчезает три четверти
        # каталога. Обе цифры приезжают колонками дампа — считать их на каждый
        # показ дорого, а зашить в шаблон значит протухнуть на первой же сборке.
        coverage = None
        if category and build.categories_covered:
            coverage = (f"Тематика известна у {fmt.num(build.categories_covered)} "
                        f"каналов из {fmt.num(build.channels_total)}: "
                        "у остальных её ещё не собрали.")
        # Тематика раздела задаёт выбор жёстко (адрес `/category/<slug>`), а на
        # каталоге и разделе площадки её несёт `?cat=` в фильтрах — источник
        # разный, а «что подсвечено в колонке» один (T-66).
        selected_category = category or filters.category
        categories_visible, categories_rest = split_categories(
            app.state.db.categories(), selected_category)

        # Пары «площадка + тематика», у которых есть собственный адрес: колонка
        # фильтров ведёт на него, а не на параметр. Тонкие пары остаются
        # параметром — заводить под них страницу незачем (T-83).
        landings = landing_pairs()
        # Канонический адрес фильтрованной пары — посадочная страница. Сам
        # `?cat=` остаётся рабочим адресом (по нему ходят люди из колонки), но
        # в индекс идёт один из двух.
        canonical_url = None
        # У города с `?cat=` своего адреса нет: посадочная T-83 это другой
        # список, без города.
        if (platform and filters.category and not landing and not city
                and page.number == 1 and (platform, filters.category) in landings):
            canonical_url = category_url(filters.category, platform)

        # Цифры подборки (T-160.1): срезы, компании и вывод посчитал сборщик.
        # На главной сравнивать не с чем, 18+ вне индекса — там их нет. Блок
        # стоит только на канонической первой странице: с фильтром или
        # сортировкой список уже не подборка целиком. Фраза вывода идёт и в
        # description, поэтому цифры читаются на любой странице подборки.
        numbers = None
        if kind != "root" and category != ADULT_CATEGORY:
            numbers = app.state.db.landing(platform or "", category or "", city_slug or "")
        block = (tx.digest(numbers, build.built_at)
                 if numbers and page.number == 1 and not filters.active else None)
        words = page_texts(kind, page, build, numbers, platform=platform,
                           category=category, category_name=category_name, city=city,
                           filtered=filters.active)
        crumbs = trail(kind, words["h1"], build, category=category,
                       category_name=category_name, city=city)

        # Блок «Город» колонки фильтров (T-137). У YT городских страниц нет,
        # блока там тоже нет. Набор городов зависит от площадки: чип ведёт на
        # страницу, которая есть.
        city_filter = None
        if platform != "yt":
            city_rows = app.state.db.city_sections()
            cities = city_choices(city_rows, platform)
            if cities or city:
                visible, rest = split_cities(cities, city_slug)
                city_filter = {
                    "selected": city_slug, "visible": visible, "rest": rest,
                    "names": sorted(cities, key=alphabetical),
                    # Площадки выбранного города, у которых есть страница:
                    # чип площадки ниже порога молча снимал бы город.
                    "platforms": {r["platform"] for r in city_pages(city_rows)
                                  if r["city_slug"] == city_slug},
                }

        # Организация и сайт — разметка корня, а не каждой страницы: на
        # внутренних она ничего не добавляет, зато весит на 143 тысячах.
        root = base_url == "/" and not filters.active and page.number == 1
        marks = freshness(build)
        already = unchanged(request, marks)
        if already is not None:
            return already
        response = render(request, "catalog.html", page=page, words=words, crumbs=crumbs,
                          base_url=base_url, section=section, filters=filters,
                          page_url=partial(filters.url, base_url),
                          sorts=SORTS, sort_names=SORT_NAMES, build=build,
                          coverage_line=coverage, selected_category=selected_category,
                          counts=counts or {}, categories_visible=categories_visible,
                          categories_rest=categories_rest, built_at=build.built_at,
                          canonical_url=canonical_url, landings=landings,
                          digest=block, city_filter=city_filter,
                          ld=jsonld.item_list(settings.site_origin, words["h1"], page.rows,
                                              offset=(page.number - 1) * settings.page_size),
                          ld_crumbs=(jsonld.breadcrumbs(settings.site_origin, crumbs)
                                     if crumbs else None),
                          ld_org=jsonld.organization(settings.site_origin) if root else None,
                          ld_site=jsonld.website(settings.site_origin) if root else None)
        response.headers.update(marks)
        return response

    def landing_pairs() -> set:
        """Пары «площадка + тематика» с собственным адресом.

        Цифры приезжают из дампа посчитанными: сколько каналов в паре, знает
        сборщик. Порог отсекает тонкие страницы — их в карте сайта и в колонке
        фильтров быть не должно.
        """
        return {(row["platform"], row["category_slug"])
                for row in app.state.db.sections()
                if row["platform"] and row["category_slug"]
                and row["channels"] >= MIN_LANDING_CHANNELS}

    def thick_category(slug: str) -> bool:
        """Набрала ли тематика каналов на собственную страницу в индексе."""
        row = app.state.db.section("", slug)
        return bool(row) and row["channels"] >= MIN_LANDING_CHANNELS

    # Карта разделов на схему (T-160.1): схема после сборки не меняется, а
    # нужна карта крошкам каждой подборки. Держим только боевую схему.
    section_maps: dict[str, dict] = {}
    section_maps_lock = threading.Lock()

    def section_map(build=None) -> dict:
        """Подборки карты разделов (`sitemap-sections.xml`) по порядку.

        Один список у карты, у страницы «Все подборки» и у крошек (T-160.1):
        ссылка с них ведёт только на адрес из карты. Каждая подборка —
        `kind` (platform, category, pair, city_pair, city), `url`, `channels`
        и ключ: `platform`, `slug`, `city`. Главная в список не входит, есть ли
        она в карте — `root`. Отбор живёт в `app.sitemap` (T-163), его же
        берёт отправитель IndexNow. Тот же отбор повторяет сборщик, считая первые
        страницы подборок: правка там — правка в сборщике (`_index_sections_sql`,
        T-160). Страница «Все подборки» подборкой не считается.

        Считается один раз на схему дампа: полные выборки `section` и
        `city_section` на каждый ответ подборки крошкам не нужны.
        """
        schema = (build or app.state.db.build()).schema
        with section_maps_lock:
            known = section_maps.get(schema)
        if known is not None:
            return known
        made = build_section_map(app.state.db)
        # Пока карта считалась, боевая схема могла смениться ротацией: тогда
        # карта уже не той схемы и в кэш под старым именем не идёт.
        if app.state.db.build().schema == schema:
            with section_maps_lock:
                section_maps.clear()
                section_maps[schema] = made
        return made

    def page_texts(kind: str, page: Page, build, numbers: dict | None, *,
                   platform: str | None, category: str | None,
                   category_name: str | None, city: dict | None,
                   filtered: bool = False) -> dict:
        """H1, title, строка под заголовком и description подборки (T-160.1, п. 6).

        Число каналов — `page.total`, а на странице с фильтром или `?cat=` —
        число подборки без фильтра, как на первой странице (решение по
        умолчанию 41): «В базе 7 тг-каналов» на `/tg?cat=x` было бы неправдой.
        Цифры площадок и подборки берутся из карты разделов на схему.
        """
        phrase = tx.first_phrase(numbers)
        n = page.number
        smap = section_map(build)
        sections = {(r["platform"], r["category_slug"]): r["channels"]
                    for r in smap["sections"]}
        city_slug = city["city_slug"] if city else None
        city_rows = [r for r in smap["city_rows"] if r["city_slug"] == city_slug]
        if kind in ("platform", "category", "pair"):
            whole = sections.get((platform or "", category or ""))
        elif kind == "city_pair":
            whole = next((r["channels"] for r in city_rows if r["platform"] == platform), None)
        elif kind == "city":
            whole = (city_totals(city_rows).get(city_slug) or {}).get("channels")
        else:
            whole = None
        total = whole if filtered and whole is not None else page.total
        if kind == "platform":
            return tx.platform_texts(platform, total, build.built_at, n)
        if kind == "category":
            counts = {p: c for (p, slug), c in sections.items() if slug == category and p}
            return tx.category_texts(category_name, total, counts, phrase, n)
        if kind == "pair":
            return tx.pair_texts(category, category_name, platform, total, phrase, n)
        if kind == "city_pair":
            return tx.city_pair_texts(city_title(platform, city["name_gen"]), platform,
                                      city["name_gen"], total, phrase, n)
        if kind == "city":
            counts = {r["platform"]: r["channels"] for r in city_rows}
            return tx.city_texts(city["name_gen"], total, counts, phrase, n)
        subtitle = "Аудитория, охваты и реклама по данным открытых источников"
        return dict(h1="Каталог каналов", title=f"Каталог каналов — {fmt.BRAND}",
                    subtitle=subtitle, description=subtitle)

    def trail(kind: str, h1: str, build, *, category: str | None,
              category_name: str | None, city: dict | None) -> list:
        """Крошки подборки (T-160.1, п. 6.7): от «Все подборки» до самой
        страницы. Звено ведёт только на адрес из карты разделов (на схему, без
        выборок на ответ); общей страницы города нет в карте — звена города
        нет вовсе, тематики нет в карте (18+, тонкая) — звено текстом без
        ссылки, в разметку оно не идёт. Город короче четырёх букв — «г. Уфа»:
        звено короче четырёх знаков Яндекс выбрасывает (решение 40). У главной
        крошек нет."""
        if kind == "root":
            return []
        out = [(HUB_NAME, HUB_URL)]
        if kind in ("pair", "city_pair"):
            mapped = {e["url"] for e in section_map(build)["entries"]}
            if kind == "pair":
                url = f"/category/{quote(category, safe='')}"
                out.append((category_name, url if url in mapped else None))
            elif city_url(city["city_slug"]) in mapped:
                out.append((city_crumb(city["name"]), city_url(city["city_slug"])))
        if kind == "category":
            out.append((category_name, None))
        elif kind == "city":
            out.append((city_crumb(city["name"]), None))
        else:
            out.append((h1, None))
        return out

    # ── каталог и разделы ────────────────────────────────────────────────
    @app.get("/", response_class=HTMLResponse)
    def catalog(request: Request):
        return catalog_page(request, kind="root", base_url="/",
                            counts=app.state.db.platform_counts())

    def moved_category(request: Request, slug: str, tail: str = "") -> Response | None:
        """301 со старого адреса склеенной тематики на основную (T-160.1).

        Дубль после склейки в дампе не живёт, его пару с основной сборщик кладёт
        в `category_alias`. Хвост адреса (площадка, `?page=`) едет как был.
        """
        main = app.state.db.category_main(slug)
        if not main:
            return None
        target = f"/category/{quote(main, safe='')}{tail}"
        if request.url.query:
            target += f"?{request.url.query}"
        return RedirectResponse(target, status_code=301)

    @app.get("/category/{slug}", response_class=HTMLResponse)
    def category(request: Request, slug: str):
        name = app.state.db.category_name(slug)
        if not name:
            return moved_category(request, slug) or not_found(request, "Такой категории нет")
        # Пара «площадка плюс тематика» несимметрична намеренно: живёт она
        # параметром внутри раздела площадки. Зеркальный параметр площадки на
        # адресе тематики дал бы одному списку два адреса.
        # Зеркальный параметр площадки на адресе тематики дал бы одному списку
        # два адреса. С T-83 у пары есть собственная страница, и параметр ведёт
        # на неё, а не на раздел площадки с `?cat=`.
        chosen = request.query_params.get("platform")
        if chosen in PLATFORMS:
            if (chosen, slug) in landing_pairs():
                return RedirectResponse(category_url(slug, chosen), status_code=301)
            return RedirectResponse(f"/{chosen}?cat={quote(slug)}", status_code=301)
        # Тонкая тематика (T-156) людям нужна, индексу нет. 18+ тоже (T-160).
        if not thick_category(slug) or slug == ADULT_CATEGORY:
            request.state.robots = FOLLOW_ONLY
        return catalog_page(request, kind="category", base_url=f"/category/{quote(slug)}",
                            category=slug, category_name=name)

    # Посадочная «площадка + тематика» (T-83): «телеграм-каналы про финансы» —
    # тот самый низкочастотный запрос, ради которого затевалась витрина. До
    # сих пор этот список жил параметром `?cat=` под `noindex`, то есть в
    # индексе его не было вовсе. Адрес `/tg/<slug>` занят карточками канала,
    # поэтому тематика идёт первой.
    #
    # Регистрируется здесь, до `/{platform}/{username}`: маршруты разбираются
    # по порядку, и карточка канала перехватила бы адрес.
    @app.get("/category/{slug}/{platform}", response_class=HTMLResponse)
    def category_on_platform(request: Request, slug: str, platform: str):
        if platform not in PLATFORMS:
            return not_found(request, "Такой площадки нет")
        name = app.state.db.category_name(slug)
        if not name:
            return (moved_category(request, slug, f"/{platform}")
                    or not_found(request, "Такой категории нет"))
        # Ниже порога собственной страницы у пары нет: тонкую страницу краулеру
        # показывать незачем, список остаётся доступен параметром в разделе.
        if (platform, slug) not in landing_pairs():
            return not_found(request, "Такой подборки нет")
        # Подборка 18+ открывается людям, но в индекс не идёт (T-160).
        if slug == ADULT_CATEGORY:
            request.state.robots = FOLLOW_ONLY
        return catalog_page(request, kind="pair", base_url=category_url(slug, platform),
                            platform=platform, category=slug, category_name=name,
                            section=platform, landing=True)

    # Страницы города (T-134): «телеграм-каналы Казани» и «группы Москвы» —
    # главный непокрытый спрос по Вордстату 23.09. Регистрируются до
    # `/{platform}` и `/{platform}/{username}` по той же причине, что посадочная
    # выше: иначе `/city/kazan` разобралась бы как карточка канала.
    @app.get("/city/{slug}/{platform}", response_class=HTMLResponse)
    def city_on_platform(request: Request, slug: str, platform: str):
        if platform not in CITY_TEXTS:
            return not_found(request, "Такой площадки нет")
        city = app.state.db.city(slug)
        if not city:
            return not_found(request, "Такого города нет")
        rows = [r for r in city_pages(app.state.db.city_sections(city_slug=slug))
                if r["platform"] == platform]
        if not rows:
            return not_found(request, "Такой подборки нет")
        return catalog_page(request, kind="city_pair", base_url=city_url(slug, platform),
                            platform=platform, section=platform, city=city)

    # Общая страница города (T-137): местные каналы tg, vk, max вместе. Порог
    # тот же, что у пары, но по всем трём площадкам; YT не в счёт, у него нет
    # городских страниц.
    @app.get("/city/{slug}", response_class=HTMLResponse)
    def city_any(request: Request, slug: str):
        city = app.state.db.city(slug)
        if not city:
            return not_found(request, "Такого города нет")
        if app.state.db.city_local_count(slug, CITY_PLATFORMS) < MIN_LANDING_CHANNELS:
            return not_found(request, "Такой подборки нет")
        return catalog_page(request, kind="city", base_url=city_url(slug), city=city)

    # Поиск города из колонки фильтров (T-137): форма GET без JS. Площадка и
    # тематика текущей страницы едут скрытыми полями и сохраняются. Ищется
    # город с общей страницей; если у него нет страницы на этой площадке,
    # ведём на общую, а не на 404.
    @app.get("/city", response_class=HTMLResponse)
    def city_search(request: Request):
        q = (request.query_params.get("q") or "").strip()
        platform = request.query_params.get("platform")
        cat = (request.query_params.get("cat") or "").strip()
        found = []
        for slug in (app.state.db.cities_named(q) if q else []):
            rows = app.state.db.city_sections(city_slug=slug)
            total = city_totals(rows).get(slug)
            if total and total["channels"] >= MIN_LANDING_CHANNELS:
                found.append((total["channels"], slug, rows))
        if not found:
            return not_found(request, "Такого города нет")
        _, slug, rows = max(found, key=lambda f: f[0])
        paged = platform in CITY_TEXTS and any(r["platform"] == platform
                                               for r in city_pages(rows))
        target = city_url(slug, platform if paged else None)
        if cat:
            # Склеенный дубль тематики сразу основной (T-160.1), без второго 301.
            cat = app.state.db.category_main(cat) or cat
            target += f"?cat={quote(cat, safe='')}"
        return RedirectResponse(target, status_code=301)

    # ── «Все подборки» (T-160.1) ─────────────────────────────────────────
    # Подборки были связаны только чипами колонки фильтров и картой сайта, а
    # `/city` без запроса отвечает 404. Страница ведёт ровно на подборки карты
    # разделов: тот же список, что у `sitemap-sections.xml`. Регистрируется до
    # `/{platform}`, иначе адрес разобрался бы как раздел площадки.
    @app.get(HUB_URL, response_class=HTMLResponse)
    def podborki(request: Request):
        build = app.state.db.build()
        marks = freshness(build)
        already = unchanged(request, marks)
        if already is not None:
            return already
        sections = section_map(build)
        entries = sections["entries"]
        by_key = {(r["platform"], r["category_slug"]): r for r in sections["sections"]}
        order = {p: i for i, p in enumerate(PLATFORMS)}

        def chips(kind: str, field: str, value: str) -> list[dict]:
            found = [e for e in entries if e["kind"] == kind and e[field] == value]
            return sorted(found, key=lambda e: order.get(e["platform"], len(order)))

        def biggest_first(item: dict) -> tuple:
            return -item["channels"], (item["name"] or "").lower().replace("ё", "е")

        platforms = sorted(
            (dict(e, views_median=by_key[(e["platform"], "")]["views_median"],
                  ads_share=by_key[(e["platform"], "")]["ads_share"])
             for e in entries if e["kind"] == "platform"),
            key=lambda e: order.get(e["platform"], len(order)))
        topics = sorted(
            (dict(e, views_median=by_key[("", e["slug"])]["views_median"],
                  ads_share=by_key[("", e["slug"])]["ads_share"],
                  pairs=chips("pair", "slug", e["slug"]))
             for e in entries if e["kind"] == "category"),
            key=biggest_first)
        # Город в списке, если в карте есть его общая страница или пара. Имя
        # ведёт на общую страницу, а без неё на единственную пару: город на
        # одной площадке карта как копию пары не берёт (T-137).
        totals = city_totals(sections["city_rows"])
        cities = []
        for slug in dict.fromkeys(e["city"] for e in entries if e["city"]):
            general = next((e for e in entries if e["kind"] == "city" and e["city"] == slug),
                           None)
            pairs = chips("city_pair", "city", slug)
            cities.append(dict(name=totals[slug]["name"], channels=totals[slug]["channels"],
                               url=(general or pairs[0])["url"], pairs=pairs))
        cities.sort(key=biggest_first)
        hub = dict(
            platforms=platforms, topics=topics, cities=cities, total=len(entries),
            topic_pairs=sum(1 for e in entries if e["kind"] == "pair"),
            city_pairs=sum(1 for e in entries if e["kind"] == "city_pair"),
            pinned=HUB_PINNED)
        response = render(request, "podborki.html", hub=hub, nav_on="podborki",
                          built_at=build.built_at)
        response.headers.update(marks)
        return response

    # ── статика дизайн-системы ───────────────────────────────────────────
    # Регистрируется до `/{platform}`, иначе раздел-заглушка перехватит адрес.
    @app.get("/assets/{path:path}")
    def asset(request: Request, path: str):
        font = path.startswith("fonts/") and path.endswith(".woff2") and path.count("/") == 1
        if path not in PUBLIC_ASSETS and not font:
            return not_found(request, "Такого файла нет")
        # Белого списка мало: имя файла в нём проверяется как строка, а из
        # каталога наружу уводит и обратный слэш («fonts/..\..\ключ.woff2»).
        # Решает уже разобранный путь, а не догадки о том, что считать
        # разделителем на этой системе.
        target = (ASSETS_DIR / path).resolve()
        if not target.is_relative_to(ASSETS_DIR.resolve()) or not target.is_file():
            return not_found(request, "Такого файла нет")
        # `no-cache` это не «не кэшируй», а «спроси перед использованием»:
        # файл остаётся в кэше браузера, но при заходе проверяется по ETag и
        # возвращается 304. Без заголовка браузер кэширует по своей эвристике,
        # и правка стилей доезжает до людей через сутки — PO 07.09 смотрел
        # новую разметку со старым CSS и видел сбитую вёрстку.
        # У стилей и скриптов нового вида в адресе метка содержимого: поменялся
        # файл — поменялся адрес, поэтому их можно не перепроверять никогда.
        stamped = path in ("v2/v2.css", "v2/v2.js", "v2/analytics.js") and request.query_params.get("v")
        return FileResponse(target, headers={
            "Cache-Control": "public, max-age=31536000, immutable" if stamped else "no-cache"})

    # ── знак сайта ───────────────────────────────────────────────────────
    # Оба адреса браузер и iOS дёргают с корня сами, без ссылок в разметке,
    # поэтому регистрируются до `/{platform}`: заглушка раздела иначе ответит
    # на них страницей 404, и во вкладке останется пустой лист.
    @app.get("/favicon.ico")
    def favicon():
        return FileResponse(ASSETS_DIR / "favicon.ico", media_type="image/x-icon")

    @app.get("/apple-touch-icon.png")
    def apple_touch_icon():
        return FileResponse(ASSETS_DIR / "apple-touch-icon.png", media_type="image/png")

    # ── краулер ──────────────────────────────────────────────────────────
    # Регистрируются до `/{platform}`: маршруты разбираются по порядку, и
    # каталог-заглушка перехватил бы и robots.txt, и карту сайта.
    # Ключ IndexNow (T-163): Яндекс сверяет его по `/<ключ>.txt`. Ключа в
    # окружении нет — маршрута нет, и любой `/<x>.txt` как прежде уходит в
    # `/{platform}` и отвечает 404.
    if settings.indexnow_key:
        key = settings.indexnow_key

        @app.get(f"/{key}.txt", response_class=PlainTextResponse)
        def indexnow_key():
            return PlainTextResponse(key)

    @app.get("/robots.txt", response_class=PlainTextResponse)
    def robots(request: Request):
        # ShapBot (T-156): 30 тысяч запросов в час, не поисковик, robots.txt
        # не читает. Закрывает его 403 в nginx, блок здесь для порядка.
        shapbot = "User-agent: ShapBot\nDisallow: /\n\n"
        if settings.noindex:
            body = ("# Витрина закрыта от индексации до подтверждения владельца.\n"
                    f"{shapbot}User-agent: *\nDisallow: /\n")
        else:
            # Запреты поимённо по ключам, а не шаблоном на любую строку
            # запроса: шаблон накрыл бы `?page`, то есть единственный путь
            # краулера к 140 тысячам страниц каналов.
            closed = "".join(f"Disallow: /*?*{key}=\n"
                             for key in (*RANGES, *FLAGS, "cat", "sort", "posts", "back"))
            pages = ""
            if settings.front_open:
                # Условия, порядок и личные страницы нового вида.
                closed += "".join(f"Disallow: /*?*{key}=\n" for key in V2_CLOSED)
                pages = "Disallow: /*?*ui=\nDisallow: /compare\nDisallow: /list\nDisallow: /api/\nDisallow: /feedback\n"
            # Форма ОС не индексируется: в закрытой ветке и так всё закрыто.
            # Clean-param для Яндекса: то же самое, что перечисленные выше
            # Disallow, но дешевле для обхода — параметр не закрывает адрес, а
            # склеивает его с чистым.
            # `back` тут не фильтр, а адрес возврата в кнопке карточки (T-96):
            # содержимое у карточки с ним и без него одно и то же, и в индексе
            # нужен один адрес. Краулеру он не нужен: обход идёт корневой
            # пагинацией и картой сайта, где ссылки чистые.
            own_params = f"Clean-param: {'&'.join(V2_CLOSED)}\n" if settings.front_open else ""
            clean = "&".join((*RANGES, *FLAGS, "cat", "sort", "posts", "back"))
            body = (f"{shapbot}User-agent: *\nAllow: /\n{closed}"
                    f"{pages}Disallow: /report\nDisallow: /report/thanks\n"
                    f"Disallow: {SEARCH_URL}\n"
                    f"Disallow: /privacy\n"
                    f"Clean-param: {clean}\n{own_params}"
                    # Хвосты рекламных ссылок: страница та же самая.
                    "Clean-param: utm_source&utm_medium&utm_campaign&utm_content&utm_term&yclid&ysclid&gclid&fbclid\n\n"
                    f"Sitemap: {settings.site_origin}/sitemap.xml\n")
        return PlainTextResponse(body)

    @app.get("/llms.txt", response_class=PlainTextResponse)
    def llms(request: Request):
        """Описание сайта для ИИ-поисковиков. Списки живые, ссылки — только на адреса из карты сайта."""
        build = app.state.db.build()
        entries = section_map(build)["entries"]
        return PlainTextResponse(llms_text(settings.site_origin, entries, build, settings.front_open))

    def sitemap_chunks() -> int:
        return pages_in(app.state.db.channels_total(), settings.sitemap_chunk)

    @app.get("/sitemap.xml")
    def sitemap_index(request: Request):
        # С T-160 в карте только открытые карточки, по файлу на группу под
        # закреплённым номером. Дамп без признака — карта как раньше: все
        # карточки кусками по id.
        state = app.state.db.index_state()
        files = group_files(state) if state.active else range(1, sitemap_chunks() + 1)
        xml = app.state.templates.get_template("sitemap_index.xml").render(
            files=files, origin=settings.site_origin, front=settings.front_open)
        return Response(xml, media_type="application/xml")

    # Разделы отдельным файлом карты, а не в общей нумерации: карточек 143
    # тысячи и они режутся на куски, а разделов две сотни. Регистрируется до
    # `/sitemap-{number}.xml`: там номер разбирается руками и на «sections»
    # ответил бы 404.
    @app.get("/sitemap-sections.xml")
    def sitemap_sections(request: Request):
        # Подборки одним списком с «Все подборки» (T-160.1): ни одной ссылки
        # оттуда вне карты. Сама она в карте второй, после главной; число
        # подборок (`build_meta.index_sections`, T-160) её не считает.
        # Список путей общий с отправителем IndexNow (T-163, `app.sitemap`).
        urls = section_file_paths(section_map())
        # `lastmod` у разделов нет (T-160): он был датой сборки у всех сразу и
        # каждое утро объявлял, что изменился весь сайт.
        xml = app.state.templates.get_template("sitemap_sections.xml").render(
            urls=urls, origin=settings.site_origin)
        return Response(xml, media_type="application/xml")

    # Номер принимается строкой и проверяется руками: на `/sitemap-abc.xml`
    # валидатор FastAPI ответил бы своим JSON с кодом 422, а краулеру на
    # неизвестный адрес нужна страница 404.
    def channels_file(request: Request, number: str) -> Response:
        n = positive_int(number)
        if n is None:
            return not_found(request, "Такого файла карты сайта нет")
        state = app.state.db.index_state()
        if state.active:
            # T-160: файл группы. Пустая группа и ничей номер — 404.
            group = file_group(n)
            size = state.size(*group) if group else 0
            if not size:
                return not_found(request, "Такого файла карты сайта нет")
            if size > settings.sitemap_chunk:
                log.warning("карта сайта: в группе %s%s карточек %d, больше предела файла "
                            "%d — файл обрезан", group[0],
                            f" {group[1]}" if group[1] else "", size, settings.sitemap_chunk)
            rows = file_rows(app.state.db, state, n, settings.sitemap_chunk)
        else:
            if n > sitemap_chunks():
                return not_found(request, "Такого файла карты сайта нет")
            rows = app.state.db.sitemap_chunk(n, settings.sitemap_chunk)
        xml = app.state.templates.get_template("sitemap.xml").render(
            rows=rows, origin=settings.site_origin)
        return Response(xml, media_type="application/xml")

    # Файлы карточек под этим именем с T-159: Search Console 12.10 запомнил
    # `sitemap-2.xml` как «Не получено» и не перечитывает его, новое имя
    # читается с чистого листа. Регистрируется до `/sitemap-{number}.xml`:
    # тот разобрал бы «channels-1» как номер и ответил 404.
    @app.get("/sitemap-channels-{number}.xml")
    def sitemap_channels(request: Request, number: str):
        return channels_file(request, number)

    # Старые имена файлов карточек (до T-159). В индексе их нет, но Google их
    # помнит, поэтому отдают прежнее содержимое, а не 404 и не редирект.
    # Убрать, когда в Search Console (Файлы Sitemap) не останется строк
    # `sitemap-{n}.xml`.
    @app.get("/sitemap-{number}.xml")
    def sitemap_chunk(request: Request, number: str):
        return channels_file(request, number)

    # ── форма «Сообщить о неточности» (T-67) ─────────────────────────────
    # Регистрируются до `/{platform}`, иначе `/report` разобрался бы как
    # раздел несуществующей площадки, а `/report/thanks` — как страница
    # канала «thanks» на площадке «report».
    def known_channel(platform: str | None, username_lower: str | None) -> str | None:
        """Имя канала, если такая пара есть в дампе. Ссылка на канал строится
        только по ней: подставленная в адрес выдумка иначе увела бы на 404."""
        if not (platform and username_lower):
            return None
        return app.state.db.channel_name(platform, username_lower)

    def thanks_url(platform: str | None, username_lower: str | None,
                   back: str | None) -> str:
        """Адрес страницы «спасибо» с дорогой назад. Параметры нужны только
        ссылкам: запись обращения уже сделана, обновление страницы второй не
        создаёт (PRG, T-67)."""
        q = []
        if platform and username_lower:
            q += [("platform", platform), ("channel", username_lower)]
        if back:
            q.append(("back", back))
        return "/report/thanks" + ("?" + urlencode(q) if q else "")

    def report_page(request: Request, form: rep.ReportForm, status: int = 200) -> HTMLResponse:
        request.state.robots = CLOSED
        channel_name = known_channel(form.platform, form.username_lower)
        # Возврат на канал предлагается, только если канал в дампе есть.
        cancel_url = rep.back_or_channel(
            form.back, form.platform if channel_name else None,
            form.username_lower if channel_name else None)
        return render(request, "report.html", status=status, form=form,
                      channel_name=channel_name, kinds=rep.KINDS,
                      cancel_url=cancel_url,
                      max_details=rep.MAX_DETAILS, max_email=rep.MAX_EMAIL,
                      honeypot_field=rep.HONEYPOT_FIELD)

    @app.get("/report", response_class=HTMLResponse)
    def report_get(request: Request):
        platform, username_lower = rep.channel_params(
            request.query_params.get("platform"), request.query_params.get("channel"), PLATFORMS)
        return report_page(request, rep.ReportForm(
            platform=platform, username_lower=username_lower,
            back=rep.safe_back(request.query_params.get("back"))))

    @app.post("/report")
    async def report_post(request: Request):
        body = await request.form()
        form = rep.parse(body, platforms=PLATFORMS)
        if body.get(rep.HONEYPOT_FIELD):
            # Приманка заполнена — молча принимаем, в базу не пишем.
            return RedirectResponse(
                thanks_url(form.platform, form.username_lower, form.back), status_code=303)

        if not form.ok:
            return report_page(request, form, status=422)

        details = form.details[:rep.MAX_DETAILS]
        if len(form.details) > rep.MAX_DETAILS:
            log.info("обращение обрезано до %d символов (%s/%s)",
                     rep.MAX_DETAILS, form.platform, form.username_lower)
        try:
            app.state.db.submit_report(
                platform=form.platform, username_lower=form.username_lower,
                kind=form.kind, details=details, email=form.email or None,
                referrer=request.headers.get("referer"))
        except Exception:
            # Потерять обращение молча нельзя (правило проекта): это error,
            # а не debug, и текст обращения остаётся в логе.
            log.error("не удалось записать обращение (%s/%s, %s): %r",
                     form.platform, form.username_lower, form.kind, details)
            form.errors["_"] = "Не получилось отправить, попробуйте ещё раз."
            return report_page(request, form, status=500)
        return RedirectResponse(
            thanks_url(form.platform, form.username_lower, form.back), status_code=303)

    @app.get("/report/thanks", response_class=HTMLResponse)
    def report_thanks(request: Request):
        request.state.robots = CLOSED
        platform, username_lower = rep.channel_params(
            request.query_params.get("platform"), request.query_params.get("channel"), PLATFORMS)
        channel_name = known_channel(platform, username_lower)
        channel_url = f"/{platform}/{username_lower}" if channel_name else None
        # Возврат к выдаче показывается только если он ведёт не туда же, куда
        # две другие ссылки: три дороги в одно место читаются как ошибка.
        # С каналом сравнивается путь без хвоста: с T-73 обращение со страницы
        # ленты приносит `?posts=N#feed`, и точное сравнение не совпало бы
        # никогда — на «спасибо» встали бы две кнопки в одно место. С корнем
        # сравнение остаётся точным: отфильтрованная выдача это тот же корень с
        # параметрами, по пути она бы совпала, и человек потерял бы фильтры.
        # Режется сначала по `#`, потом по `?`: фрагмент в адресе всегда
        # последний, и `?` внутри него — уже часть фрагмента, так что обрезка в
        # другом порядке даёт другой ответ на `/tg/name#feed?x`. Обе стороны
        # проверяются на пустоту: `channel_url` бывает None (канала нет в
        # дампе), и наивная запись упала бы на `back=None`.
        back = rep.safe_back(request.query_params.get("back"))
        back_path = back.split("#", 1)[0].split("?", 1)[0] if back else None
        same_channel = bool(back_path) and back_path == channel_url
        # Адрес для акцентной кнопки: та же страница ленты, с которой ушли.
        # Снимается до обнуления `back` — иначе переменная всегда пустая, и
        # кнопка молча остаётся на сегодняшнем поведении. Заполняется только
        # при совпадении: `back or channel_url` увёл бы «Вернуться к каналу»
        # на каталожную выдачу, когда обращение пришло из каталога.
        channel_href = back if same_channel else None
        if same_channel or back == "/":
            back = None
        return render(request, "report_thanks.html", channel_name=channel_name,
                      channel_url=channel_url, channel_href=channel_href, back=back)

    # ── политика обработки данных (T-95) ─────────────────────────────────
    # Регистрируется до `/{platform}`: заглушка раздела иначе перехватит адрес
    # и ссылка из плашки и подвала привела бы на 404. Страница служебная и в
    # индекс не идёт — как обе страницы формы обращений.
    @app.get("/privacy", response_class=HTMLResponse)
    def privacy(request: Request):
        request.state.robots = CLOSED
        # Дата сборки нужна не самой политике, а подвалу: без неё строка внизу
        # обрывалась на «Данные собраны из открытых источников», и подвал на
        # этой странице отличался от всех остальных.
        return render(request, "privacy.html", built_at=app.state.db.build().built_at)

    # ── доля рекламы по неделям (T-213.6) ────────────────────────────────
    # Регистрируется до `/{platform}`. Параметры адреса не читаются вовсе:
    # ссылка из СМИ с меткой открывается без редиректа.
    # Подпись до первой закрытой недели: списки каналов собираются по двум
    # полным неделям, у MAX это январь.
    share_soon = {"tg": "4 января", "vk": "4 января", "yt": "4 января", "max": "25 января"}

    @app.get(REKLAMA_URL, response_class=HTMLResponse)
    def ad_share_page(request: Request):
        build = app.state.db.build()
        marks = freshness(build)
        if request.scope.get("fb_ui"):
            # Обёртка нового вида: своя метка, иначе после смены вида или стилей пришёл бы 304.
            marks["ETag"] = f'W/"{build.schema}-v2-{app.state.templates.env.globals["v2_version"]}"'
        already = unchanged(request, marks)
        if already is not None:
            return already
        weeks, rule_days = app.state.db.ad_share()
        blocks = []
        for code in ("tg", "vk", "yt", "max"):
            own = [w for w in weeks if w["platform"] == code]
            blocks.append(dict(code=code, name=PLATFORM_NAMES[code], soon=share_soon[code],
                               last=own[-1] if own else None,
                               chart=share_chart(own, rule_days)))
        response = render(request, "reklama.html", blocks=blocks, built_at=build.built_at,
                          updated=max((w["closed_on"] for w in weeks), default=None),
                          chart_width=SHARE_WIDTH, chart_height=SHARE_HEIGHT, chart_pad=SHARE_PAD_Y,
                          robots=None if settings.front_open and not settings.noindex else CLOSED)
        response.headers.update(marks)
        return response

    # ── поиск ────────────────────────────────────────────────────────────
    # Каналы ищутся в отдельном файле (`app/search.py`), Postgres отдаёт только
    # строки одной страницы. Стоит до `/{platform}`, иначе адрес ушёл бы туда.
    search_menus: dict[str, tuple] = {}

    def search_choices(build) -> tuple[list[tuple], list[tuple]]:
        """Тематики и города для списков фильтра; схема после сборки не меняется."""
        known = search_menus.get(build.schema)
        if known is None:
            cities = sorted(city_choices(app.state.db.city_sections(), None), key=alphabetical)
            known = ([(c["category_slug"], c["category_name"])
                      for c in app.state.db.categories()],
                     [(c["slug"], c["name"]) for c in cities])
            search_menus.clear()
            search_menus[build.schema] = known
        return known

    @app.get(SEARCH_URL, response_class=HTMLResponse)
    def search(request: Request):
        n = page_number(request)
        if n is None:
            return not_found(request, "Такой страницы поиска нет")
        # Выдача поиска в индекс не идёт: написаний запроса бесконечно много.
        request.state.robots = FOLLOW_ONLY
        q = srch.clean_query(request.query_params.get("q"))
        build = app.state.db.build()
        categories, cities = search_choices(build)
        query = parse_search(request.query_params, q=q, platforms=PLATFORMS,
                             cities={slug for slug, _ in cities})
        # Пустые поля формы и чужие метки из адреса убираются. Сравниваются
        # пары, а не строка: пробел браузер пишет и `+`, и `%20`.
        if request.query_params.multi_items() != query.pairs(n):
            return RedirectResponse(query.url(n), status_code=302)

        page, found, trouble = Page([], 0, 1, settings.page_size), None, None
        try:
            who = srch.handle(q)
            if who and who.platform and not query.filtered:
                # Ссылка на канал ведёт сразу на карточку, в том числе прежний
                # адрес переименованного канала.
                target = app.state.search.channel(who)
                if not target:
                    moved = app.state.db.alias_target(who.platform, who.name)
                    target = (who.platform, moved) if moved else None
                if target:
                    return RedirectResponse(channel_path(*target), status_code=302)
            if len(q) < srch.MIN_QUERY:
                trouble = "short"
            elif srch.foreign_link(q):
                trouble = "link"
            else:
                found = app.state.search.search(query, n, settings.page_size)
                page = Page(app.state.db.channels_by_ids(found.ids), found.total, n,
                            settings.page_size)
        except srch.SearchTooBroad:
            trouble = "broad"
        except srch.SearchUnavailable as exc:
            log.warning("поиск недоступен: %s", exc)
            trouble = "down"
        if not trouble and n > page.pages:
            return not_found(request, "Такой страницы поиска нет")
        response = render(request, "search.html", status=503 if trouble == "down" else 200,
                          query=query, page=page, found=found, trouble=trouble,
                          page_url=query.url, sort_names=SEARCH_SORT_NAMES, build=build,
                          built_at=build.built_at, category_options=categories, city_options=cities,
                          nav_on="search")
        if trouble == "down":
            response.headers["Retry-After"] = str(BUSY_RETRY_AFTER)
        return response

    @app.get(f"{SEARCH_URL}/suggest")
    def suggest(request: Request):
        """Подсказки при наборе. В Postgres не ходит вовсе."""
        request.state.robots = FOLLOW_ONLY
        q = srch.clean_query(request.query_params.get("q"))
        rows = []
        if len(q) >= srch.SUGGEST_MIN:
            try:
                rows = app.state.search.suggest(q)
            except srch.SearchTooBroad:
                pass
            except srch.SearchUnavailable as exc:
                log.warning("подсказки недоступны: %s", exc)
                return JSONResponse({"items": []}, status_code=503)
        return JSONResponse({"items": [
            {"name": r["name"], "url": channel_path(r["platform"], r["uname"]),
             "code": PLATFORM_CODES[r["platform"]], "platform": r["platform"],
             "subs": fmt.num(r["subscribers"])} for r in rows]})

    # ── разделы площадок и страница канала ───────────────────────────────
    @app.get("/{platform}", response_class=HTMLResponse)
    def platform_section(request: Request, platform: str):
        if platform not in PLATFORMS:
            return not_found(request)
        return catalog_page(request, kind="platform", base_url=f"/{platform}",
                            platform=platform, section=platform)

    @app.get("/{platform}/{username}", response_class=HTMLResponse)
    def channel(request: Request, platform: str, username: str):
        if platform not in PLATFORMS:
            return not_found(request)
        # У канала ровно один адрес, и он в нижнем регистре. Иначе одна и та же
        # страница жила бы по двум адресам, а страницы-клоны роняют оценку
        # домена целиком (US19). Регистр приводим до похода в базу.
        if username != username.lower():
            return RedirectResponse(f"/{platform}/{username.lower()}", status_code=301)
        # `posts` это номер страницы ленты, а не фильтр: мусор в нём означает
        # несуществующую страницу, то есть 404, а не нормализацию адреса.
        raw = request.query_params.get("posts")
        feed = 1 if raw is None else (positive_int(raw) or 0)
        if not feed:
            return not_found(request, "Такой страницы ленты нет")
        if raw == "1":
            return RedirectResponse(f"/{platform}/{username}", status_code=301)

        row = app.state.db.channel(platform, username, feed_page=feed,
                                   feed_size=settings.feed_size,
                                   feed_first=settings.feed_first)
        if not row:
            # Канал мог сменить имя на площадке, а адрес страницы собран из
            # имени. Прежний адрес отвечает переездом, а не 404: иначе каждое
            # переименование сжигало бы накопленный по адресу индекс (T-83).
            moved = app.state.db.alias_target(platform, username)
            if moved:
                return RedirectResponse(f"/{platform}/{quote(moved)}", status_code=301)
            return not_found(request, "Такого канала в базе нет")
        # Страниц ленты у канала с тремя постами и меньше одна, и `?posts=2` у
        # него 404, а не та же лента вторым адресом (T-146).
        if feed > row["feed_pages"]:
            return not_found(request, "Такой страницы ленты нет")
        if feed > 1:
            request.state.robots = FOLLOW_ONLY
        elif row.get("index_grp") is None and app.state.db.index_state().active:
            # T-160: карточка вне первого этапа и открытых волн. Страница та же
            # и отвечает 200, краулер проходит её насквозь, но в индекс она не
            # идёт. Группу ставит сборщик (`index_grp`), витрина её только читает.
            request.state.robots = FOLLOW_ONLY
        build = app.state.db.build()
        marks = freshness(build)
        already = unchanged(request, marks)
        if already is not None:
            return already
        name = row["display_name"] or row["username"]
        # Плашка города на аватарке (T-146): у местного канала, чья пара
        # «площадка + город» проходит порог страницы города (T-134).
        city_plaque = None
        if row.get("is_local") and row.get("city_slug"):
            pairs = city_pages(app.state.db.city_sections(
                pairs=[(row["platform"], row["city_slug"])]))
            city_plaque = pairs[0]["name"] if pairs else None
        author = card.is_author(row)
        page_feed = None
        if feed > 1:
            page_feed = card.first_new_post(feed, settings.feed_first, settings.feed_size)
        more_feed = None
        if feed < row["feed_pages"]:
            more_feed = card.first_new_post(feed + 1, settings.feed_first, settings.feed_size)
        # Блок похожих внизу карточки: до T-83 страница канала была тупиком —
        # 143 тысячи карточек связаны только вверх, и краулер добирался до
        # глубины перебором 2 700 страниц пагинации.
        # Адрес возврата для кнопки «В каталог» из старых ссылок с `?back=`:
        # с T-154 каталог хвост не ставит, но адреса с ним живут в выдаче
        # поисковиков и закладках. Пришёл он из браузера, поэтому проверяется
        # тем же `safe_back`, что и возврат формы обращений (T-73), иначе
        # параметр уводит на чужой домен. Пустой `back` кнопке подбирает
        # скрипт `_back_link.html`.
        chart = sparkline(row["history"])
        groups = card.tile_groups(row, build.show_er)
        for a in row["advertisers"]:
            a["returned"] = card.returned(a)
        near = app.state.db.near(row["id"])
        close = app.state.db.channels_by_ids(near["alike"])[:SIMILAR_LIMIT]
        response = render(request, "channel.html", c=row, family=row["family"],
                          back=rep.safe_back(request.query_params.get("back")),
                          chart=chart if chart and not chart.flat else None,
                          feed_page=feed, page_feed=page_feed, more_feed=more_feed,
                          build=build, city_plaque=city_plaque, author=author,
                          heading=card.heading(row, row["family"]),
                          runs=card.author_runs(row, row["family"]),
                          topics=card.topics_line(row, settings.page_size),
                          groups=groups, groups_below=card.groups_below(groups),
                          conclusion=card.conclusion(row),
                          returns=card.returns_line(row, author),
                          built_at=row["built_at"],
                          similar=close or app.state.db.similar(row, limit=SIMILAR_LIMIT),
                          elsewhere=app.state.db.channels_by_ids(near["links"]),
                          page_title=fmt.channel_title(row["display_name"], row["username"], platform),
                          ld=jsonld.breadcrumbs(settings.site_origin, [
                              ("Каталог", "/"),
                              (PLATFORM_NAMES[platform], f"/{platform}"),
                              (name, None)]))
        response.headers.update(marks)
        return response

    # ── дамп ещё не собран ───────────────────────────────────────────────
    @app.exception_handler(ShowcaseUnavailable)
    def no_live_schema(request: Request, exc: ShowcaseUnavailable):
        # Отказ обслуживания не уходит в тишину: правило проекта — потеря и
        # отказ это warning, а не debug (WOWlist_manage/CLAUDE.md).
        log.warning("витрина недоступна на %s: %s", request.url.path, exc)
        return render(request, "404.html", status=503,
                      what="Витрина ещё наполняется, загляните чуть позже")

    # ── все соединения с базой заняты (всплеск краулеров) ───────────────
    @app.exception_handler(ShowcaseBusy)
    def busy(request: Request, exc: ShowcaseBusy):
        # 503 + Retry-After, а не 500: краулер вернётся позже и не запишет
        # страницу в сломанные. В кэш nginx 503 не попадает (кэшируются 200,
        # 301 и 404), а прежнюю копию страницы nginx отдаёт вместо него сам.
        log.warning("перегрузка на %s: %s", request.url.path, exc)
        resp = render(request, "404.html", status=503,
                      what="Сайт сейчас перегружен, загляните через минуту")
        resp.headers["Retry-After"] = str(BUSY_RETRY_AFTER)
        return resp

    # Новый фронт — отдельное приложение; переключатель стоит снаружи и отдаёт
    # ему только посетителей с заголовком nginx (app/v2/app.py).
    app.state.front = create_front(app, settings)
    app.add_middleware(UiSwitch, front=app.state.front, opened=settings.front_open)
    return app
