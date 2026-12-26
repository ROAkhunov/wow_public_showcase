"""T-160.1, п. 4: страница «Все подборки» `/podborki` и ссылка на неё в шапке.

Ссылки страницы на подборки — ровно адреса `sitemap-sections.xml` без `/` и без
неё самой: список у карты и у страницы один. Индексируемость проверяется на
клиенте с открытым переключателем.
"""
import re
from urllib.parse import unquote

import pytest

from app.format import date_ru
from conftest import NOW, assert_only_allowed_scripts, chips, seed_podborki

NB = "\u00a0"  # неразрывный пробел в разрядах


@pytest.fixture
def podborki(layer):
    return seed_podborki(layer).go_live()


def sections_map(client) -> list[str]:
    xml = client.get("/sitemap-sections.xml").text
    return [unquote(u.split("fomobase.ru")[-1]) for u in re.findall(r"<loc>(.*?)</loc>", xml)]


def main_part(html: str) -> str:
    return re.search(r"<main[^>]*>(.*?)</main>", html, re.S).group(1)


def links(fragment: str) -> list[str]:
    return [unquote(h) for h in re.findall(r'href="([^"]+)"', fragment)]


def card(html: str, name: str) -> str:
    """Карточка тематики или города по имени."""
    for found in re.findall(r'<div class="hub-card">.*?</div>\s*</div>', html, re.S):
        if f">{name}</a>" in found:
            return found
    raise AssertionError(f"нет карточки {name}")


def text_of(fragment: str) -> str:
    import html as h
    # Пробелы схлопываются только обычные: неразрывный в разрядах числа
    # («1 130») — часть проверки.
    return re.sub(r"[ \t\r\n]+", " ", h.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


# ── адрес, индекс, карта ─────────────────────────────────────────────────────

def test_page_answers_without_robots_header_and_points_at_itself(podborki, make_client):
    site = make_client(noindex=False)
    answer = site.get("/podborki")
    assert answer.status_code == 200
    assert "x-robots-tag" not in answer.headers
    assert '<link rel="canonical" href="https://fomobase.ru/podborki">' in answer.text
    assert "/podborki" in sections_map(site)


def test_closed_site_closes_it_too(podborki, client):
    assert client.get("/podborki").headers["x-robots-tag"] == "noindex, nofollow"


def test_links_are_exactly_the_sections_map(podborki, client):
    # Страница доли рекламы (T-213.6) в том же файле карты, но не подборка.
    mapped = set(sections_map(client)) - {"/", "/podborki", "/reklama-v-telegram"}
    found = set(links(main_part(client.get("/podborki").text)))
    assert found == mapped
    assert mapped == {
        "/tg", "/vk", "/max",
        "/category/авторский-блог", "/category/авторский-блог/tg",
        "/category/авторский-блог/max",
        "/category/новости-и-сми", "/category/новости-и-сми/tg",
        "/city/kazan/tg", "/city/tbilisi/tg", "/city/kazan", "/city/leninogorsk",
    }


def test_sections_map_has_one_more_address(podborki, client):
    paths = sections_map(client)
    assert paths.count("/podborki") == 1
    assert len(paths) == len(set(paths)) == 15


def test_adult_topic_is_not_on_the_page(podborki, client):
    body = client.get("/podborki").text
    assert "18+" not in body
    assert "/category/18" not in body


# ── группы ───────────────────────────────────────────────────────────────────

def test_platforms_group(podborki, client):
    html = main_part(client.get("/podborki").text)
    group = html.split("<h2>По площадкам</h2>", 1)[1].split("<h2>", 1)[0]
    assert links(group) == ["/tg", "/vk", "/max"]
    text = text_of(group)
    assert "Telegram 80 охват поста 379 · реклама у 10%" in text, text
    assert f"ВКонтакте 8 охват поста 1{NB}630 · реклама у 38%" in text, text
    # У MAX охвата нет: и слова нет.
    assert "MAX 12 реклама у 84%" in text, text


def test_category_card_with_chips_of_its_mapped_pairs(podborki, client):
    html = main_part(client.get("/podborki").text)
    found = card(html, "Авторский блог")
    assert links(found) == ["/category/авторский-блог", "/category/авторский-блог/tg",
                            "/category/авторский-блог/max"]
    assert "38 каналов" in text_of(found)
    assert f"охват поста 1{NB}250 · реклама у 33% каналов" in text_of(found)
    # Пара vk с тремя каналами в карту не входит: чипа нет, серого числа тоже.
    assert [c["text"] for c in chips(found)] == ["Telegram 25", "MAX 10"]


def test_city_on_one_platform_leads_to_its_pair(podborki, client):
    found = card(main_part(client.get("/podborki").text), "Тбилиси")
    assert links(found)[0] == "/city/tbilisi/tg"
    assert "10 каналов" in text_of(found)


def test_city_without_pairs_has_no_chips(podborki, client):
    found = card(main_part(client.get("/podborki").text), "Лениногорск")
    assert links(found) == ["/city/leninogorsk"]
    assert "13 каналов" in text_of(found)
    assert chips(found) == []


def test_city_with_a_general_page_and_a_pair(podborki, client):
    found = card(main_part(client.get("/podborki").text), "Казань")
    assert links(found) == ["/city/kazan", "/city/kazan/tg"]
    assert "15 каналов" in text_of(found)
    assert [c["text"] for c in chips(found)] == ["Telegram 12"]


def test_cards_go_from_large_to_small(podborki, client):
    html = main_part(client.get("/podborki").text)
    cities = html.split("<h2>По городам</h2>", 1)[1]
    order = [cities.index(f">{n}</a>") for n in ("Казань", "Лениногорск", "Тбилиси")]
    assert order == sorted(order)
    topics = html.split("<h2>По тематикам</h2>", 1)[1].split("<h2>", 1)[0]
    assert topics.index(">Авторский блог</a>") < topics.index(">Новости и СМИ</a>")


def test_after_eight_cards_the_rest_is_under_details(layer, client):
    for n in range(1, 10):
        slug = f"topic-{n}"
        for i in range(10):
            cid = n * 100 + i
            layer.channel(cid, "tg", f"t{cid}")
            layer.category(cid, f"Тема {n}", slug)
        layer.section("", slug, name=f"Тема {n}", channels=10 + n)
    layer.section("", "", channels=90)
    layer.section("tg", "", channels=90)
    layer.go_live()
    html = main_part(client.get("/podborki").text)
    topics = html.split("<h2>По тематикам</h2>", 1)[1].split("<h2>", 1)[0]
    visible, rest = topics.split("<details", 1)
    assert visible.count('class="hub-card"') == 8
    assert rest.count('class="hub-card"') == 1
    assert "Ещё 1 тематика" in rest and "Свернуть" in rest
    # Видны самые большие: «Тема 1» с одиннадцатью каналами ушла под «Ещё».
    assert ">Тема 1</a>" in rest
    assert "<script" not in topics


# ── тексты ───────────────────────────────────────────────────────────────────

def test_title_heading_intro_and_description(podborki, client):
    html = client.get("/podborki").text
    assert "<title>Подборки каналов по темам и городам — Fomobase</title>" in html
    assert "<h1>Все подборки каналов</h1>" in html
    intro = re.search(r'<div class="hero">.*?<p>(.*?)</p>', html, re.S).group(1)
    assert " ".join(intro.split()) == (
        "Подборка это список каналов одной тематики или одного города, на одной площадке "
        "или на всех сразу, по числу подписчиков. В каждой есть разбор цифр: чем её "
        "каналы отличаются от остальных и кто покупает рекламу, а в подборках от 20 "
        "каналов ещё и кто растёт быстрее. Всего 12 подборок, данные на "
        f"{date_ru(NOW)}, реклама по маркировке за полгода.")
    desc = re.search(r'<meta name="description" content="([^"]*)"', html).group(1)
    assert desc == ("Подборки каналов по 2 тематикам и 3 городам в Telegram, ВКонтакте, "
                    "MAX и YouTube, всего 12 подборок. У каждой число каналов и доля рекламы.")


def test_group_lines(podborki, client):
    text = text_of(main_part(client.get("/podborki").text))
    assert ("2 тематики, 3 подборки по площадкам. Число у площадки это каналы в "
            "подборке.") in text
    assert "3 города, 2 подборки по площадкам. Только местные каналы и группы." in text


def test_dative_in_description_agrees_with_one(layer, client):
    for i in range(10):
        layer.channel(i + 1, "tg", f"one_{i}", city="Казань", city_slug="kazan",
                      is_local=True)
        layer.category(i + 1, "Одна", "odna")
    layer.city("kazan", "Казань", "Казани")
    layer.city_section("tg", "kazan", channels=10)
    layer.section("", "", channels=10)
    layer.section("tg", "", channels=10)
    layer.section("", "odna", name="Одна", channels=10)
    layer.go_live()
    desc = re.search(r'<meta name="description" content="([^"]*)"',
                     client.get("/podborki").text).group(1)
    assert desc.startswith("Подборки каналов по 1 тематике и 1 городу в Telegram")


# ── шапка и кнопка «Наверх» ──────────────────────────────────────────────────

def nav(html: str) -> str:
    return re.search(r'<nav class="nav">(.*?)</nav>', html, re.S).group(1)


def test_header_links_to_the_page_everywhere(podborki, client):
    for path in ("/", "/tg", "/category/авторский-блог/tg", "/city/kazan", "/tg/blog_tg_1",
                 "/privacy", "/report", "/no-such-page"):
        menu = nav(client.get(path).text)
        assert menu.index('href="/"') < menu.index('href="/podborki"'), path
        assert '<a class="on" href="/">Каталог</a>' in menu, path
        assert '<a href="/podborki">Подборки</a>' in menu, path


def test_header_marks_the_page_on_itself(podborki, client):
    menu = nav(client.get("/podborki").text)
    assert '<a href="/">Каталог</a>' in menu
    assert '<a class="on" href="/podborki">Подборки</a>' in menu


def test_page_keeps_the_no_client_code_rule(podborki, client):
    assert_only_allowed_scripts(client.get("/podborki").text, "/podborki")


def test_page_tells_when_it_changed(podborki, client):
    first = client.get("/podborki")
    assert first.headers["ETag"]
    again = client.get("/podborki", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304
