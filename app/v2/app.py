"""Адреса нового фронта. Отдельное приложение: прежний код о нём почти не знает.

Кому отвечать, решает `UiSwitch` ниже: nginx ставит заголовок `X-Fomobase-UI: 2`
посетителям с cookie `fb_ui=2` (а когда новый вид станет основным, всем, кроме `fb_ui=1`). Нет заголовка — отвечает прежний сайт, и новые
адреса (`/compare`, `/rankings`…) там 404. Форма, политика и служебные файлы
остаются за прежним приложением, меняется только обёртка страниц.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi.concurrency import run_in_threadpool
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.datastructures import MutableHeaders, QueryParams

from app import card, jsonld
from app import search as srch
from app import texts as tx
from app.db import ShowcaseBusy, ShowcaseUnavailable
from app.format import channel_title, clip, clip_lines, num, strip_ad_contacts
from app.query import SearchQuery
from app.report import safe_back
from app.settings import PLATFORM_CODES, PLATFORM_NAMES, PLATFORMS, Settings
from app.sitemap import ADULT_CATEGORY, MIN_LANDING_CHANNELS, REKLAMA_URL
from app.v2 import feedback as fbk
from app.v2 import view
from app.v2.query import RANGES, Query, parse, parse_ids, query_string
from app.v2.store import FrontUnavailable, Store

log = logging.getLogger("showcase")

HEADER = b"x-fomobase-ui"
COOKIE = "fb_ui"
YEAR = 365 * 24 * 3600
ASSETS = Path(__file__).resolve().parents[2] / "design-system" / "v2"

#: сколько страница живёт в кэше nginx: обычная и с условиями в адресе.
PAGE_TTL, QUERY_TTL = 3600, 600
#: когда новый вид основной, страница живёт до следующей сборки: кэш сбрасывает `deploy/cache_warmup.py`.
OPEN_TTL = 26 * 3600
MAX_COMPARE = 5
#: лидеры из горстки каналов — это просто весь список.
MIN_LEADERS = 10
MAX_LIST = 200
COMPANIES_ON_PAGE = 50
COMPANY_CHANNELS = 100
#: страница компании открыта поисковику, если реклама нашлась в стольких каналах.
COMPANY_INDEX_FROM = 3
#: хвосты рекламных ссылок. Условиями они не считаются, но и не срезаются: по ним
#: Метрика узнаёт, откуда пришёл человек.
TRACKING = ("utm_", "yclid", "ysclid", "gclid", "fbclid", "from", "ref")
PAGES_MAP = "/sitemap-pages.xml"
FOLLOW = "noindex, follow"
CLOSED = "noindex, nofollow"
#: на эти адреса отвечает прежнее приложение, страницы — в новой обёртке.
SHARED = ("/assets/", "/report", "/privacy", REKLAMA_URL, "/robots.txt", "/sitemap", "/favicon.ico", "/apple-touch-icon.png")


def own_params(request: Request) -> QueryParams:
    """Параметры адреса без рекламных меток."""
    return QueryParams([(k, v) for k, v in request.query_params.multi_items() if not k.startswith(TRACKING)])


def assets_version() -> str:
    """Метка стилей и скриптов: в адрес файлов и в ETag страниц."""
    digest = hashlib.sha256()
    for path in sorted(ASSETS.glob("*.*")):
        digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


class UiSwitch:
    """Переключатель вида. Стоит снаружи прежнего приложения.

    `?ui=new` и `?ui=old` ставят и снимают cookie и возвращают на тот же адрес.
    Сам вид приложение берёт только из заголовка: его ставит nginx, и по нему же
    разделён кэш, поэтому чужая страница из кэша прийти не может.
    """

    def __init__(self, app, front: FastAPI, opened: bool = False):
        self.app, self.front, self.opened = app, front, opened

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        params = QueryParams(scope["query_string"])
        if params.get("ui") in ("new", "old") and scope["method"] in ("GET", "HEAD"):
            return await self._turn(scope, params)(scope, receive, send)
        path = scope["path"]
        if len(path) > 1 and path.endswith("/") and path.strip("/\\") and scope["method"] in ("GET", "HEAD"):
            # Слэш в конце: постоянный переезд, FastAPI сам ответил бы 307.
            query = scope["query_string"].decode("latin-1")
            target = "/" + quote(path.strip("/\\"), safe="/@:+~!$&'()*,;=") + (f"?{query}" if query else "")
            return await RedirectResponse(target, status_code=301)(scope, receive, send)
        if path == PAGES_MAP and self.opened:
            return await self.front(scope, receive, send)
        new = dict(scope["headers"]).get(HEADER) == b"2"
        shared = path.startswith(SHARED) or path.endswith(".txt")
        # Поисковик знает один вид: пока новый на приёмке, закрыт он, потом закрыт прежний.
        if new != self.opened and not (shared and self.opened):
            send = self._closed(send)
        if new and shared:
            scope["fb_ui"] = "2"
        return await (self.front if new and not shared else self.app)(scope, receive, send)

    def _turn(self, scope, params) -> Response:
        rest = [(k, v) for k, v in params.multi_items() if k != "ui"]
        # Ведущие слэши схлопываются: `//evil.tld` браузер принял бы за чужой сайт.
        target = "/" + quote(scope["path"].lstrip("/\\"), safe="/@:+~!$&'()*,;=")
        response = RedirectResponse(target + (f"?{urlencode(rest)}" if rest else ""), status_code=302)
        if params["ui"] == "new":
            response.set_cookie(COOKIE, "2", max_age=YEAR, path="/", secure=True, httponly=True, samesite="lax")
        elif self.opened:
            response.set_cookie(COOKIE, "1", max_age=YEAR, path="/", secure=True, httponly=True, samesite="lax")
        else:
            response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Accel-Expires"] = "0"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    @staticmethod
    def _closed(send):
        async def wrapped(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Robots-Tag"] = "noindex, nofollow"
            await send(message)
        return wrapped


def create_front(old: FastAPI, settings: Settings) -> FastAPI:
    front = FastAPI(title="Fomobase v2", docs_url=None, redoc_url=None, openapi_url=None)
    store = front.state.store = Store(settings.front_file)
    db, index, templates = old.state.db, old.state.search, old.state.templates
    version = assets_version()

    def meta():
        """Дата данных для подвала; файла нет — подвал без даты, страница живёт."""
        try:
            return store.meta()
        except FrontUnavailable:
            return None

    opened = settings.front_open and not settings.noindex
    templates.env.globals.update(v2=view, v2_version=version, v2_meta=meta, v2_ranges=RANGES, v2_open=opened,
                                 v2_wrong=fbk.WRONG, v2_why=fbk.WHY, v2_trap=fbk.HONEYPOT)

    # ── общее ────────────────────────────────────────────────────────────
    def render(request: Request, template: str, status: int = 200, *, robots: str | None = None,
               **context) -> HTMLResponse:
        """`robots` — что сказать поисковику, когда новый вид открыт; None — страница в индексе."""
        robots = CLOSED if not opened else robots
        context.setdefault("canonical", request.url.path)
        context["robots"] = robots
        response = templates.TemplateResponse(request=request, name=f"v2/{template}",
                                              status_code=status, context=context)
        if status == 200:
            response.headers.update(marks())
        if robots:
            response.headers["X-Robots-Tag"] = robots
        response.headers["X-Accel-Expires"] = str(ttl(request) if status == 200 else 60 if status == 404 else 0)
        return response

    def ttl(request: Request) -> int:
        return QUERY_TTL if set(own_params(request)) - {"page"} else OPEN_TTL if opened else PAGE_TTL

    def marks() -> dict:
        return {"ETag": f'W/"{store.meta().schema}-{store.version()}-{version}"'}

    def built():
        return view.as_date(store.meta().built_at)

    def known(request: Request) -> Response | None:
        """304, если страница у посетителя уже есть. Даты нет намеренно: после
        переключения вида дата та же, а страница другая."""
        found = marks()
        if request.headers.get("if-none-match") == found["ETag"]:
            return Response(status_code=304, headers={**found, "X-Accel-Expires": str(ttl(request))})
        return None

    def missing(request: Request, what: str = "Страница не найдена") -> HTMLResponse:
        return render(request, "404.html", status=404, what=what, robots=FOLLOW, big_topics=store.topics()[:10])

    def moved(url: str, *, forever: bool = False) -> RedirectResponse:
        # Пока видов два, только 302: постоянный редирект браузер запомнит и для прежнего.
        # Канал сменил имя или темы склеили — после открытия 301, как у прежнего вида.
        return RedirectResponse(url, status_code=301 if forever and opened else 302,
                                headers={"X-Accel-Expires": "600"})

    def crumbs(*trail) -> dict:
        return jsonld.breadcrumbs(settings.site_origin, list(trail))

    def collection(name: str, url: str, rows: list[dict], offset: int = 0) -> dict:
        listed = jsonld.item_list(settings.site_origin, name, [
            dict(display_name=r["name"], username=r["username"], platform=r["platform"], username_lower=r["uname"])
            for r in rows], offset=offset)
        listed.pop("@context")
        return {"@context": "https://schema.org", "@type": "CollectionPage", "name": name,
                "url": settings.site_origin + url, "mainEntity": listed}

    @front.exception_handler(FrontUnavailable)
    @front.exception_handler(ShowcaseUnavailable)
    @front.exception_handler(ShowcaseBusy)
    def unavailable(request: Request, exc: Exception):
        log.warning("новый фронт недоступен на %s: %s", request.url.path, exc)
        response = render(request, "404.html", status=503, broken=True,
                          what="Страница сейчас не открывается")
        response.headers["Retry-After"] = "30"
        return response

    @front.exception_handler(404)
    def no_route(request: Request, exc: Exception):
        return missing(request)

    # ── подбор ───────────────────────────────────────────────────────────
    def tabs(q: Query, counts: dict[str, int], link) -> list[dict]:
        return [dict(name="Все" if not p else PLATFORM_NAMES[p], n=counts[p or ""],
                     on=q.platform == p, url=link(p)) for p in (None, *PLATFORMS)]

    def tagged(request: Request, url: str) -> str:
        """Адрес переезда вместе с рекламными метками: без них Метрика теряет источник визита."""
        marks = [(k, v) for k, v in request.query_params.multi_items() if k.startswith(TRACKING)]
        return url + ("&" if "?" in url else "?") + urlencode(marks) if marks else url

    def fewer(q: Query) -> list[dict]:
        """Что будет, если убрать одно условие: для пустой выдачи."""
        options = []
        topic = store.topic(q.topic) if q.topic else None
        city = store.city(q.city) if q.city else None
        if q.platform:
            options.append(("на всех площадках", q.but(platform=None)))
        if q.city:
            options.append((f"без города «{city['name'] if city else q.city}»", q.but(city=None)))
        if q.topic:
            options.append((f"без тематики «{topic['name'] if topic else q.topic}»", q.but(topic=None)))
        for key, (_, _, label) in RANGES.items():
            if any(k.rsplit("_", 1)[0] == key for k in q.ranges):
                options.append((f"без условия «{label}»", q.without_range(key)))
        for on, label, change in ((q.order, "с заказом у владельца тоже", dict(order=False)),
                                  (q.returned, "без «Рекламодатели возвращались»", dict(returned=False)),
                                  (q.ad_views, "без «Есть просмотры рекламы»", dict(ad_views=False)),
                                  (q.product, "без «Что уже рекламировали»", dict(product=""))):
            if on:
                options.append((label, q.but(**change)))
        found = []
        for label, other in options:
            n = store.counts(other)[other.platform or ""]
            if n:
                found.append(dict(label=label, n=n, url=catalog_url(other)))
        return found

    def catalog_url(q: Query) -> str:
        pairs = q.pairs()
        return (f"/{q.platform}" if q.platform else "/") + (f"?{query_string(pairs)}" if pairs else "")

    def conditions(q: Query, action: str = "/") -> dict:
        """Всё для строки условий: значения, списки городов и тем."""
        return dict(q=q, action=action, topics=store.topics(), cities=store.cities(),
                    products=store.has_products())

    def catalog(request: Request, *, platform=None, city=None, topic=None, base: str = "/",
                tab_url=None, nav: str = "catalog"):
        """Подбор, площадка, тема и город: одна таблица, один разбор адреса, один шаблон."""
        params = own_params(request)
        q = parse(params, platform=platform, city=city, topic=topic)
        if q is None:
            return missing(request, "Такой страницы нет")
        fixed = frozenset(k for k, v in (("city", city), ("cat", topic)) if v)
        place = store.city(q.city) if q.city else None
        theme = store.topic(q.topic) if q.topic else None
        if q.topic and not theme:
            main = db.category_main(q.topic)
            if not main:
                return missing(request, "Такой темы нет")
            return moved(tagged(request, catalog_url(q.but(topic=main))), forever=True)
        if q.city and not place:
            return missing(request, "Такого города нет")

        def link(other: Query) -> str:
            pairs = other.pairs(fixed=fixed)
            return base + (f"?{query_string(pairs)}" if pairs else "")

        # Площадка из `?platform=` формы переезжает в путь, мусор и пустые поля уходят.
        if q.platform != platform:
            return moved(tagged(request, catalog_url(q)))
        if params.multi_items() != q.pairs(fixed=fixed):
            return moved(tagged(request, link(q)))
        same = known(request)
        if same:
            return same
        found = store.listing(q, settings.page_size)
        if q.page > found.pages:
            return missing(request, "Такой страницы нет")
        usual = store.norms("all")

        def on_platform(p):
            if tab_url and not q.pairs(fixed=fixed):
                return tab_url(p)
            return catalog_url(q.but(platform=p))

        # Что задано адресом, условием не считается: `/city/kazan` — сама подборка.
        extra = q.conditions - len(fixed)
        whole = not extra                       # подборка целиком, без условий поверх адреса
        first = whole and q.page == 1 and not q.sort
        kind, slug = ("topic", topic) if topic else ("city", city) if city else ("all", "")
        group = store.norms(kind, slug)
        stats = group.get(platform or "")
        words = view.page_words(kind, group, platform=platform, place=place, theme=theme, page=q.page,
                                total=(stats or {}).get("channels") or 0, built_at=built(),
                                size=settings.page_size)
        heading = view.heading(found.total, platform=q.platform, city=place, topic=theme)
        name = words["h1"] if whole else f"{num(found.total)} {heading}"
        canonical = base
        if not whole and q.topic and not topic and not q.city and q.conditions == 1:
            canonical = view.topic_url(q.topic, q.platform)     # `/tg?cat=…` это та же посадочная
        elif whole and q.page > 1:
            canonical = f"{base}?page={q.page}"
        robots = None
        if q.topic == ADULT_CATEGORY or (kind != "all" and (stats or {}).get("channels", 0) < MIN_LANDING_CHANNELS):
            robots = FOLLOW
        context: dict = {}
        if first:
            links = tuple(p for p in PLATFORMS if group.get(p))
            context["ld"] = [collection(name, base, found.rows)]
            if kind == "all" and not platform:
                context["ld"] += [jsonld.organization(settings.site_origin), jsonld.website(settings.site_origin)]
            else:
                context["ld"].append(crumbs(*words["trail"]))
            if kind != "all":
                context |= dict(leaders=leaders(q, topic=topic, city=city),
                                block=view.about_block(kind, q, group, store.norms("all"), store.largest(q),
                                                       store.companies(topic=topic, city=city, limit=3)[0],
                                                       theme=theme, place=place),
                                sizes=view.sizes(stats, link, q),
                                on=[dict(name=PLATFORM_NAMES[p], n=group[p]["channels"], url=tab_url(p))
                                    for p in links],
                                near=near_topics(topic) if topic else near_cities(city))
            else:
                context |= home_links(platform)
        elif not whole and theme and q.conditions == 1 and q.page == 1:
            context |= dict(summary=store.norms("topic", q.topic).get(q.platform or ""), near=near_topics(q.topic))
        return render(
            request, "catalog.html", status=200 if found.total else 404, robots=robots if found.total else FOLLOW,
            canonical=canonical, nav=nav, q=q, cond=conditions(q), found=found, base=base, kind=kind, whole=whole, heading_text=heading,
            first=first, stats=stats if first and kind != "all" else None, words=words, name=name,
            rows=view.table(found.rows, usual, default_order=not q.sort),
            tabs=tabs(q, found.counts, on_platform), place=place, theme=theme, extra=extra,
            sort_link=lambda key: link(q.sorted_by(key)), default_link=link(q.but(sort=None, ascending=False)),
            page_link=lambda n: link(q.but(page=n)), fewer=fewer(q) if not found.total else [],
            clear=base if fixed else f"/{q.platform or ''}",
            empty_params=",".join(sorted({
                k.removesuffix("_min").removesuffix("_max") for k, _ in q.pairs()
                if k not in ("platform", "sort", "dir")})), **context)

    def near_topics(slug: str) -> list[dict]:
        return [dict(name=t["name"], n=t["channels"], url=view.topic_url(t["slug"])) for t in store.near_topics(slug)]

    def near_cities(slug: str) -> list[dict]:
        """Другие города: близкие по числу каналов. Координат у городов в базе нет."""
        rows = store.cities()
        at = next((i for i, c in enumerate(rows) if c["slug"] == slug), 0)
        start = max(0, min(at - 3, len(rows) - 7))
        return [dict(name=c["name"], n=c["channels"], url=view.city_url(c["slug"]))
                for c in rows[start:start + 7] if c["slug"] != slug]

    def home_links(platform: str | None) -> dict:
        """Низ главной и страниц площадок: обычные ссылки на темы и города, их обходит краулер."""
        key = platform or ""
        topics, cities = store.norm_table("topic"), store.norm_table("city")
        themes = [dict(name=t["name"], n=topics[t["slug"]][key]["channels"], url=view.topic_url(t["slug"], platform))
                  for t in store.topics() if key in topics[t["slug"]]]
        towns = [dict(name=c["name"], n=cities[c["slug"]][key]["channels"], url=view.city_url(c["slug"], platform))
                 for c in store.cities() if key in cities[c["slug"]]] if platform != "yt" else []
        order = dict(key=lambda x: (-x["n"], x["name"]))
        towns = sorted((t for t in towns if t["n"] >= MIN_LANDING_CHANNELS), **order)
        return dict(themes=sorted((t for t in themes if t["n"] >= MIN_LANDING_CHANNELS), **order),
                    towns=towns[:20], towns_total=len(store.cities()),
                    whole_base=store.norms("all") if not platform else None)

    @front.get("/", response_class=HTMLResponse)
    def main_page(request: Request):
        return catalog(request)

    def leaders(q: Query, *, topic=None, city=None) -> dict:
        companies, _ = store.companies(topic=topic, city=city, limit=5)
        if store.norms("topic" if topic else "city", topic or city)[""]["channels"] < MIN_LEADERS:
            return {}
        return dict(growth=[ranked(r, "growth", short=True) for r in store.ranking("growth", q, 5)],
                    views=[ranked(r, "views", short=True) for r in store.ranking("views", q, 5)], companies=companies,
                    whole=store.norms("topic", topic).get("") if topic else store.norms("city", city).get(""))

    @front.get("/category/{slug}", response_class=HTMLResponse)
    @front.get("/category/{slug}/{platform}", response_class=HTMLResponse)
    def topic_page(request: Request, slug: str, platform: str | None = None):
        if platform and platform not in PLATFORMS:
            return missing(request)
        if not store.topic(slug):
            main = db.category_main(slug)
            return moved(view.topic_url(main, platform), forever=True) if main else missing(request, "Такой темы нет")
        return catalog(request, platform=platform, topic=slug, base=view.topic_url(slug, platform),
                       tab_url=lambda p: view.topic_url(slug, p), nav="topics")

    @front.get("/city/{slug}", response_class=HTMLResponse)
    @front.get("/city/{slug}/{platform}", response_class=HTMLResponse)
    def city_page(request: Request, slug: str, platform: str | None = None):
        if platform and platform not in PLATFORMS:
            return missing(request)
        if not store.city(slug):
            return missing(request, "Такого города нет")
        return catalog(request, platform=platform, city=slug, base=view.city_url(slug, platform),
                       tab_url=lambda p: view.city_url(slug, p), nav="cities")

    @front.get("/city")
    def city_find(request: Request):
        """Поиск города без скриптов: одна находка сразу открывается."""
        q = (request.query_params.get("q") or "").strip()
        return moved("/cities" + (f"?{urlencode({'q': q[:60]})}" if q else ""))

    # ── темы, города, подборки ───────────────────────────────────────────
    COLUMNS = {"channels": "channels", "views": "views", "ads": "with_ads", "companies": "companies",
               "growing": "growing", "growth": "g28"}

    def sorted_norms(request: Request, items: list[dict]) -> tuple[list[dict], str, bool]:
        key = request.query_params.get("sort")
        key = key if key in COLUMNS else "channels"
        column = COLUMNS[key]
        up = 1 if request.query_params.get("dir") == "asc" else -1
        items.sort(key=lambda r: (r[column] is None, up * (r[column] or 0), r["name"]))
        return items, key, up == 1

    @front.get("/topics", response_class=HTMLResponse)
    def topics_page(request: Request):
        platform = request.query_params.get("platform")
        platform = platform if platform in PLATFORMS else None
        table = store.norm_table("topic")
        items = [dict(table[t["slug"]][platform or ""], name=t["name"], url=view.topic_url(t["slug"], platform))
                 for t in store.topics() if (platform or "") in table[t["slug"]]]
        items, key, up = sorted_norms(request, items)

        def link(p, sort, back=False):
            pairs = [(k, v) for k, v in (("platform", p), ("sort", sort if sort != "channels" else None),
                                         ("dir", "asc" if back else None)) if v]
            return "/topics" + (f"?{urlencode(pairs)}" if pairs else "")

        return known(request) or render(
            request, "topics.html", nav="topics", items=items,
            ld=[index_page("Тематики", "/topics", [(i["name"], i["url"]) for i in items])], sort=key, total=len(items),
            meta=store.meta(), collections=collections_total(),
            up=up, sort_link=lambda k: link(platform, k, k == key and not up),
            tabs=[dict(name="Все площадки" if not p else PLATFORM_NAMES[p], url=link(p, key, up), on=p == platform)
                  for p in (None, *PLATFORMS)])

    @front.get("/cities", response_class=HTMLResponse)
    def cities_page(request: Request):
        def turn(sort, back):
            pairs = [(k, v) for k, v in (("q", request.query_params.get("q")), ("sort", sort if sort != "channels" else None),
                                         ("dir", "asc" if back else None)) if v]
            return "/cities" + (f"?{urlencode(pairs)}" if pairs else "")

        table = store.norm_table("city")
        words = srch.normalize(request.query_params.get("q")).split()
        items = [dict(table[c["slug"]][""], name=c["name"], url=view.city_url(c["slug"]),
                      by={p: table[c["slug"]].get(p, {}).get("channels") for p in PLATFORMS},
                      urls={p: view.city_url(c["slug"], p) for p in PLATFORMS})
                 for c in store.cities() if all(w in srch.normalize(c["name"]) for w in words)]
        if words and len(items) == 1:
            return moved(items[0]["url"])
        items, key, up = sorted_norms(request, items)
        return known(request) or render(
            request, "cities.html", nav="cities", items=items, robots=None if items else FOLLOW,
            ld=[index_page("Города", "/cities", [(i["name"], i["url"]) for i in items])], sort=key, asked=" ".join(words),
            total=len(store.cities()), top=20 if not words else len(items),
            up=up, sort_link=lambda k: turn(k, k == key and not up))

    def collections_total() -> int:
        """Сколько подборок на «Все подборки»: площадки, темы и города вместе с их площадками."""
        topics, cities = store.norm_table("topic"), store.norm_table("city")
        return len(PLATFORMS) + sum(len(topics[t["slug"]]) for t in store.topics()) + sum(
            1 + sum(p in cities[c["slug"]] for p in PLATFORMS[:3]) for c in store.cities() if c["channels"] >= 20)

    @front.get("/podborki", response_class=HTMLResponse)
    def collections_page(request: Request):
        topics, cities, whole = store.norm_table("topic"), store.norm_table("city"), store.norms("all")

        def lines(rows, table, url, platforms):
            return [dict(name=r["name"], url=url(r["slug"]), n=r["channels"],
                         by=[(p, table[r["slug"]].get(p, {}).get("channels"), url(r["slug"], p))
                             for p in platforms]) for r in rows]

        themes = lines(store.topics(), topics, view.topic_url, PLATFORMS)
        towns = lines([c for c in store.cities() if c["channels"] >= 20], cities, view.city_url, PLATFORMS[:3])
        return known(request) or render(request, "collections.html", nav="topics", topics=themes, cities=towns,
                                        ld=[index_page("Все подборки", "/podborki", [(i["name"], i["url"]) for i in themes + towns])],
                                        whole=whole, total=collections_total())

    @front.get("/about", response_class=HTMLResponse)
    def about_page(request: Request):
        return known(request) or render(request, "about.html", nav="about", usual=store.norms("all"),
                                        meta=store.meta())

    @front.get("/menu", response_class=HTMLResponse)
    def menu_page(request: Request):
        return known(request) or render(request, "menu.html", nav="menu", robots=FOLLOW)

    # ── рейтинги ─────────────────────────────────────────────────────────
    def ranked(r: dict, kind: str, *, short: bool = False) -> dict:
        # На странице темы и города повторять их в каждой строке незачем.
        place = "" if short else " · ".join(filter(None, (r["topic"], r["city"])))
        subs = f"{view.short(r['subs'])} {view.plural_short(r['subs'])}"
        if kind in ("growth", "decline"):
            lead = (f"{view.delta(r['d28'])} {view.plural_short(abs(r['d28']))}" if r["d28"] else subs)
            value, cls = view.signed(r["g28"]), "good" if kind == "growth" else view.grow_class(r["g28"])
        elif kind == "views":
            lead, value, cls = subs, view.short(r["views"]), ""
        else:
            lead, value, cls = subs, f"{r['ret']} из {r['adv']}, {round(100 * r['ret'] / r['adv'])}%", ""
        return dict(r, url=view.channel_url(r), initials=view.initials(r["name"]), value=value, cls=cls,
                    note=" · ".join(filter(None, (lead, place))))

    @front.get("/rankings", response_class=HTMLResponse)
    def rankings_page(request: Request):
        params = own_params(request)
        q = parse(params)
        if q is None or q.page != 1 or q.sort:
            return moved("/rankings")
        if (q.topic and not store.topic(q.topic)) or (q.city and not store.city(q.city)):
            return moved("/rankings")

        def link(other: Query) -> str:
            pairs = ([("platform", other.platform)] if other.platform else []) + other.pairs()
            return "/rankings" + (f"?{query_string(pairs)}" if pairs else "")

        pairs = ([("platform", q.platform)] if q.platform else []) + q.pairs()
        if params.multi_items() != pairs:
            return moved(link(q))
        same = known(request)
        if same:
            return same
        blocks = [
            ("growth", "Растут быстрее всех", "Прирост подписчиков за 28 дней"),
            ("decline", "Теряют подписчиков быстрее всех", "Изменение за 28 дней"),
            ("views", "Больше всего просмотров", "Обычно у поста за 30 дней, без рекламы"),
            ("returns", "Рекламодатели возвращаются", "Сколько компаний и ИП пришли повторно за полгода")]
        lists = {k: store.ranking(k, q) for k, _, _ in blocks}
        return render(request, "rankings.html", nav="rankings", q=q, cond=conditions(q, "/rankings"),
                      ld=[dict(collection(t, "/rankings", lists[k]), name=f"Рейтинги каналов: {t.lower()}") for k, t, _ in blocks if lists[k]],
                      blocks=[dict(kind=k, title=t, note=n, rows=[ranked(r, k) for r in lists[k]])
                              for k, t, n in blocks],
                      tabs=[dict(name="Все площадки" if not p else PLATFORM_NAMES[p], on=q.platform == p,
                                 url=link(q.but(platform=p))) for p in (None, *PLATFORMS)])

    # ── рекламодатели ────────────────────────────────────────────────────
    @front.get("/advertisers", response_class=HTMLResponse)
    def advertisers_page(request: Request):
        params = request.query_params
        asked = " ".join(srch.normalize(params.get("q")).split())[:80]
        topic = params.get("cat") if params.get("cat") and store.topic(params["cat"]) else None
        city = params.get("city") if params.get("city") and store.city(params["city"]) else None
        kinds = store.company_kinds()
        kind = params.get("kind") if params.get("kind") in {k["kind"] for k in kinds} else None
        page = params.get("page", "1")
        if not (page.isascii() and page.isdigit()) or not 1 <= int(page) <= 10_000:
            return missing(request, "Такой страницы нет")
        page = int(page)

        def link(n: int = 1) -> str:
            pairs = [(k, v) for k, v in (("q", asked), ("cat", topic), ("city", city), ("kind", kind),
                                         ("page", n if n > 1 else None)) if v]
            return "/advertisers" + (f"?{urlencode(pairs)}" if pairs else "")

        if asked.isdigit() and len(asked) == 10 and store.company(asked):
            return moved(f"/advertisers/{asked}")
        same = known(request)
        if same:
            return same
        items, total = store.companies(name=asked, topic=topic, city=city, kind=kind,
                                       limit=COMPANIES_ON_PAGE, offset=(page - 1) * COMPANIES_ON_PAGE)
        pages = max(1, -(-total // COMPANIES_ON_PAGE))
        if page > pages:
            return missing(request, "Такой страницы нет")
        group = store.norms("topic", topic) if topic else store.norms("city", city) if city else store.norms("all")
        # Число предпринимателей известно для темы или города, но не для их пересечения.
        sole = group.get("") if not (topic and city) and not asked and not kind else None
        return render(request, "advertisers.html", status=200 if items else 404, robots=None if items else FOLLOW,
                      nav="advertisers", items=items,
                      ld=[index_page("Рекламодатели", "/advertisers", [(i["name"], f"/advertisers/{i['inn']}") for i in items])],
                      canonical="/advertisers" + (f"?page={page}" if page > 1 and not (asked or topic or city or kind) else ""), total=total, page=page,
                      pages=pages, page_link=link, asked=asked, topic=topic, city=city, kind=kind, kinds=kinds,
                      topics=store.topics(), cities=store.cities(), sole=sole,
                      widest=max((i["channels"] for i in items), default=1))

    def index_page(name: str, url: str, items: list[tuple[str, str]]) -> dict:
        """CollectionPage раздела: что в нём перечислено и куда ведёт."""
        return {"@context": "https://schema.org", "@type": "CollectionPage", "name": name,
                "url": settings.site_origin + url, "mainEntity": {"@type": "ItemList", "itemListElement": [
                    {"@type": "ListItem", "position": i, "name": n, "url": settings.site_origin + u}
                    for i, (n, u) in enumerate(items, start=1)]}}

    @front.get("/advertisers/{inn}", response_class=HTMLResponse)
    def advertiser_page(request: Request, inn: str):
        company = store.company(inn) if inn.isascii() and inn.isdigit() else None
        if not company:
            return missing(request, "Такой компании нет")
        same = known(request)
        if same:
            return same
        page = request.query_params.get("page", "1")
        pages = max(1, -(-company["channels"] // COMPANY_CHANNELS))
        if not (page.isascii() and page.isdigit()) or not 1 <= int(page[:6]) <= pages:
            return missing(request, "Такой страницы нет")
        page = int(page)
        usual = store.norms("all")
        rows = [dict(view.row(r, usual, "advertiser"), company_views=r["company_views"], last_at=r["last_at"],
                     last_url=r["last_url"], placements=r["placements"])
                for r in store.company_channels(inn, COMPANY_CHANNELS, (page - 1) * COMPANY_CHANNELS)]
        return render(request, "advertiser.html", nav="advertisers", company=company, rows=rows, page=page, pages=pages,
                      size=COMPANY_CHANNELS, page_link=lambda n: f"/advertisers/{inn}" + (f"?page={n}" if n > 1 else ""),
                      canonical=f"/advertisers/{inn}" + (f"?page={page}" if page > 1 else ""),
                      robots=None if company["channels"] >= COMPANY_INDEX_FROM else FOLLOW,
                      ld=[crumbs(("Рекламодатели", "/advertisers"), (company["name"], None))])

    # ── сравнение и список ───────────────────────────────────────────────
    @front.get("/compare", response_class=HTMLResponse)
    def compare_page(request: Request):
        asked = parse_ids(request.query_params.get("ids"), MAX_COMPARE)
        rows = store.by_ids(asked)
        same = known(request)
        if same:
            return same
        usual = store.norms("all")
        items = [view.row(r, usual, "compare") for r in rows]
        if items:
            histories = db.histories([r["id"] for r in rows])
            more = db.passports([r["id"] for r in rows])
            for item in items:
                item["spark"] = view.spark(histories.get(item["id"], []))
                item["avoid"] = (more.get(item["id"]) or {}).get("avoid")
        best = {}
        for key in ("subs", "rate", "g90"):
            values = [i[key] for i in items if i[key] is not None]
            if len(values) > 1 and max(values) > min(values):
                best[key] = max(values)
        return render(request, "compare.html", nav="compare", items=items, best=best, limit=MAX_COMPARE,
                      robots=FOLLOW)

    def list_context(ids: list[int]) -> dict:
        usual = store.norms("all")
        rows = store.by_ids(ids)
        groups = []
        for p in PLATFORMS:
            own = [r for r in rows if r["platform"] == p]
            if own:
                seen = [r["views"] for r in own if r["views"] is not None]
                groups.append(dict(code=p, name=PLATFORM_NAMES[p], n=len(own),
                                   views=sum(seen) if seen else None, seen=len(seen),
                                   subs=sum(r["subs"] or 0 for r in own),
                                   order=sum(bool(r["slug"]) for r in own)))
        return dict(rows=view.table(rows, usual, place="list"), groups=groups,
                    order=sum(bool(r["slug"]) for r in rows))

    @front.get("/list", response_class=HTMLResponse)
    def list_page(request: Request):
        ids = parse_ids(request.query_params.get("ids"), MAX_LIST)
        return known(request) or render(request, "list.html", nav="list", shared=bool(ids), limit=MAX_LIST, robots=CLOSED,
                                        **(list_context(ids) if ids else dict(rows=[], groups=[], order=0)))

    @front.get("/api/list", response_class=HTMLResponse)
    def list_part(request: Request):
        """Таблица своего списка: номера каналов знает только браузер."""
        return render(request, "_list.html", shared=False, robots=CLOSED,
                      **list_context(parse_ids(request.query_params.get("ids"), MAX_LIST)))

    @front.get("/api/channels")
    def channels_json(request: Request):
        """Строки для CSV. Комментарии к каналам добавляет браузер, сюда они не едут."""
        rows = store.by_ids(parse_ids(request.query_params.get("ids"), MAX_LIST))
        return JSONResponse({"date": store.meta().built_at[:10], "rows": [
            dict(id=r["id"], name=r["name"], url=settings.site_origin + view.channel_url(r),
                 platform=PLATFORM_NAMES[r["platform"]], views=r["views"],
                 ad=view.rough(r["views_ad"]),
                 rate=round(r["rate"], 1) if r["rate"] else None, subs=r["subs"],
                 grow=round(r["g90"], 1) if r["g90"] is not None else None, adv=r["adv"] or None,
                 topic=r["topic"], city=r["city"], order=bool(r["slug"])) for r in rows]},
            headers={"X-Accel-Expires": str(QUERY_TTL)})

    @front.get("/api/peek/{cid}", response_class=HTMLResponse)
    def peek(request: Request, cid: int):
        """Карточка канала при наведении на название: подгружается, на странице её нет."""
        rows = store.by_ids([cid]) if 0 < cid < 2**53 else []
        if not rows:
            return Response(status_code=404, headers={"X-Accel-Expires": "60"})
        history = db.histories([cid]).get(cid, [])
        return render(request, "_peek.html", c=rows[0], spark=view.spark(history), robots=CLOSED)

    # ── отзывы ───────────────────────────────────────────────────────────
    @front.post("/feedback")
    async def feedback_post(request: Request):
        """Все пять форм. Скрипт просит JSON, без скриптов человек попадает на «спасибо»."""
        body = await request.form(max_files=0, max_fields=40)
        quick = "application/json" in request.headers.get("accept", "")
        kind = body.get("kind")
        if kind not in fbk.KINDS:
            return missing(request)
        found = fbk.parse(body, kind)

        def answer(ok: bool = True, status: int = 200):
            if quick:
                return JSONResponse({"ok": ok}, status_code=status, headers={"X-Accel-Expires": "0"})
            if not ok:
                return render(request, "thanks.html", status=status, robots=CLOSED, back=found.page or "/", ok=False)
            return RedirectResponse("/feedback/thanks?" + urlencode({"back": found.page or "/"}), status_code=303)

        # Приманка заполнена: отвечаем как человеку, в базу не пишем.
        if body.get(fbk.HONEYPOT):
            return answer()
        if found.empty:
            return answer(False, 422)
        return answer() if await run_in_threadpool(keep, found) else answer(False, 500)

    def keep(found) -> bool:
        """Записать отзыв вместе с цифрами, которые сайт показывал в этот момент."""
        kind = found.kind
        own = shown = passport = None
        try:
            own = store.by_address(found.platform, found.username_lower) if found.platform else None
            if own:
                shown = dict({k: own[k] for k in ("subs", "views", "views_ad", "rate", "g90", "adv", "topic", "city")},
                             schema=store.meta().schema)
                if kind in ("wrong", "passport"):
                    passport = db.passports([own["id"]]).get(own["id"])
        except Exception as exc:
            # Цифры не прочитались: сам отзыв важнее, пишем без них.
            log.warning("отзыв без показанных цифр: %s", type(exc).__name__)
        try:
            db.submit_feedback(
                kind=kind, platform=found.platform, username_lower=found.username_lower,
                display_name=own["name"] if own else None, page=found.page, fields=found.fields, vote=found.vote,
                details=found.details, contact=found.contact, own=found.own, shown=shown,
                passport_on=passport["made_on"] if passport else None)
        except Exception as exc:
            # Молча терять обращение нельзя, поэтому текст остаётся в журнале. Текста ошибки
            # нет намеренно: Postgres пишет в него всю строку вместе с контактом.
            log.error("отзыв не записан (%s): %s, %s/%s, %s: %r", type(exc).__name__, kind, found.platform,
                      found.username_lower, found.fields, found.details)
            return False
        return True

    @front.get("/feedback/thanks", response_class=HTMLResponse)
    def feedback_thanks(request: Request):
        return render(request, "thanks.html", robots=CLOSED, ok=True,
                      back=safe_back(request.query_params.get("back")) or "/")

    # ── карта сайта: страницы, которых не было в прежнем виде ────────────
    @front.get(PAGES_MAP)
    def pages_map(request: Request):
        urls = ["/topics", "/cities", "/rankings", "/advertisers", "/about"]
        urls += [f"/advertisers/{inn}" for inn in store.company_pages(COMPANY_INDEX_FROM)[:settings.sitemap_chunk]]
        xml = templates.get_template("sitemap_sections.xml").render(urls=urls, origin=settings.site_origin)
        return Response(xml, media_type="application/xml", headers={"X-Accel-Expires": str(OPEN_TTL)})

    @front.get("/api/count")
    def count_json(request: Request):
        q = parse(request.query_params)
        return JSONResponse({"n": store.counts(q)[q.platform or ""] if q else 0},
                            headers={"X-Accel-Expires": str(QUERY_TTL)})

    # ── поиск ────────────────────────────────────────────────────────────
    @front.get("/search", response_class=HTMLResponse)
    def search_page(request: Request):
        params = request.query_params
        text = srch.clean_query(params.get("q"))
        platform = params.get("platform") if params.get("platform") in PLATFORMS else None
        page = params.get("page", "1")
        if not (page.isascii() and page.isdigit()) or not 1 <= int(page) <= 10_000:
            return missing(request, "Такой страницы нет")
        page, trouble, found, counts = int(page), None, None, {}

        def link(p, n=1):
            pairs = [(k, v) for k, v in (("q", text), ("platform", p), ("page", n if n > 1 else None)) if v]
            return "/search" + (f"?{urlencode(pairs)}" if pairs else "")

        try:
            who = srch.handle(text)
            if who and who.platform and not platform:
                target = index.channel(who)
                if not target:
                    alias = db.alias_target(who.platform, who.name)
                    target = (who.platform, alias) if alias else None
                if target:
                    return moved(view.channel_url(dict(platform=target[0], uname=target[1])))
            if len(text) < srch.MIN_QUERY:
                trouble = "short"
            elif srch.foreign_link(text):
                trouble = "link"
            else:
                counts = {p: index.search(SearchQuery(text, p), 1, 1).total for p in PLATFORMS}
                found = index.search(SearchQuery(text, platform), page, settings.page_size)
                counts[""] = found.total if not platform else index.search(SearchQuery(text), 1, 1).total
        except srch.SearchTooBroad:
            trouble = "broad"
        except srch.SearchUnavailable as exc:
            log.warning("поиск недоступен: %s", exc)
            trouble = "down"
        if trouble:
            return render(request, "search.html", status=503 if trouble == "down" else 200, nav="search", robots=FOLLOW,
                          text=text, asked_text=text, trouble=trouble, total=0, rows=[], tabs=[])
        pages = max(1, -(-found.total // settings.page_size))
        if page > pages:
            return missing(request, "Такой страницы нет")
        rows = view.table(store.by_ids(found.ids), store.norms("all"), place="search")
        view.mark_hits(rows, text)
        return render(request, "search.html", nav="search", robots=FOLLOW, text=text, asked_text=text, trouble=None, total=found.total, rows=rows,
                      mode=found.mode, shown=found.shown, page=page, pages=pages,
                      page_link=lambda n: link(platform, n),
                      tabs=[dict(name="Все" if not p else PLATFORM_NAMES[p], n=counts[p or ""], on=p == platform,
                                 url=link(p)) for p in (None, *PLATFORMS)])

    @front.get("/search/suggest")
    def suggest(request: Request):
        text = srch.clean_query(request.query_params.get("q"))
        try:
            rows = index.suggest(text) if len(text) >= srch.SUGGEST_MIN else []
        except (srch.SearchUnavailable, srch.SearchTooBroad):
            rows = []
        items = []
        for r in rows:
            own = store.by_address(r["platform"], r["uname"])
            if own:
                items.append(dict(name=own["name"], url=view.channel_url(own), platform=own["platform"],
                                  code=PLATFORM_CODES[own["platform"]], subs=view.short(own["subs"]),
                                  avatar=f"{settings.avatar_base}/{own['avatar']}" if own["avatar"] else None,
                                  initials=view.initials(own["name"])))
        return JSONResponse({"items": items})

    # ── страница канала ──────────────────────────────────────────────────
    @front.get("/{platform}", response_class=HTMLResponse)
    def platform_page(request: Request, platform: str):
        if platform not in PLATFORMS:
            return missing(request)
        return catalog(request, platform=platform, base=f"/{platform}")

    @front.get("/{platform}/{username}", response_class=HTMLResponse)
    def channel_page(request: Request, platform: str, username: str):
        if platform not in PLATFORMS:
            return missing(request)
        if username != username.lower() or own_params(request):
            return moved(tagged(request, f"/{platform}/{quote(username.lower(), safe='')}"),
                         forever=username != username.lower())
        own = store.by_address(platform, username)
        full = db.channel(platform, username, feed_first=1)
        if not own or not full:
            alias = db.alias_target(platform, username)
            if alias and alias != username:
                return moved(tagged(request, f"/{platform}/{quote(alias, safe='')}"), forever=True)
            return missing(request, "Такого канала в базе нет")
        same = known(request)
        if same:
            return same
        closed = own["adult"] or (full.get("index_grp") is None and db.index_state().active)
        return render(request, "channel.html", nav="catalog", robots=FOLLOW if closed else None,
                      canonical=view.channel_url(own), **channel_context(own, full))

    def channel_context(c: dict, full: dict) -> dict:
        platform, cid = c["platform"], c["id"]
        usual = store.norms("all")
        whole = usual.get(platform) or {}
        theme = store.topic(c["topic_slug"]) if c["topic_slug"] else None
        in_topic = store.norms("topic", theme["slug"]).get(platform, {}) if theme else {}
        history = full["history"]
        spark = view.spark(history)
        c = dict(c, subs_delta_90d=spark["last"] - spark["first"] if spark else None)
        passport = db.passports([cid]).get(cid) or {}
        inns = [a["inn"] for a in full["advertisers"] if a["inn"]]
        info = store.company_info(inns)
        advertisers = []
        for a in full["advertisers"]:
            sole = a["entity_type"] == "fl"
            company = info.get(a["inn"]) if not sole else None
            advertisers.append(dict(
                sole=sole, inn=None if sole else a["inn"], ogrn=a["ogrn"],
                name="ИП" if sole else company["name"] if company else tx.company(a["label"]),
                kind=None if sole or not company else company["kind"], page=bool(company),
                placements=a["placements_count"], visits=view.visits_text(a["visits"]),
                again=(a["visits"] or 0) >= card.RETURNED_FROM, last=view.day_short(a["last_placed_at"])))
        last_ad = max((a["last_placed_at"] for a in full["advertisers"] if a["last_placed_at"]), default=None)
        samples = db.post_samples(cid)
        owners = store.post_companies(cid)
        ads = [dict(p, owner=owners.get(p["platform_post_id"]), text=clip_lines(p["text"], 600))
               for p in samples["ads"]]
        places = full["places"] or []
        place = next((p for p in places if theme and p["category_slug"] == theme["slug"]), None)
        town = store.city(c["city_slug"]) if c["city_slug"] else None
        local = next((p for p in places if town and p["city_slug"] == town["slug"]), None)
        rank = None
        if c["subs"] is None:
            pass                    # числа нет — и места по нему нет
        elif place:
            rank = dict(n=num(place["rank"]), total=num(place["total"]), url=view.topic_url(theme["slug"], platform),
                        where=f"по подписчикам в теме «{theme['name']}» {view.IN_PLATFORM[platform]}",
                        tip="rank")
        elif local:
            rank = dict(n=num(local["rank"]), total=num(local["total"]), url=view.city_url(town["slug"], platform),
                        where=f"по подписчикам среди каналов {town['name_gen']} {view.IN_PLATFORM[platform]}",
                        tip="rank_city")
        near = db.near(cid)
        elsewhere = store.by_ids(near["links"])
        similar = [r for r in store.by_ids(near["alike"]) if not r["adult"]][:6]
        if not similar:         # ещё без эмбеддинга: соседи по теме и размеру
            similar = [r for r in store.by_ids([r["id"] for r in db.similar(full, limit=7)]) if not r["adult"]][:6]
        more = []
        if theme:
            in_all = store.norms("topic", theme["slug"]).get("") or {}
            more.append(dict(title=f"Все каналы {view.topic_about(theme)}", links=[
                (view.IN_PLATFORM[platform], view.topic_url(theme["slug"], platform), in_topic.get("channels")),
                ("на всех площадках", view.topic_url(theme["slug"]), in_all.get("channels"))]))
        if town:
            here = store.norms("city", town["slug"])
            more.append(dict(title=f"Все каналы {town['name_gen']}", links=[
                (view.IN_PLATFORM[platform], view.city_url(town["slug"], platform),
                 (here.get(platform) or {}).get("channels")),
                ("на всех площадках", view.city_url(town["slug"]), (here.get("") or {}).get("channels"))]))
        trail = [("Подбор каналов", "/"), (PLATFORM_NAMES[platform], f"/{platform}")]
        if theme:
            trail.append((theme["name"], view.topic_url(theme["slug"], platform)))
        placements = sum(a["placements_count"] for a in full["advertisers"])
        image = f"{settings.avatar_base}/{c['avatar']}" if c["avatar"] else None
        source = view.source_url(c, full["url"])
        text = passport.get("about") or clip(strip_ad_contacts(full["description"] or ""), 220)
        return dict(
            c=c, full=full, source=source, theme=theme, usual=whole, name=c["name"], initials=view.initials(c["name"]),
            order=view.order_url(c, "card") if c["slug"] else None, text=text, passport=passport,
            rank=rank, more=[m for m in more if any(n for _, _, n in m["links"])], trail=trail,
            title=channel_title(full["display_name"], full["username"], platform),
            description=view.channel_description(c, text),
            image=image, stats=view.channel_facts(c, theme, placements, built(), len(ads)),
            ld=[crumbs(*trail, (c["name"], None)),
                view.profile_ld(settings.site_origin, c, text, source, image, full.get("changed_at") or built())],
            headline=view.headline(c, whole.get("rate")), scale=view.scale(c, whole.get("rate")),
            market=view.market(c, theme, in_topic, whole), spark=spark, advertisers=advertisers,
            placements=placements, last_ad=view.day(last_ad),
            facts=[f for f in card.conclusion(dict(full, facts=[
                x for x in full["facts"] or [] if x["kind"] == "views"]))],
            returns=card.returns_line(full, False), ads=ads, plain=samples["plain"],
            similar=similar, elsewhere=elsewhere, last_post=view.day(min(filter(None, (view.as_date(full["last_post_at"]), built())), default=None)),
            platform_name=PLATFORM_NAMES[platform], in_platform=view.IN_PLATFORM[platform], clip=clip)

    return front
