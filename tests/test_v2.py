"""Новый фронт: переключатель, кэш, приватность, условия, страницы.

Слой синтетический. Файл `front.sqlite` собирает настоящий `deploy/front_build.py`:
страницы проверяются вместе со сборщиком, а не по выдуманному файлу.
"""
import html
import importlib.util
import re
import sqlite3
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote

import psycopg2
import pytest

from app.format import channel_name, channel_title
from app.v2 import view
from app.v2.query import parse
from conftest import NOW

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("front_build", ROOT / "deploy" / "front_build.py")
builder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(builder)

NEW = {"X-Fomobase-UI": "2"}
NEWS = "новости-и-сми"
FIRM, SECOND, SOLE = "7700000001", "7700000002", "501234567890"
SOLE_NAME = "Выдуманный Пётр Петрович"


def seed(layer):
    layer.city("kazan", "Казань", "Казани")
    layer.city_section("", "kazan", channels=30)
    layer.section("", NEWS, name="Новости и СМИ", channels=30)
    layer.section("tg", NEWS, name="Новости и СМИ", channels=20)
    layer.section("vk", NEWS, name="Новости и СМИ", channels=10)
    layer.section("tg", "", channels=20)
    layer.section("vk", "", channels=10)
    layer.city_section("tg", "kazan", channels=20)
    layer.city_section("vk", "kazan", channels=10)
    for i in range(1, 31):
        layer.channel(i, "tg" if i <= 20 else "vk", f"chan_{i}", display_name=f"Канал номер {i}",
                      subscribers=1000 * i, views_organic=100 * i, coverage_ratio=10.0, city="Казань", city_slug="kazan", is_local=True,
                      wowblogger_slug=f"slug-{i}" if i % 2 else None, blogger_id=i,
                      adv_total=0, adv_returning=0, growth_28d=float(i))
        layer.category(i, "Новости и СМИ", NEWS)
    layer.advertiser(5, "ООО «ПРИМЕР»", inn=FIRM, ogrn="1127700000001", visits=3)
    layer.advertiser(7, "ООО «ПРИМЕР»", inn=FIRM, ogrn="1127700000001")
    layer.advertiser(5, "АО «ДРУГОЕ»", rank=2, inn=SECOND, ogrn="1127700000002")
    layer.advertiser(5, SOLE_NAME, rank=3, inn=SOLE, ogrn="312770000000012", entity_type="fl")
    layer.history(5, [((NOW - timedelta(days=90 - 10 * n)).date(), 5000 + 10 * n) for n in range(10)])
    layer.post(5, "ad1", 2, is_ad=True, text="Рекламный <b>текст</b>")
    layer.post(5, "plain1", 3)
    with layer.conn.cursor() as cur:
        cur.execute(f'UPDATE "{layer.schema}".channel SET adv_total = 3, adv_returning = 1 WHERE id = 5')
        cur.execute(f'UPDATE "{layer.schema}".channel SET adv_total = 1 WHERE id = 7')
        cur.execute("INSERT INTO public.channel_passport VALUES (5, 'Новости города', 'Горожане', NULL, "
                    "'2026-12-05', 'Корм для собак, мебель', 'Политика')")
        cur.execute("INSERT INTO public.company_kind (inn, kind) VALUES (%s, 'Образование')", (FIRM,))
    layer.go_live()


@pytest.fixture
def path(tmp_path):
    return tmp_path / "front.sqlite"


@pytest.fixture
def web(dsn, layer, make_client, path):
    seed(layer)
    assert builder.run(dsn, path, alert=pytest.fail)
    return make_client(front_file=str(path))


def get(web, url, **headers):
    return web.get(url, headers={**NEW, **headers}, follow_redirects=False)


PAGES = ["/", "/tg", "/?sort=rate", "/category/" + quote(NEWS), "/category/" + quote(NEWS) + "/vk", "/city/kazan",
         "/tg/chan_5", "/vk/chan_21", "/compare", "/compare?ids=1,5", "/list", "/list?ids=5,7", "/rankings", "/topics",
         "/cities", "/advertisers", f"/advertisers/{FIRM}", "/podborki", "/about", "/menu", "/privacy", "/report"]


# ── переключатель ────────────────────────────────────────────────────────────

def test_new_ui_sets_cookie_and_keeps_the_address(web):
    r = web.get("/tg?ui=new&sort=subs_desc", follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (302, "/tg?sort=subs_desc")
    cookie = r.headers["set-cookie"]
    assert "fb_ui=2" in cookie and "Max-Age=31536000" in cookie and "Secure" in cookie and "HttpOnly" in cookie
    assert r.headers["cache-control"] == "no-store" and r.headers["x-accel-expires"] == "0"


def test_old_ui_drops_the_cookie(web):
    r = get(web, "/?ui=old")
    assert r.status_code == 302 and r.headers["location"] == "/"
    assert 'fb_ui=""' in r.headers["set-cookie"] and "Max-Age=0" in r.headers["set-cookie"]


@pytest.mark.parametrize("path_", ["//evil.tld", "/\\evil.tld", "///evil.tld/x", "/%5Cevil.tld", "/%2Fevil.tld"])
def test_switch_never_leads_outside(web, path_):
    r = web.get("http://testserver" + path_ + "?ui=new", follow_redirects=False)
    assert re.match(r"/(?![/\\])", r.headers["location"]), r.headers["location"]


def test_cookie_alone_changes_nothing(web):
    """Вид задаёт только заголовок nginx: по нему же разделён кэш."""
    plain = web.get("/").text
    assert web.get("/", headers={"Cookie": "fb_ui=2"}).text == plain
    assert "/assets/v2/" not in plain
    for url in ("/compare", "/list", "/rankings", "/topics", "/cities", "/advertisers", "/about", "/menu", "/api/count"):
        assert web.get(url).status_code == 404, url


def test_every_new_page_opens_and_stays_out_of_index(web):
    for url in PAGES:
        r = get(web, url)
        assert r.status_code == 200, url
        assert r.headers["x-robots-tag"] == "noindex, nofollow", url
        assert "/assets/v2/v2.css?v=" in r.text and 'name="robots" content="noindex' in r.text, url
        assert r.text.count("<h1") == 1, url
    assert get(web, "/tg/nobody").status_code == get(web, "/nope").status_code == 404
    assert "/compare" not in web.get("/sitemap.xml").text


# ── 304 ──────────────────────────────────────────────────────────────────────

def test_304_survives_only_the_same_view(web):
    new, old = get(web, "/tg/chan_5"), web.get("/tg/chan_5")
    assert get(web, "/tg/chan_5", **{"If-None-Match": new.headers["etag"]}).status_code == 304
    assert "last-modified" not in new.headers
    # После возврата к прежнему виду браузер пришлёт чужую метку: 304 показал бы новый вид.
    headers = {"If-None-Match": new.headers["etag"], "If-Modified-Since": old.headers["last-modified"]}
    assert web.get("/tg/chan_5", headers=headers).status_code == 200
    assert get(web, "/tg/chan_5", **{"If-None-Match": old.headers["etag"],
                                     "If-Modified-Since": old.headers["last-modified"]}).status_code == 200
    assert web.get("/tg/chan_5", headers={"If-Modified-Since": old.headers["last-modified"]}).status_code == 304


def test_filtered_pages_live_shorter_in_cache(web):
    assert get(web, "/tg").headers["x-accel-expires"] == "3600"
    assert get(web, "/tg?sort=rate").headers["x-accel-expires"] == "600"


# ── приватность ──────────────────────────────────────────────────────────────

def test_sole_traders_never_leak(web, path):
    raw = path.read_bytes()
    assert SOLE.encode() not in raw and SOLE_NAME.encode() not in raw
    for url in PAGES + ["/advertisers?q=" + quote("Выдуманный")]:
        text = get(web, url).text
        assert SOLE not in text and "Выдуманный Пётр" not in text, url
    card = get(web, "/tg/chan_5").text
    assert "ОГРНИП 312770000000012" in card and "ООО «ПРИМЕР»" in card
    assert get(web, f"/advertisers/{SOLE}").status_code == 404


def test_post_text_is_escaped(web):
    assert "Рекламный &lt;b&gt;текст&lt;/b&gt;" in get(web, "/tg/chan_5").text


def test_only_known_scripts(web):
    for url in PAGES:
        for attrs, body in re.findall(r"<script\b([^>]*)>(.*?)</script>", get(web, url).text, re.S):
            assert ('data-script="v2-boot"' in attrs or "application/ld+json" in attrs or "/assets/v2/" in attrs or "googletagmanager.com" in attrs
                    or "mc.yandex.ru/metrika" in body or "gtag('config'" in body), (url, attrs)


# ── подбор ───────────────────────────────────────────────────────────────────

def ids(text):
    return [int(x) for x in re.findall(r'<tr class="row" data-id="(\d+)"', text)]


def test_default_order_puts_orderable_with_ads_first(web):
    text = get(web, "/").text
    found = ids(text)
    assert found[:2] == [7, 5] and all(i % 2 for i in found[:15]) and not any(i % 2 for i in found[15:])
    assert text.count("Дальше каналы, которые через Fomobase заказать нельзя") == 1
    text = get(web, "/?sort=subs").text
    assert ids(text) == list(range(30, 0, -1)) and "Вернуть порядок по умолчанию" in text


@pytest.mark.parametrize("query,count", [
    ("subs_min=29000", 2), ("subs_max=3000", 3), ("order=1", 15), ("adv_min=1", 2), ("ret=1", 1), ("product=" + quote("собаки, шины"), 1), ("product=" + quote("шины"), 0),
    ("city=kazan&cat=" + quote(NEWS), 30), ("subs_min=5000&subs_max=7000&order=1", 2)])
def test_conditions(web, query, count):
    assert len(ids(get(web, "/?" + query).text)) == count
    assert get(web, "/api/count?" + query).json() == {"n": count}


def test_address_has_one_form(web):
    assert get(web, "/?platform=vk&subs_min=&city=").headers["location"] == "/vk"
    r = get(web, "/?junk=x&sort=rate")
    assert (r.status_code, r.headers["location"]) == (302, "/?sort=rate")
    assert get(web, "/?page=2").status_code == get(web, "/?page=0").status_code == 404
    assert get(web, "/TG/x").status_code == 404
    assert get(web, "/tg/CHAN_5").headers["location"] == "/tg/chan_5"


def test_empty_result_offers_ways_out(web):
    text = get(web, "/?subs_min=25000&adv_min=1").text
    assert "По этим условиям каналов нет" in text and 'data-empty="adv,subs"' in text
    assert 'href="/?adv_min=1"' in text and 'href="/?subs_min=25000"' in text


# ── сравнение, список, рекламодатели ─────────────────────────────────────────

def test_compare_and_list(web):
    text = get(web, "/compare?ids=5,7,5,x,999999").text
    assert text.count("data-remove=") == 2 and "1 из 3" in text
    assert get(web, "/compare?ids=1,2,3,4,5,6").text.count("data-remove=") == 5
    part = get(web, "/api/list?ids=7,5").text
    assert ids(part) == [7, 5] and part.count("data-comment=") == 2 and "<html" not in part
    assert "data-comment=" not in get(web, "/list?ids=7,5").text
    rows = get(web, "/api/channels?ids=5").json()["rows"]
    assert rows[0]["url"].endswith("/tg/chan_5") and rows[0]["adv"] == 3


def test_passport_and_company_kind(web):
    text = get(web, "/tg/chan_5").text
    assert "Что уже рекламировали" in text and "Корм для собак, мебель" in text and "Что не подойдёт" in text
    assert "Образование, определила нейросеть" in get(web, f"/advertisers/{FIRM}").text
    assert "ООО «ПРИМЕР»" in get(web, "/advertisers?kind=" + quote("Образование")).text


def test_advertisers(web):
    assert get(web, "/advertisers?q=" + FIRM).headers["location"] == f"/advertisers/{FIRM}"
    assert "ООО «ПРИМЕР»" in get(web, "/advertisers?q=" + quote("пример")).text
    page = get(web, f"/advertisers/{FIRM}").text
    assert "/tg/chan_5" in page and "/tg/chan_7" in page


def test_card_names_the_market(web):
    text = get(web, "/tg/chan_5").text
    assert "Сравнение с рынком" in text and "utm_term=v2_card" in text and "Динамика подписчиков" in text
    assert "Рекламных постов с маркировкой за полгода не нашли" in get(web, "/tg/chan_9").text


# ── сбои ─────────────────────────────────────────────────────────────────────

def test_without_the_file_new_front_is_503_and_old_works(layer, make_client, tmp_path):
    seed(layer)
    web = make_client(front_file=str(tmp_path / "nothing.sqlite"))
    r = get(web, "/")
    assert r.status_code == 503 and r.headers["x-accel-expires"] == "0"
    assert web.get("/").status_code == 200


def test_builder_keeps_the_file_when_channels_are_lost(dsn, layer, path):
    seed(layer)
    assert builder.run(dsn, path, alert=pytest.fail)
    before = path.read_bytes()
    with layer.conn.cursor() as cur:
        cur.execute('UPDATE build_meta SET channels_total = 1000')
    alerts = []
    assert not builder.run(dsn, path, force=True, alert=alerts.append)
    assert alerts and path.read_bytes() == before and not list(path.parent.glob("*.tmp"))


def test_builder_skips_the_same_schema(dsn, layer, path):
    seed(layer)
    assert builder.run(dsn, path, alert=pytest.fail)
    mark = path.stat().st_ino
    assert builder.run(dsn, path, alert=pytest.fail) and path.stat().st_ino == mark
    assert sqlite3.connect(path).execute("SELECT count(*) FROM ch").fetchone() == (30,)


# ── события ──────────────────────────────────────────────────────────────────

def test_every_event_has_a_goal_and_back():
    spec = importlib.util.spec_from_file_location("metrika_goals", ROOT / "deploy" / "metrika_goals.py")
    goals = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(goals)
    sent = set()
    for name in ("v2.js", "analytics.js"):
        sent |= set(re.findall(r"goal\('([a-z_]+)'", (ROOT / "design-system" / "v2" / name).read_text("utf-8")))
        sent |= set(re.findall(r"'data-goal', '([a-z_]+)'", (ROOT / "design-system" / "v2" / name).read_text("utf-8")))
    for page in (ROOT / "app" / "templates" / "v2").glob("*.html"):
        sent |= set(re.findall(r'data-goal(?:-open)?="([a-z_]+)"', page.read_text("utf-8")))
    assert sent == set(goals.GOALS)
    assert goals.missing([]) == goals.wanted() and len(goals.wanted()) == 23
    assert goals.missing(goals.wanted()) == []


def test_stamped_assets_are_cached_forever(web):
    page = get(web, "/").text
    css = re.search(r'href="(/assets/v2/v2\.css\?v=\w+)"', page)[1]
    assert "immutable" in get(web, css).headers["cache-control"]
    assert web.get("/assets/index.css?v=1").headers["cache-control"] == "no-cache"
    assert web.get("/assets/v2/../../.env").status_code == 404


# ── находки ревью ────────────────────────────────────────────────────────────

def test_channel_page_survives_odd_data(layer, make_client, tmp_path, dsn):
    assert view.headline(dict(platform="tg", views=0, views_ad=50, rate=0, subs=1000), 10)["mark"] is None
    c = dict(platform="tg", views=0, views_ad=50, rate=0, g28=None, adv=0)
    assert view.market(c, None, {}, {})["lines"][1]["verdict"] == ""


@pytest.mark.parametrize("raw, value", [("7,5", 7.5), ("7.50", 7.5), ("7,0", 7), ("7", 7), ("7,", None), ("a,5", None)])
def test_percent_bound_accepts_tenths(raw, value):
    assert parse({"rate_min": raw}).ranges.get("rate_min") == value
    assert parse({"grow_max": "-2,5"}).ranges == {"grow_max": -2.5}
    assert "subs_min" not in parse({"subs_min": "7,5"}).ranges


def test_old_view_link_never_leaves_the_site(web):
    page = get(web, "http://testserver//evil.example/x").text
    assert 'href="//evil' not in page and 'href="/evil.example/x?ui=old"' in page


def test_report_link_keeps_the_channel(web):
    page = get(web, "/tg/chan_5").text
    links = [html.unescape(u) for u in re.findall(r'href="(/report[^"]*)"', page)]
    # Под кнопкой заказа и в подвале, обе с каналом.
    assert len(links) == 2 and len(set(links)) == 1
    assert page.index("Нашли неточность?") < page.index('class="links"')
    assert "chan_5" in get(web, links[0]).text


def test_empty_page_names_fields_like_the_filter_event(web):
    text = web.get("/tg?subs_min=900000000&rate_min=7,5&sort=subs", headers=NEW, follow_redirects=True).text
    assert 'data-empty="rate,subs"' in text and 'value="7,5"' in text


def test_unknown_company_kind_is_silent(web):
    text = get(web, f"/advertisers/{SECOND}").text
    assert "ИНН " + SECOND in text and "Род занятий" not in text


def test_new_view_has_its_own_icon(web):
    icons = re.findall(r'<link rel="[^"]*icon" href="([^"]+)"', get(web, "/").text)
    assert len(icons) == 3 and all(u.startswith("/assets/v2/") for u in icons)
    assert all(get(web, u).status_code == 200 for u in icons)
    assert "/assets/favicon.svg" in web.get("/").text


def test_profile_link_is_not_published_in_either_view(layer, make_client, tmp_path, dsn):
    """Два канала одного профиля WOWBLOGGER друг на друга не указывают нигде."""
    for i, pf, name in ((1, "tg", "first_one"), (2, "vk", "second_one")):
        layer.channel(i, pf, name, blogger_id=7, blogger_has_siblings=True, wowblogger_slug="one-profile",
                      family_subscribers=90_000, subscribers=45_000)
    layer.sibling(1, 2)
    layer.sibling(2, 1)
    layer.go_live()
    path = tmp_path / "f.sqlite"
    assert builder.run(dsn, path, alert=pytest.fail)
    web = make_client(front_file=str(path), author_links=False)
    for headers in ({}, NEW):
        card = web.get("/tg/first_one", headers=headers)
        assert card.status_code == 200 and "second_one" not in card.text
        for page in ("/tg", "/", "/search?q=first_one"):
            text = web.get(page, headers=headers).text
            assert "+ ещё" not in text and "у автора" not in text and "несколько площадок" not in text
    from app.settings import Settings
    assert Settings(dsn="x").author_links is False


def test_own_links_and_similar_by_meaning_in_both_views(layer, make_client, tmp_path, dsn):
    """Порядок похожих присылает расчёт; канала, которого в дампе уже нет, на странице нет."""
    for i, pf, name in ((1, "tg", "main_one"), (2, "vk", "same_in_vk"), (3, "tg", "close_a"), (4, "tg", "close_b"),
                        (5, "tg", "by_size")):
        layer.channel(i, pf, name, subscribers=45_000 + i)
    layer.go_live()
    path = tmp_path / "n.sqlite"
    assert builder.run(dsn, path, alert=pytest.fail)
    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO public.channel_near VALUES (1, '{2,99}', '{4,99,3}')")
    conn.close()
    web = make_client(front_file=str(path), author_links=False)
    for headers in ({}, NEW):
        text = web.get("/tg/main_one", headers=headers).text
        head, tail = text.split("Похожие каналы", 1)
        assert "Тот же автор в других соцсетях" in head and "/vk/same_in_vk" in head
        assert tail.index("/tg/close_b") < tail.index("/tg/close_a") and "/tg/by_size" not in tail
        other = web.get("/tg/close_a", headers=headers).text      # расчёта нет: соседи по размеру
        assert "Тот же автор в других" not in other and "Похожие каналы" in other


# ── итоговый дизайн, 26.12.2026 ──────────────────────────────────────────────

def tag(text, pattern):
    return html.unescape(re.search(pattern, text, re.S)[1])


def title(text):
    return tag(text, r"<title>(.*?)</title>")


def canonical(text):
    return tag(text, r'<link rel="canonical" href="https?://[^/"]+([^"]*)"')


@pytest.fixture
def opened(web, make_client, path):
    """Новый вид основной: поисковик видит его, прежний закрыт."""
    return make_client(front_file=str(path), noindex=False, front_open=True)


def test_ad_marks_do_not_break_the_page(web):
    """Рекламная ссылка открывает страницу сразу, а поисковику называет чистый адрес."""
    for url, clean in (("/?utm_source=x&yclid=1", "/"), ("/tg?utm_campaign=y", "/tg"), ("/tg/chan_5?ysclid=q", "/tg/chan_5")):
        r = get(web, url)
        assert r.status_code == 200 and canonical(r.text) == clean, url


def test_canonical_drops_conditions_and_keeps_pages(dsn, layer, make_client, path):
    seed(layer)
    assert builder.run(dsn, path, alert=pytest.fail)
    web = make_client(front_file=str(path), page_size=10)
    news = "/category/" + quote(NEWS)
    assert canonical(get(web, "/?sort=rate").text) == "/"
    assert canonical(get(web, news + "/tg?order=1").text) == news + "/tg"
    assert canonical(get(web, "/tg?cat=" + quote(NEWS)).text) == news + "/tg"
    second = get(web, news + "?page=2").text
    assert canonical(second) == news + "?page=2"
    assert "страница 2" in title(second) and "страница 2" in tag(second, r"<h1>(.*?)</h1>")
    # Лидеры и текст только на первой странице.
    assert "Быстрее всех растут" in get(web, news).text and "Реклама в каналах про новости и СМИ" in get(web, news).text
    assert "Быстрее всех растут" not in second and "Реклама в каналах" not in second


def test_collections_keep_title_and_h1_of_the_old_view(web):
    for url in ("/tg", "/category/" + quote(NEWS), "/category/" + quote(NEWS) + "/vk", "/city/kazan", "/city/kazan/tg"):
        old, new = web.get(url).text, get(web, url).text
        clean = lambda t: " ".join(re.sub(r"<[^>]+>", "", t).split())
        assert title(old) == title(new), url
        assert clean(tag(old, r"<h1[^>]*>(.*?)</h1>")) == clean(tag(new, r"<h1[^>]*>(.*?)</h1>")), url


def test_empty_result_is_404(web):
    r = get(web, "/?subs_min=999999999")
    assert r.status_code == 404 and "По этим условиям каналов нет" in r.text and "Знаете подходящий канал?" in r.text


def test_index_is_closed_until_the_switch_and_then_flips(web, opened):
    assert get(web, "/tg/chan_5").headers["x-robots-tag"] == "noindex, nofollow"
    assert web.get("/sitemap-pages.xml").status_code == 404
    news = "/category/" + quote(NEWS)
    for url in ("/", "/tg", news, "/city/kazan", "/topics", "/rankings", "/podborki"):
        r = get(opened, url)
        assert "x-robots-tag" not in r.headers and 'name="robots"' not in r.text, url
        assert opened.get(url).headers.get("x-robots-tag") == "noindex, nofollow", url
    for url in ("/search?q=chan_5", "/compare", "/menu", "/nope"):
        assert get(opened, url).headers["x-robots-tag"] == "noindex, follow", url
    assert get(opened, "/list").headers["x-robots-tag"] == "noindex, nofollow"
    # Реклама в двух каналах: странице компании рано в индекс.
    assert get(opened, f"/advertisers/{FIRM}").headers["x-robots-tag"] == "noindex, follow"
    assert "/topics</loc>" in opened.get("/sitemap-pages.xml").text
    assert "/sitemap-pages.xml" in opened.get("/sitemap.xml").text
    assert "/sitemap-pages.xml" not in web.get("/sitemap.xml").text
    assert "fb_ui=1" in opened.get("/?ui=old", follow_redirects=False).headers["set-cookie"]


def test_markup_for_robots(web):
    import json
    for url, kinds in (("/", {"CollectionPage", "Organization", "WebSite"}), ("/tg", {"CollectionPage", "BreadcrumbList"}),
                       ("/tg/chan_5", {"BreadcrumbList", "ProfilePage"}), (f"/advertisers/{FIRM}", {"BreadcrumbList"})):
        found = re.findall(r'<script type="application/ld\+json">(.*?)</script>', get(web, url).text, re.S)
        assert {json.loads(x)["@type"] for x in found} == kinds, url


@pytest.mark.parametrize("name, uname, pf, expected", [
    ("Durov", "durov", "tg", "Durov: статистика Telegram-канала · Fomobase"),
    ("Новости", "city_news", "tg", "Новости (@city_news): статистика Telegram-канала · Fomobase"),
    ("🔥Собаки🔥", "club123", "vk", "Собаки: статистика группы ВКонтакте · Fomobase"),
    ("MAX — быстрое и легкое приложение для общения и решения пов…", "west", "max", "@west: статистика канала в MAX · Fomobase"),
    (None, "abc", "yt", "@abc: статистика YouTube-канала · Fomobase"),
    ("Очень длинное имя канала, которое всё равно нужно показать целиком", "long", "tg",
     "Очень длинное имя канала, которое всё равно нужно показать целиком: статистика Telegram-канала")])
def test_channel_title(name, uname, pf, expected):
    from app.format import channel_title
    assert channel_title(name, uname, pf) == expected


def test_both_views_share_the_channel_title(web):
    assert title(web.get("/tg/chan_5").text) == title(get(web, "/tg/chan_5").text)


def test_hints_stand_once_and_every_link_resolves(web):
    for url in PAGES:
        text = get(web, url).text
        have = re.findall(r'id="t-([a-z0-9_]+)"', text)
        used = set(re.findall(r'aria-describedby="t-([a-z0-9_]+)"', text))
        assert len(have) == len(set(have)) and used <= set(have), (url, used - set(have))
    assert "в среднем" not in "".join(view.TIPS.values())


def test_peek(web):
    r = get(web, "/api/peek/5")
    assert "Новости города" in r.text and "Горожане" in r.text and "<html" not in r.text
    assert r.headers["x-robots-tag"] == "noindex, nofollow"
    assert get(web, "/api/peek/99999").status_code == 404


def test_orderable_channels_link_as_sponsored(web):
    rels = re.findall(r'<a class="(?:ord|cta)"[^>]*rel="([^"]+)"', get(web, "/").text + get(web, "/tg/chan_5").text)
    assert rels and set(rels) == {"sponsored nofollow noopener"}


# ── отзывы ───────────────────────────────────────────────────────────────────

def saved(layer):
    with layer.conn.cursor() as cur:
        cur.execute("SELECT kind, platform, username_lower, page, fields, vote, details, contact, own, shown->>'subs', "
                    "passport_on::text FROM public.feedback ORDER BY id")
        return cur.fetchall()


def post(web, quick=True, **data):
    return web.post("/feedback", data=data, headers={**NEW, **({"Accept": "application/json"} if quick else {})},
                    follow_redirects=False)


def test_wrong_data_form_keeps_what_the_site_showed(web, layer):
    r = post(web, kind="wrong", platform="tg", channel="chan_5", page="/tg/chan_5", field=["subs", "bogus"],
             details="Подписчиков 6000", contact="a@example.org", own="1")
    assert r.json() == {"ok": True}
    assert saved(layer) == [("wrong", "tg", "chan_5", "/tg/chan_5", ["subs"], None, "Подписчиков 6000",
                             "a@example.org", True, "5000", "2026-12-05")]


def test_forms_work_without_scripts(web, layer):
    r = post(web, quick=False, kind="add", details="t.me/example", page="/search?q=x")
    assert r.status_code == 303 and r.headers["location"].startswith("/feedback/thanks?")
    page = get(web, r.headers["location"]).text
    assert "Спасибо" in page and 'href="/search?q=x"' in page
    assert 'href="/"' in get(web, "/feedback/thanks?back=//evil.example").text
    assert "evil.example" not in get(web, "/feedback/thanks?back=//evil.example").text


def test_feedback_rejects_noise(web, layer):
    assert post(web, kind="wrong", platform="tg", channel="chan_5").status_code == 422
    assert post(web, kind="passport").status_code == 422
    assert post(web, kind="other", details="x").status_code == 404
    # Приманка: ответ как человеку, а записи нет.
    assert post(web, kind="service", details="spam", hp_topic="x").json() == {"ok": True}
    assert saved(layer) == []
    post(web, kind="found", vote="no", field=["few", "subs"], page="//evil.example")
    post(web, kind="service", details="я" * 5000, contact="x" * 900)
    first, second = saved(layer)
    assert first[3] is None and first[4] == ["few"] and first[5] is False
    assert len(second[6]) == 3000 and len(second[7]) == 200


def test_feedback_is_new_view_only(web):
    assert web.post("/feedback", data={"kind": "service", "details": "x"}).status_code in (404, 405)


def test_notice_has_no_contact(dsn, layer, web, monkeypatch):
    post(web, kind="wrong", platform="tg", channel="chan_5", details="<b>не то</b>", contact="secret@example.org")
    post(web, kind="passport", platform="tg", channel="chan_5", vote="yes")
    spec = importlib.util.spec_from_file_location("report_sender", ROOT / "deploy" / "report_sender.py")
    sender = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sender)
    sent = []
    monkeypatch.setattr(sender.subprocess, "run", lambda args, **_: sent.append(args[-1]) or type("R", (), {"returncode": 0}))
    monkeypatch.setenv("SHOWCASE_DSN", dsn)
    assert sender.main() == 0 and sender.main() == 0
    assert len(sent) == 1 and "secret@example.org" not in sent[0]
    assert "&lt;b&gt;не то" in sent[0] and "/tg/chan_5" in sent[0] and "Контакт для ответа указан" in sent[0]


def test_near_topics_and_sizes(dsn, layer, make_client, path):
    seed(layer)
    for i in range(1, 26):
        layer.category(i, "Бизнес", "бизнес")
    layer.section("", "бизнес", name="Бизнес", channels=25)
    layer.go_live()
    assert builder.run(dsn, path, alert=pytest.fail)
    text = get(make_client(front_file=str(path)), "/category/" + quote(NEWS)).text
    assert "Близкие темы" in text and view.topic_url("бизнес") in text
    assert "По размеру" in text and "subs_min=10000&amp;subs_max=99999" in text


# ── ИИ-поисковики и заказ с первого экрана ───────────────────────────────────

def ld(text, kind):
    import json
    found = [json.loads(x) for x in re.findall(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)]
    return next(x for x in found if x["@type"] == kind)


def visible(text):
    """Текст исходного HTML без скриптов: то, что прочитает робот."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<script\b.*?</script>", "", text, flags=re.S))).split())


def test_llms_txt_is_plain_text_in_both_views(web):
    for headers in ({}, NEW):
        r = web.get("/llms.txt", headers=headers)
        assert r.status_code == 200 and r.headers["content-type"] == "text/plain; charset=utf-8"
        assert r.text.startswith("# Fomobase\n\n> ") and "Telegram, ВКонтакте, YouTube и MAX" in r.text
        for part in ("/tg)", "/vk)", "/podborki)", "/category/" + quote(NEWS), "/city/kazan", "/tg/<slug>", "/vk/<slug>",
                     "/yt/<slug>", "/max/<slug>", "/category/<slug>", "/city/<slug>", "/sitemap.xml)"):
            assert part in r.text, part


def test_llms_txt_has_no_dead_links(web, opened):
    """До включения нового вида его разделов в файле нет: прежний отвечает на них 404."""
    for client, headers in ((web, {}), (opened, NEW)):
        text = client.get("/llms.txt", headers=headers).text
        paths = [re.sub(r"^https?://[^/]+", "", u) for u in re.findall(r"\]\(([^)]+)\)", text)]
        assert len(paths) == len(set(paths)) > 6
        for path_ in paths:
            assert client.get(path_, headers=headers).status_code == 200, path_
    assert "/rankings" not in web.get("/llms.txt").text and "/rankings" in opened.get("/llms.txt").text


def test_channel_has_profile_markup(web):
    page = ld(get(web, "/tg/chan_5").text, "ProfilePage")
    who = page["mainEntity"]
    assert page["dateModified"] == (NOW - timedelta(hours=6)).date().isoformat()
    assert who["name"] == "Канал номер 5" and who["url"].endswith("/tg/chan_5") and page["url"] == who["url"]
    assert who["description"] == "Новости города"
    assert len(who["sameAs"]) == 1 and who["sameAs"][0].startswith("https://t.me/")
    counter = who["interactionStatistic"]
    assert counter["interactionType"].endswith("/FollowAction") and counter["userInteractionCount"] == 5000


def test_profile_markup_survives_hostile_and_long_names(layer, make_client, path, dsn):
    long = "Очень длинное название канала про всё на свете " * 4 + "конец"
    layer.channel(1, "tg", "evil", display_name='Кавычка " </script><script>alert(1)</script>', subscribers=None)
    layer.channel(2, "vk", "long", display_name=long, subscribers=0)
    layer.go_live()
    assert builder.run(dsn, path, alert=pytest.fail)
    web = make_client(front_file=str(path))
    text = get(web, "/tg/evil").text
    assert "<script>alert(1)" not in text
    who = ld(text, "ProfilePage")["mainEntity"]
    assert "alert(1)" in who["name"] and "interactionStatistic" not in who
    who = ld(get(web, "/vk/long").text, "ProfilePage")["mainEntity"]
    assert who["name"] == long and "…" not in who["name"]
    assert "interactionStatistic" not in who       # ноль: площадка скрыла число


def test_channel_facts_are_in_the_html(web):
    text = visible(get(web, "/tg/chan_5").text)
    facts = text[text.index("Канал в цифрах"):text.index("Реклама в канале")].replace("\u00a0", " ")
    for line in ("Площадка Telegram", "Тема Новости и СМИ", "Город Казань", "Подписчики 5 000", "Обычный охват поста 500",
                 "ERR, охват к подписчикам 10,0%", "Размещений с маркировкой за полгода", "Рекламодателей за полгода 3",
                 f"Данные обновлены {view.full_day(NOW)}"):
        assert line in facts, line
    assert str(NOW.year) in facts
    # Чего не нашли, то не ноль.
    assert "Размещений с маркировкой за полгода не нашли" in visible(get(web, "/tg/chan_9").text)


def test_facts_skip_what_is_unknown(layer, make_client, path, dsn):
    layer.channel(1, "max", "quiet", views_organic=None, coverage_ratio=None, subscribers=700)
    layer.go_live()
    assert builder.run(dsn, path, alert=pytest.fail)
    text = visible(get(make_client(front_file=str(path)), "/max/quiet").text)
    facts = text[text.index("Канал в цифрах"):text.index("Реклама в канале")]
    assert "Подписчики 700" in facts and "None" not in text
    assert not any(w in facts for w in ("охват", "ERR", "Тема", "Город"))


@pytest.mark.parametrize("url, count, audience, leaders", [
    ("/category/" + quote(NEWS), "30 каналов про новости и СМИ", "465 тыс. подписчиков", ["/vk/chan_30", "/vk/chan_29", "/vk/chan_28"]),
    ("/category/" + quote(NEWS) + "/tg", "20 каналов про новости и СМИ в Telegram", "210 тыс. подписчиков", ["/tg/chan_20", "/tg/chan_19", "/tg/chan_18"]),
    ("/city/kazan", "30 каналов Казани", "465 тыс. подписчиков", ["/vk/chan_30", "/vk/chan_29", "/vk/chan_28"])])
def test_collection_summary(web, url, count, audience, leaders):
    page = get(web, url).text
    summary = next(p for p in re.findall(r"<p[^>]*>.*?</p>", page, re.S) if "Самые крупные" in p)
    said = visible(summary).replace("\u00a0", " ")
    assert f"В базе {count}" in said and audience in said and "Обычный пост набирает" in said
    assert f"Данные на {view.full_day(NOW)}" in said
    assert re.findall(r'href="(/(?:tg|vk|max|yt)/[^"]+)"', summary) == leaders
    # Абзац стоит до таблицы, а не под полусотней строк.
    assert page.index("Самые крупные") < page.index('<table class="t"')


def test_order_button_is_on_the_first_screen_and_counted(web):
    text = get(web, "/tg/chan_5").text
    button = re.search(r'<a class="cta"[^>]*>', text)
    assert "Заказать рекламу" in text and 'data-goal="order_click"' in button[0]
    assert text.index("<h1") < button.start() < text.index("Кто читает") < text.index("Канал в цифрах")
    assert "wowblogger.ru/bloggers/slug-5?" in button[0]
    # Канала нет в каталоге WOWBLOGGER: кнопки нет, есть подсказка (решение CEO 26.12.2026).
    text = get(web, "/tg/chan_6").text
    assert 'class="cta"' not in text and "consultationModal" not in text and "Договаривайтесь напрямую с владельцем" in text
    js = (ROOT / "design-system" / "v2" / "analytics.js").read_text("utf-8")
    assert "'reachGoal', name" in js and "gtag('event', name" in js


def test_similar_channels_and_ways_on(web):
    text = get(web, "/tg/chan_5").text
    block = text[text.index("Похожие каналы"):text.index("Рекламодатели и размещения")]
    links = re.findall(r'<h3 class="el"><a href="([^"]+)"', block)
    assert 3 <= len(links) <= 6 and "/tg/chan_5" not in links
    for url in links:
        assert get(web, url).status_code == 200, url
    assert view.topic_url(NEWS, "tg") in block and view.city_url("kazan", "tg") in block


# ── переезды, вкладки, выводы ────────────────────────────────────────────────

def test_redirects_keep_campaign_marks(web):
    """Без меток Метрика не увидит, что человек пришёл из ChatGPT."""
    for url, target in (("/tg/Chan_5?utm_source=chatgpt.com", "/tg/chan_5?utm_source=chatgpt.com"),
                        ("/?platform=tg&utm_source=x&yclid=1", "/tg?utm_source=x&yclid=1"),
                        ("/tg?subs_min=2000&junk=1&utm_source=x", "/tg?subs_min=2000&utm_source=x"),
                        ("/tg/Chan_5", "/tg/chan_5")):
        r = web.get(url, headers=NEW, follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == target, url
    # Чистый адрес с меткой никуда не переезжает, canonical у него без метки.
    r = web.get("/tg/chan_5?utm_source=chatgpt.com", headers=NEW, follow_redirects=False)
    assert r.status_code == 200 and re.search(r'rel="canonical" href="[^"?]+/tg/chan_5"', r.text)


def test_empty_platform_tab_is_not_a_link(web):
    text = get(web, "/city/kazan").text
    bar = text[text.index('<div class="tabs"'):text.index('<table class="t"')]
    assert "YouTube" in bar and 'href="/city/kazan/yt"' not in bar and 'href="/city/kazan/vk"' in bar


def test_adult_topic_as_condition_is_closed(opened):
    assert "noindex" in get(opened, "/tg?cat=" + quote("18")).text


def test_old_view_link_from_thanks_page_works(web):
    text = get(web, "/feedback/thanks").text
    assert 'href="/?ui=old"' in text and "/feedback/thanks?ui=old" not in text


def test_flat_growth_is_not_called_fast_or_slow():
    assert view._growth_verdict(0.0, 0.8) == view._growth_verdict(0.01, -0.8) == "почти не меняется"
    flat = dict(platform="max", views=None, rate=None, views_ad=None, subs=700, g90=2.0, subs_delta_90d=0)
    assert "на 0" not in str(view.headline(flat, None))
    seen = dict(platform="tg", views=1232, rate=None, views_ad=None, subs=None, g90=None, subs_delta_90d=None)
    assert "1 232 человека" in view.headline(seen, None)["text"].replace("\u00a0", " ")


def test_changed_mind_is_not_a_complaint():
    from starlette.datastructures import FormData

    from app.v2 import feedback as fbk
    reasons = list(fbk.FIELDS["found"])[:1]
    pairs = [("field", reasons[0])]
    assert fbk.parse(FormData(pairs + [("vote", "yes")]), "found").fields == []
    assert fbk.parse(FormData(pairs + [("vote", "no")]), "found").fields == reasons


def test_feedback_survives_missing_numbers(web, layer, monkeypatch):
    """Цифры канала не прочитались — отзыв всё равно записан."""
    from app.db import ShowcaseBusy

    def busy(*a, **k):
        raise ShowcaseBusy("занято")
    monkeypatch.setattr(type(web.app.state.db), "passports", busy)
    r = web.post("/feedback", headers=NEW, follow_redirects=False,
                 data=dict(kind="wrong", platform="tg", channel="chan_5", field=["subs"], details="Не те цифры", page="/tg/chan_5"))
    assert r.status_code == 303


def test_robots_and_cache_when_open(web, opened):
    text = opened.get("/robots.txt", headers=NEW).text
    for rule in ("/compare", "/list", "/api/", "/feedback", "/search", "/*?*city=", "/*?*order=", "/*?*sort="):
        assert f"Disallow: {rule}\n" in text, rule
    # Закрытое правилом не должно задеть страницы из карты сайта.
    rules = [re.compile("^" + re.escape(r).replace(r"\*", ".*")) for r in re.findall(r"Disallow: (\S+)", text.split("User-agent: *")[1])]
    urls = re.findall(r"<loc>https?://[^/]+([^<]*)</loc>",
                      opened.get("/sitemap-sections.xml", headers=NEW).text + opened.get("/sitemap-pages.xml", headers=NEW).text)
    assert len(urls) > 8 and not [u for u in urls if u != "/privacy" and any(r.match(u or "/") for r in rules)]
    assert "/compare" not in web.get("/robots.txt").text
    assert opened.get("/tg/chan_5", headers=NEW).headers["x-accel-expires"] == str(26 * 3600)
    assert opened.get("/tg?subs_min=5", headers=NEW).headers["x-accel-expires"] == "600"
    assert get(web, "/tg/chan_5").headers["x-accel-expires"] == "3600"


def test_every_sitemap_address_is_open_and_canonical(opened):
    """Карта сайта: страница отвечает 200, открыта поисковику и называет каноничным себя."""
    index = opened.get("/sitemap.xml", headers=NEW).text
    files = re.findall(r"<loc>https?://[^/]+([^<]*)</loc>", index)
    assert "/sitemap-pages.xml" in files and "/sitemap-sections.xml" in files
    seen = []
    for file in files:
        r = opened.get(file, headers=NEW)
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml"), file
        seen += re.findall(r"<loc>https?://[^/]+([^<]*)</loc>", r.text)
    assert len(seen) == len(set(seen)) > 10
    for url in seen:
        r = opened.get(url or "/", headers=NEW, follow_redirects=False)
        assert r.status_code == 200 and "noindex" not in r.headers.get("x-robots-tag", "") and "noindex" not in r.text, url
        assert canonical(r.text) == (url or "/"), url


# ── находки приёмки 26.12.2026 ───────────────────────────────────────────────

@pytest.fixture
def odd(layer, make_client, path, dsn):
    """Каналы со странностями живой базы."""
    day = NOW.date()
    layer.channel(1, "tg", "frozen", display_name="Застывший", subscribers=4437, views_organic=None, coverage_ratio=55.0,
                  stats_scraped_at=NOW - timedelta(days=65), url="https://telega.in/channels/frozen/card")
    layer.history(1, [(day - timedelta(days=14 * n), 4815 - 50 * n) for n in range(6)])
    layer.channel(2, "tg", "jump", display_name="Скачок", subscribers=289000, growth_90d=28899900.0, growth_28d=0.1)
    layer.channel(3, "tg", "tiny", display_name="Крошка", subscribers=2, views_organic=93000, coverage_ratio=4650000.0,
                  growth_90d=100.0)
    layer.channel(4, "yt", "hidden", display_name="Скрыл число", subscribers=0, growth_90d=-100.0)
    layer.channel(5, "max", "maxone", display_name="Макс", subscribers=5000, url="https://telega.in/channels/maxone/card_max")
    layer.channel(6, "tg", "viral", display_name="Вирусный", subscribers=1500, views_organic=60000, coverage_ratio=4000.0,
                  growth_90d=50.0, stats_scraped_at=NOW)
    layer.go_live()
    assert builder.run(dsn, path, alert=pytest.fail)
    return make_client(front_file=str(path))


def test_frozen_subscribers_come_from_history(odd):
    """Молчащий канал: сборщик перенёс старое число, а график свежий. Шапка не спорит с графиком."""
    text = get(odd, "/tg/frozen").text
    assert "4 815" in visible(text).replace("\xa0", " ") and "4 437" not in visible(text).replace("\xa0", " ")


def test_absurd_shares_and_growth_are_not_shown(odd):
    rows = {r["name"]: r for r in odd.get("/api/channels?ids=1,2,3,4,6", headers=NEW).json()["rows"]}
    assert rows["Застывший"]["rate"] is None            # просмотров нет — и доли нет
    assert rows["Скачок"]["grow"] is None and rows["Крошка"]["grow"] is None and rows["Крошка"]["rate"] is None
    assert rows["Скрыл число"]["subs"] is None and rows["Вирусный"]["grow"] == 50
    for url in ("/?sort=grow", "/?sort=rate"):
        assert ids(get(odd, url).text)[0] == 6, url
    assert "&gt;\xa01\xa0000%" in get(odd, "/tg").text


def test_channel_without_subscribers_has_no_empty_numbers(odd):
    text = visible(get(odd, "/yt/hidden").text)
    assert "Число подписчиков скрыто" in text and "-е место" not in text and "— подписчиков" not in text


def test_source_link_leads_to_the_platform(odd):
    assert 'href="https://t.me/frozen"' in get(odd, "/tg/frozen").text
    for url in ("/tg/frozen", "/max/maxone"):
        assert "telega.in" not in get(odd, url).text, url
    assert "Открыть в MAX" not in get(odd, "/max/maxone").text


def test_row_leads_to_the_channel_without_scripts(web):
    row_ = re.search(r'<tr class="row" data-id="5".*?</tr>', get(web, "/tg").text, re.S)[0]
    links = re.findall(r'<a class="(pic|el|plat)" href="([^"]+)"', row_)
    assert links == [("pic", "/tg/chan_5"), ("el", "/tg/chan_5"), ("plat", "/tg/chan_5")]


def test_swapped_range_is_fixed(web):
    r = get(web, "/?subs_min=5000&subs_max=1000")
    assert r.status_code == 302 and "subs_min=1000&subs_max=5000" in r.headers["location"]


def test_short_query_is_not_a_failed_search(web):
    text = get(web, "/search?q=" + quote("а")).text
    assert "Ничего не нашли" not in text and "Введите хотя бы два символа" in text


def test_small_group_has_no_median_and_leaders(layer, make_client, path, dsn):
    layer.city("zima", "Зима", "Зимы")
    layer.city_section("", "zima", channels=2)
    for i in (1, 2):
        layer.channel(i, "tg", f"zima_{i}", subscribers=2000, views_organic=74, coverage_ratio=3.7, city="Зима",
                      city_slug="zima", is_local=True)
    layer.go_live()
    assert builder.run(dsn, path, alert=pytest.fail)
    text = get(make_client(front_file=str(path)), "/city/zima").text
    assert "Больше всего просмотров" not in text and "просмотров обычно у поста" not in text


def test_times_stay_believable():
    from app.v2 import view
    assert view.times(358) == "больше чем в 100 раз" and view.times(20) == "в 20 раз"


def test_yandex_clean_param_covers_new_conditions(opened, web):
    line = "Clean-param: city&rate_min&rate_max&grow_min&grow_max&adv_min&adv_max&order&ret&adviews&product&dir&kind\n"
    assert line in opened.get("/robots.txt", headers=NEW).text
    assert line not in web.get("/robots.txt").text


def test_trailing_slash_moves_for_good(opened):
    for url, target in (("/tg/", "/tg"), ("/tg/chan_5/?utm_source=x", "/tg/chan_5?utm_source=x"),
                        ("//evil.tld/", "/evil.tld")):
        r = opened.get("http://testserver" + url, headers=NEW, follow_redirects=False)
        assert (r.status_code, r.headers["location"]) == (301, target), url
    assert opened.get("/tg/Chan_5", headers=NEW, follow_redirects=False).status_code == 301


def test_section_pages_describe_themselves(opened):
    """У каждого раздела своё описание и разметка со списком."""
    seen = set()
    for url in ("/topics", "/cities", "/rankings", "/advertisers", "/podborki", "/about"):
        text = opened.get(url, headers=NEW).text
        seen.add(re.search(r'<meta name="description" content="([^"]+)"', text)[1])
        if url != "/about":
            assert ld(text, "CollectionPage")["mainEntity"]["itemListElement"], url
    assert len(seen) == 6


def test_empty_company_search_is_not_a_page(opened):
    r = opened.get("/advertisers?q=zzzzqq", headers=NEW)
    assert r.status_code == 404 and "noindex" in r.text
    assert "ООО «ПРИМЕР»" in opened.get("/advertisers?q=" + quote('ООО "Пример"'), headers=NEW).text


def test_company_channels_are_paged(web, monkeypatch):
    monkeypatch.setattr("app.v2.app.COMPANY_CHANNELS", 1)
    first, second = get(web, f"/advertisers/{FIRM}"), get(web, f"/advertisers/{FIRM}?page=2")
    assert first.status_code == second.status_code == 200 and canonical(second.text) == f"/advertisers/{FIRM}?page=2"
    links = [re.search(r'data-main>([^<]+)<', r.text)[1] for r in (first, second)]
    assert links[0] != links[1] and title(first.text) != title(second.text)
    assert get(web, f"/advertisers/{FIRM}?page=3").status_code == 404


def test_ads_without_advertiser_do_not_contradict(layer, make_client, path, dsn):
    """Посты с признаком рекламы есть, рекламодателя нет: «не нашли» и список постов рядом не стоят."""
    layer.channel(1, "tg", "noname", subscribers=5000, views_organic=900, views_ad=640, ads_30d=5, adv_total=0)
    layer.post(1, "a1", 2, is_ad=True, text="Скидки")
    layer.go_live()
    assert builder.run(dsn, path, alert=pytest.fail)
    text = visible(get(make_client(front_file=str(path)), "/tg/noname").text)
    assert "Посты, похожие на рекламу" in text and "640" not in text
    assert "Рекламных постов с маркировкой" not in text and "Размещений с маркировкой за полгода рекламодателя не определили" in text


def test_last_post_is_never_in_the_future(layer, make_client, path, dsn):
    layer.channel(1, "tg", "early", subscribers=5000, last_post_at=NOW + timedelta(days=3))
    layer.go_live()
    assert builder.run(dsn, path, alert=pytest.fail)
    text = visible(get(make_client(front_file=str(path)), "/tg/early").text)
    assert f"Последний пост {view.day(NOW)}" in text


def test_short_history_is_not_90_days(layer, make_client, path, dsn):
    layer.channel(1, "tg", "young", subscribers=5000, growth_90d=1.4, growth_28d=1.4)
    layer.history(1, [(NOW.date() - timedelta(days=14 * n), 5000 - 30 * n) for n in range(3)])
    layer.go_live()
    assert builder.run(dsn, path, alert=pytest.fail)
    row_ = make_client(front_file=str(path)).get("/api/channels?ids=1", headers=NEW).json()["rows"][0]
    assert row_["grow"] is None


def test_wrong_wowblogger_card_has_no_order_button(layer, make_client, tmp_path, dsn):
    """Карточка WOWBLOGGER чужая: заказ по ней ушёл бы другому каналу."""
    for i, name in ((1, "right"), (2, "wrong")):
        layer.channel(i, "tg", name, subscribers=5000, wowblogger_slug="one", blogger_id=7)
    layer.go_live()
    (tmp_path / builder.WRONG_CARDS).write_text("# список\n\ntg/Wrong  # карточка другого канала\nvk/right\n", "utf-8")
    file = tmp_path / "front.sqlite"
    assert builder.run(dsn, file, alert=pytest.fail)
    client = make_client(front_file=str(file))
    assert 'class="cta"' in get(client, "/tg/right").text and 'class="cta"' not in get(client, "/tg/wrong").text
    assert get(client, "/tg").text.count('class="ord"') == 1


def test_second_build_does_not_touch_the_running_one(layer, tmp_path, dsn):
    import fcntl
    layer.channel(1, "tg", "one", subscribers=5000)
    layer.go_live()
    file, temp = tmp_path / "front.sqlite", tmp_path / "front.sqlite.tmp"
    temp.write_text("чужая сборка", "utf-8")
    with open(tmp_path / "front.sqlite.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert builder.run(dsn, file, alert=pytest.fail)
        assert not builder.run(dsn, file, force=True, alert=pytest.fail)
        assert temp.exists() and not file.exists()
    assert builder.run(dsn, file, alert=pytest.fail) and file.exists() and not temp.exists()


def test_removed_channel_is_gone_everywhere(layer, make_client, tmp_path, dsn):
    """Сначала страница закрывается по старому файлу, после сборки канал уходит и из списков. Второй вид тоже."""
    seed(layer)
    file = tmp_path / "front.sqlite"
    assert builder.run(dsn, file, alert=pytest.fail)
    with layer.conn.cursor() as cur:
        cur.execute("INSERT INTO public.channel_near VALUES (5, '{21}', '{6,7}')")
        cur.execute("INSERT INTO public.channel_removed VALUES (7), (21)")
    client = make_client(front_file=str(file))
    for headers in (NEW, {}):
        assert client.get("/tg/chan_7", headers=headers).status_code == 404
        assert client.get("/tg/chan_6", headers=headers).status_code == 200
    assert builder.run(dsn, file, force=True, alert=pytest.fail)
    client = make_client(front_file=str(file))
    for headers in (NEW, {}):
        for url in ("/", "/tg", "/vk", "/category/" + quote(NEWS), "/city/kazan", "/tg/chan_5", "/tg/chan_6"):
            text = client.get(url, headers=headers).text
            assert "chan_7\"" not in text and "chan_21\"" not in text, (url, headers)
    assert get(client, "/api/peek/7").status_code == 404
    assert get(client, f"/advertisers/{FIRM}").text.count("/tg/chan_7") == 0
    site = client.get("/sitemap-channels-1.xml").text
    assert "/tg/chan_5<" in site and "/tg/chan_7<" not in site and "/vk/chan_21<" not in site


def test_search_file_skips_removed(layer, tmp_path, dsn):
    spec = importlib.util.spec_from_file_location("search_index", ROOT / "deploy" / "search_index.py")
    search = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(search)
    seed(layer)
    with layer.conn.cursor() as cur:
        cur.execute("INSERT INTO public.channel_removed VALUES (7)")
    file = tmp_path / "search.sqlite"
    assert search.run(dsn, file, alert=pytest.fail)
    with sqlite3.connect(file) as db:
        assert db.execute("SELECT count(*), sum(id = 7) FROM ch").fetchone() == (29, 0)


def test_platform_icons_are_served(web):
    assert 'href="/assets/v2/max.png"' in get(web, "/").text
    r = web.get("/assets/v2/max.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


# ── строка над списком: площадки, порядок и вид (26.12.2026) ─────────────────

def orders(text):
    """Выборы порядка на странице: (все варианты, выбранный)."""
    out = []
    for box in re.findall(r"<select[^>]*data-sort[^>]*>.*?</select>", text, re.S):
        items = re.findall(r'<option value="([^"]*)"([^>]*)>([^<]*)', box)
        out.append(([v for v, _, _ in items], [name for _, extra, name in items if "selected" in extra]))
    return out


@pytest.mark.parametrize("url,chosen", [
    ("/", "Сначала с заказом"), ("/tg?sort=views", "По просмотрам"), ("/?sort=subs&dir=asc", "Меньше подписчиков"),
    ("/city/kazan?sort=adv", "По рекламодателям")])
def test_order_is_a_control_on_phone_and_desktop(web, url, chosen):
    """Порядок меняют, а не читают: выбор есть рядом с условиями (телефон) и в строке площадок (компьютер)."""
    text = get(web, url).text
    found = orders(text)
    assert len(found) == 2 and found[0] == found[1] and found[0][1] == [chosen]
    assert found[0][0][0] == "" and {"views", "rate", "subs", "grow", "adv"} <= set(found[0][0])
    row = text[text.index("data-oneline"):text.index("</section>", text.index("data-oneline"))]
    assert "data-sort" in row and "Порядок:" not in text


def test_nothing_to_order_in_an_empty_result(web):
    row = get(web, "/tg?subs_min=900000000").text.split("data-oneline")[1][:3000]
    assert "data-sort" not in row and "data-dense" not in row


def test_look_check_knows_every_kind_of_page():
    """Новый шаблон без адреса в `deploy/look.py` остался бы без проверки вида."""
    look = (ROOT / "deploy" / "look.py").read_text(encoding="utf-8")
    known = {"catalog": '"/tg"', "topic": "/category/", "channel": "nm a", "advertiser": "/advertisers/", "search": "/search?q=",
             "collections": "/podborki", "compare": "/compare?ids=", "404": "/net-takoj-stranicy",
             "thanks": None}                      # «Спасибо» открывается только после отправки формы
    for file in sorted((ROOT / "app" / "templates" / "v2").glob("[!_]*.html")):
        if file.stem != "base":
            mark = known.get(file.stem, f'"/{file.stem}"')
            assert mark is None or mark in look, file.name


@pytest.mark.parametrize("page", ["/topics", "/cities"])
def test_second_click_on_a_column_turns_the_order(web, page):
    """Стрелка у колонки обещает обе стороны, как в списке каналов."""
    down, up = get(web, f"{page}?sort=views").text, get(web, f"{page}?sort=views&dir=asc").text
    assert f'href="{page}?sort=views&amp;dir=asc"' in down and 'aria-sort="descending"' in down
    assert f'href="{page}?sort=views"' in up and 'aria-sort="ascending"' in up and "↑" in up


def test_order_of_cities_keeps_the_search(web, path):
    with sqlite3.connect(path) as db:       # второй город: по одному найденному сайт сразу уводит на его страницу
        for table, key in (("city", "slug"), ("norm", "slug")):
            names = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
            picked = ", ".join("'kazan-2'" if n == key else "'Казань вторая'" if n == "name" else n for n in names)
            db.execute(f"INSERT INTO {table} SELECT {picked} FROM {table} WHERE {key} = 'kazan'")
    text = get(web, "/cities?q=" + quote("казань")).text
    links = re.findall(r'<th class="r"[^>]*><a href="([^"]*)"', text)
    assert links and all("q=" in x for x in links)


def test_topics_count_matches_the_table(web):
    text = get(web, "/topics?platform=vk").text
    said = int(re.search(r"<h1>Тематики</h1><p>(\d+)", text)[1])
    assert said == text.split("<tbody>")[1].split("</tbody>")[0].count("<tr>")


def test_codes_in_max_names_are_decoded():
    assert channel_name("Находки WB &amp; OZON", "wb") == "Находки WB & OZON"
    assert channel_title("&quot;Смех&quot;", "smeh", "max").startswith('"Смех"')
