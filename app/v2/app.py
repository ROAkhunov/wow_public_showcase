"""Адреса нового фронта. Отдельное приложение: прежний код о нём почти не знает.

Кому отвечать, решает `UiSwitch` ниже: nginx ставит заголовок `X-Fomobase-UI: 2`
посетителям с cookie `fb_ui=2`. Нет заголовка — отвечает прежний сайт, и новые
адреса (`/compare`, `/rankings`…) там 404. Форма, политика и служебные файлы
остаются за прежним приложением, меняется только обёртка страниц.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.datastructures import MutableHeaders, QueryParams

from app import card
from app import search as srch
from app import texts as tx
from app.db import ShowcaseBusy, ShowcaseUnavailable
from app.format import clip, clip_lines, num, strip_ad_contacts
from app.query import SearchQuery
from app.settings import PLATFORM_CODES, PLATFORM_NAMES, PLATFORMS, Settings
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
MAX_COMPARE = 5
MAX_LIST = 200
COMPANIES_ON_PAGE = 50
#: на эти адреса отвечает прежнее приложение, страницы — в новой обёртке.
SHARED = ("/assets/", "/report", "/privacy", "/robots.txt", "/sitemap", "/favicon.ico", "/apple-touch-icon.png")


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

    def __init__(self, app, front: FastAPI):
        self.app, self.front = app, front

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        params = QueryParams(scope["query_string"])
        if params.get("ui") in ("new", "old") and scope["method"] in ("GET", "HEAD"):
            return await self._turn(scope, params)(scope, receive, send)
        ui = dict(scope["headers"]).get(HEADER)
        if ui != b"2":
            return await self.app(scope, receive, send)
        path = scope["path"]
        if path.startswith(SHARED) or path.endswith(".txt"):
            scope["fb_ui"] = "2"
            return await self.app(scope, receive, self._closed(send))
        return await self.front(scope, receive, self._closed(send))

    @staticmethod
    def _turn(scope, params) -> Response:
        rest = [(k, v) for k, v in params.multi_items() if k != "ui"]
        # Ведущие слэши схлопываются: `//evil.tld` браузер принял бы за чужой сайт.
        target = "/" + quote(scope["path"].lstrip("/\\"), safe="/@:+~!$&'()*,;=")
        response = RedirectResponse(target + (f"?{urlencode(rest)}" if rest else ""), status_code=302)
        if params["ui"] == "new":
            response.set_cookie(COOKIE, "2", max_age=YEAR, path="/", secure=True, httponly=True, samesite="lax")
        else:
            response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Accel-Expires"] = "0"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    @staticmethod
    def _closed(send):
        """Новый вид в индекс не идёт целиком: поисковик знает прежние страницы."""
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

    templates.env.globals.update(v2=view, v2_version=version, v2_meta=meta, v2_ranges=RANGES)

    # ── общее ────────────────────────────────────────────────────────────
    def render(request: Request, template: str, status: int = 200, **context) -> HTMLResponse:
        response = templates.TemplateResponse(request=request, name=f"v2/{template}",
                                              status_code=status, context=context)
        if status == 200:
            response.headers.update(marks())
        response.headers["X-Accel-Expires"] = str(ttl(request) if status == 200 else 60 if status == 404 else 0)
        return response

    def ttl(request: Request) -> int:
        return QUERY_TTL if set(request.query_params) - {"page"} else PAGE_TTL

    def marks() -> dict:
        return {"ETag": f'W/"{store.meta().schema}-{store.version()}-{version}"'}

    def known(request: Request) -> Response | None:
        """304, если страница у посетителя уже есть. Даты нет намеренно: после
        переключения вида дата та же, а страница другая."""
        found = marks()
        if request.headers.get("if-none-match") == found["ETag"]:
            return Response(status_code=304, headers={**found, "X-Accel-Expires": str(ttl(request))})
        return None

    def missing(request: Request, what: str = "Страница не найдена") -> HTMLResponse:
        return render(request, "404.html", status=404, what=what)

    def moved(url: str) -> RedirectResponse:
        # Только 302: постоянный редирект браузер запомнит и для прежнего вида.
        return RedirectResponse(url, status_code=302, headers={"X-Accel-Expires": "600"})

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
                tab_url=None, template: str = "catalog.html", nav: str = "catalog", **context):
        """Подбор, тема и город: одна таблица и один разбор адреса."""
        q = parse(request.query_params, platform=platform, city=city, topic=topic)
        if q is None:
            return missing(request, "Такой страницы нет")
        fixed = frozenset(k for k, v in (("city", city), ("cat", topic)) if v)
        place = store.city(q.city) if q.city else None
        theme = store.topic(q.topic) if q.topic else None
        if q.topic and not theme:
            main = db.category_main(q.topic)
            if not main:
                return missing(request, "Такой темы нет")
            return moved(catalog_url(q.but(topic=main)))
        if q.city and not place:
            return missing(request, "Такого города нет")

        def link(other: Query) -> str:
            pairs = other.pairs(fixed=fixed)
            return base + (f"?{query_string(pairs)}" if pairs else "")

        # Площадка из `?platform=` формы переезжает в путь, мусор и пустые поля уходят.
        if q.platform != platform:
            return moved(catalog_url(q))
        if request.query_params.multi_items() != q.pairs(fixed=fixed):
            return moved(link(q))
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

        return render(
            request, template, nav=nav, q=q, cond=conditions(q), found=found, base=base,
            rows=view.table(found.rows, usual, default_order=not q.sort),
            tabs=tabs(q, found.counts, on_platform), place=place, theme=theme,
            heading=view.heading(found.total, platform=q.platform, city=place, topic=theme),
            sort_link=lambda key: link(q.sorted_by(key)), default_link=link(q.but(sort=None, ascending=False)),
            page_link=lambda n: link(q.but(page=n)), fewer=fewer(q) if not found.total else [],
            empty_params=",".join(sorted({
                k.removesuffix("_min").removesuffix("_max") for k, _ in q.pairs()
                if k not in ("platform", "sort", "dir")})), **context)

    def summary(kind: str, slug: str, platform: str | None) -> dict | None:
        """Четыре показателя темы, города или площадки."""
        return store.norms(kind, slug).get(platform or "")

    @front.get("/", response_class=HTMLResponse)
    def main_page(request: Request):
        slug = request.query_params.get("cat")
        return catalog(request, stats=summary("topic", slug, None) if slug else None)

    def leaders(q: Query, *, topic=None, city=None) -> dict:
        companies, _ = store.companies(topic=topic, city=city, limit=5)
        return dict(growth=[ranked(r, "growth") for r in store.ranking("growth", q, 5)],
                    views=[ranked(r, "views") for r in store.ranking("views", q, 5)], companies=companies)

    @front.get("/category/{slug}", response_class=HTMLResponse)
    @front.get("/category/{slug}/{platform}", response_class=HTMLResponse)
    def topic_page(request: Request, slug: str, platform: str | None = None):
        if platform and platform not in PLATFORMS:
            return missing(request)
        if not store.topic(slug):
            main = db.category_main(slug)
            return moved(view.topic_url(main, platform)) if main else missing(request, "Такой темы нет")
        first = not request.query_params
        return catalog(request, platform=platform, topic=slug, base=view.topic_url(slug, platform),
                       tab_url=lambda p: view.topic_url(slug, p), template="topic.html", nav="topics",
                       stats=summary("topic", slug, platform),
                       leaders=leaders(Query(topic=slug, platform=platform), topic=slug) if first else None)

    @front.get("/city/{slug}", response_class=HTMLResponse)
    @front.get("/city/{slug}/{platform}", response_class=HTMLResponse)
    def city_page(request: Request, slug: str, platform: str | None = None):
        if platform and platform not in PLATFORMS:
            return missing(request)
        if not store.city(slug):
            return missing(request, "Такого города нет")
        first = not request.query_params
        return catalog(request, platform=platform, city=slug, base=view.city_url(slug, platform),
                       tab_url=lambda p: view.city_url(slug, p), template="topic.html", nav="cities",
                       stats=summary("city", slug, platform),
                       leaders=leaders(Query(city=slug, platform=platform), city=slug) if first else None)

    @front.get("/city")
    def city_find(request: Request):
        """Поиск города без скриптов: одна находка сразу открывается."""
        q = (request.query_params.get("q") or "").strip()
        return moved("/cities" + (f"?{urlencode({'q': q[:60]})}" if q else ""))

    # ── темы, города, подборки ───────────────────────────────────────────
    COLUMNS = {"channels": "channels", "views": "views", "ads": "with_ads", "companies": "companies",
               "growing": "growing", "growth": "g28"}

    def sorted_norms(request: Request, items: list[dict]) -> tuple[list[dict], str]:
        key = request.query_params.get("sort")
        key = key if key in COLUMNS else "channels"
        column = COLUMNS[key]
        items.sort(key=lambda r: (r[column] is None, -(r[column] or 0), r["name"]))
        return items, key

    @front.get("/topics", response_class=HTMLResponse)
    def topics_page(request: Request):
        platform = request.query_params.get("platform")
        platform = platform if platform in PLATFORMS else None
        table = store.norm_table("topic")
        items = [dict(table[t["slug"]][platform or ""], name=t["name"], url=view.topic_url(t["slug"], platform))
                 for t in store.topics() if (platform or "") in table[t["slug"]]]
        items, key = sorted_norms(request, items)

        def link(p, sort):
            pairs = [(k, v) for k, v in (("platform", p), ("sort", sort if sort != "channels" else None)) if v]
            return "/topics" + (f"?{urlencode(pairs)}" if pairs else "")

        return known(request) or render(
            request, "topics.html", nav="topics", items=items, sort=key,
            sort_link=lambda k: link(platform, k),
            tabs=[dict(name="Все площадки" if not p else PLATFORM_NAMES[p], url=link(p, key), on=p == platform)
                  for p in (None, *PLATFORMS)])

    @front.get("/cities", response_class=HTMLResponse)
    def cities_page(request: Request):
        table = store.norm_table("city")
        words = srch.normalize(request.query_params.get("q")).split()
        items = [dict(table[c["slug"]][""], name=c["name"], url=view.city_url(c["slug"]),
                      by={p: table[c["slug"]].get(p, {}).get("channels") for p in PLATFORMS},
                      urls={p: view.city_url(c["slug"], p) for p in PLATFORMS})
                 for c in store.cities() if all(w in srch.normalize(c["name"]) for w in words)]
        if words and len(items) == 1:
            return moved(items[0]["url"])
        items, key = sorted_norms(request, items)
        return known(request) or render(
            request, "cities.html", nav="cities", items=items, sort=key, asked=" ".join(words),
            total=len(store.cities()), top=20 if not words else len(items),
            sort_link=lambda k: "/cities" if k == "channels" else f"/cities?sort={k}")

    @front.get("/podborki", response_class=HTMLResponse)
    def collections_page(request: Request):
        topics, cities, whole = store.norm_table("topic"), store.norm_table("city"), store.norms("all")

        def lines(rows, table, url, platforms):
            return [dict(name=r["name"], url=url(r["slug"]), n=r["channels"],
                         by=[(p, table[r["slug"]].get(p, {}).get("channels"), url(r["slug"], p))
                             for p in platforms]) for r in rows]

        themes = lines(store.topics(), topics, view.topic_url, PLATFORMS)
        towns = lines([c for c in store.cities() if c["channels"] >= 20], cities, view.city_url, PLATFORMS[:3])
        total = 4 + sum(1 + sum(bool(n) for _, n, _ in line["by"]) for line in themes + towns)
        return known(request) or render(request, "collections.html", nav="topics", topics=themes, cities=towns,
                                        whole=whole, total=total)

    @front.get("/about", response_class=HTMLResponse)
    def about_page(request: Request):
        return known(request) or render(request, "about.html", nav="about", usual=store.norms("all"),
                                        meta=store.meta())

    @front.get("/menu", response_class=HTMLResponse)
    def menu_page(request: Request):
        return known(request) or render(request, "menu.html", nav="menu")

    # ── рейтинги ─────────────────────────────────────────────────────────
    def ranked(r: dict, kind: str) -> dict:
        place = " · ".join(filter(None, (r["topic"], r["city"])))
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
        q = parse(request.query_params)
        if q is None or q.page != 1 or q.sort:
            return moved("/rankings")
        if (q.topic and not store.topic(q.topic)) or (q.city and not store.city(q.city)):
            return moved("/rankings")

        def link(other: Query) -> str:
            pairs = ([("platform", other.platform)] if other.platform else []) + other.pairs()
            return "/rankings" + (f"?{query_string(pairs)}" if pairs else "")

        pairs = ([("platform", q.platform)] if q.platform else []) + q.pairs()
        if request.query_params.multi_items() != pairs:
            return moved(link(q))
        same = known(request)
        if same:
            return same
        blocks = [
            ("growth", "Растут быстрее всех", "Прирост подписчиков за 28 дней"),
            ("decline", "Теряют подписчиков быстрее всех", "Изменение за 28 дней"),
            ("views", "Больше всего просмотров", "Обычно у поста за 30 дней, без рекламы"),
            ("returns", "Рекламодатели возвращаются", "Сколько компаний и ИП пришли повторно за полгода")]
        return render(request, "rankings.html", nav="rankings", q=q, cond=conditions(q, "/rankings"),
                      blocks=[dict(kind=k, title=t, note=n, rows=[ranked(r, k) for r in store.ranking(k, q)])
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
        return render(request, "advertisers.html", nav="advertisers", items=items, total=total, page=page,
                      pages=pages, page_link=link, asked=asked, topic=topic, city=city, kind=kind, kinds=kinds,
                      topics=store.topics(), cities=store.cities(), sole=sole,
                      widest=max((i["channels"] for i in items), default=1))

    @front.get("/advertisers/{inn}", response_class=HTMLResponse)
    def advertiser_page(request: Request, inn: str):
        company = store.company(inn) if inn.isascii() and inn.isdigit() else None
        if not company:
            return missing(request, "Такой компании нет")
        same = known(request)
        if same:
            return same
        usual = store.norms("all")
        rows = [dict(view.row(r, usual, "advertiser"), company_views=r["company_views"], last_at=r["last_at"],
                     last_url=r["last_url"], placements=r["placements"])
                for r in store.company_channels(inn)]
        return render(request, "advertiser.html", nav="advertisers", company=company, rows=rows)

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
        return render(request, "compare.html", nav="compare", items=items, best=best, limit=MAX_COMPARE)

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
        return known(request) or render(request, "list.html", nav="list", shared=bool(ids), limit=MAX_LIST,
                                        **(list_context(ids) if ids else dict(rows=[], groups=[], order=0)))

    @front.get("/api/list", response_class=HTMLResponse)
    def list_part(request: Request):
        """Таблица своего списка: номера каналов знает только браузер."""
        return render(request, "_list.html", shared=False,
                      **list_context(parse_ids(request.query_params.get("ids"), MAX_LIST)))

    @front.get("/api/channels")
    def channels_json(request: Request):
        """Строки для CSV. Комментарии к каналам добавляет браузер, сюда они не едут."""
        rows = store.by_ids(parse_ids(request.query_params.get("ids"), MAX_LIST))
        return JSONResponse({"date": store.meta().built_at[:10], "rows": [
            dict(id=r["id"], name=r["name"], url=settings.site_origin + view.channel_url(r),
                 platform=PLATFORM_NAMES[r["platform"]], views=r["views"],
                 ad=view.about(r["views_ad"]) if r["views_ad"] else None,
                 rate=round(r["rate"], 1) if r["rate"] else None, subs=r["subs"],
                 grow=round(r["g90"], 1) if r["g90"] is not None else None, adv=r["adv"] or None,
                 topic=r["topic"], city=r["city"], order=bool(r["slug"])) for r in rows]},
            headers={"X-Accel-Expires": str(QUERY_TTL)})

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
            return render(request, "search.html", status=503 if trouble == "down" else 200, nav="search",
                          text=text, asked_text=text, trouble=trouble, total=0, rows=[], tabs=[])
        pages = max(1, -(-found.total // settings.page_size))
        if page > pages:
            return missing(request, "Такой страницы нет")
        rows = view.table(store.by_ids(found.ids), store.norms("all"), place="search")
        return render(request, "search.html", nav="search", text=text, asked_text=text, trouble=None, total=found.total, rows=rows,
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
        slug = request.query_params.get("cat")
        return catalog(request, platform=platform, base=f"/{platform}",
                       stats=summary("topic", slug, platform) if slug else None)

    @front.get("/{platform}/{username}", response_class=HTMLResponse)
    def channel_page(request: Request, platform: str, username: str):
        if platform not in PLATFORMS:
            return missing(request)
        if username != username.lower() or request.query_params:
            return moved(f"/{platform}/{quote(username.lower(), safe='')}")
        own = store.by_address(platform, username)
        full = db.channel(platform, username, feed_first=1)
        if not own or not full:
            alias = db.alias_target(platform, username)
            if alias and alias != username:
                return moved(f"/{platform}/{quote(alias, safe='')}")
            return missing(request, "Такого канала в базе нет")
        same = known(request)
        if same:
            return same
        return render(request, "channel.html", nav="catalog", **channel_context(own, full))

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
        place = next((p for p in full["places"] or [] if theme and p["category_slug"] == theme["slug"]), None)
        near = db.near(cid)
        elsewhere = store.by_ids(near["links"])
        similar = [r for r in store.by_ids(near["alike"]) if not r["adult"]][:6]
        if not similar:         # ещё без эмбеддинга: соседи по теме и размеру
            similar = [r for r in store.by_ids([r["id"] for r in db.similar(full, limit=7)]) if not r["adult"]][:6]
        text = passport.get("about") or clip(strip_ad_contacts(full["description"] or ""), 220)
        return dict(
            c=c, full=full, theme=theme, usual=whole, name=c["name"], initials=view.initials(c["name"]),
            order=view.order_url(c, "card") if c["slug"] else None, text=text, passport=passport,
            rank=dict(n=num(place["rank"]), total=num(place["total"]), url=view.topic_url(theme["slug"], platform))
            if place else None,
            headline=view.headline(c, whole.get("rate")), scale=view.scale(c, whole.get("rate")),
            market=view.market(c, theme, in_topic, whole), spark=spark, advertisers=advertisers,
            placements=sum(a["placements_count"] for a in full["advertisers"]), last_ad=view.day(last_ad),
            facts=[f for f in card.conclusion(dict(full, facts=[
                x for x in full["facts"] or [] if x["kind"] == "views"]))],
            returns=card.returns_line(full, False), ads=ads, plain=samples["plain"],
            similar=similar, elsewhere=elsewhere, last_post=view.day(full["last_post_at"]),
            platform_name=PLATFORM_NAMES[platform], in_platform=view.IN_PLATFORM[platform], clip=clip)

    return front
