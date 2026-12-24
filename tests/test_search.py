"""Поиск каналов: адрес `/search`, подсказки `/search/suggest`, поле в шапке.

Файл поиска в тестах собирает настоящий сборщик по засеянному слою.
"""
import re

import pytest

from conftest import assert_only_allowed_scripts


@pytest.fixture
def site(layer, make_client, make_index):
    """Витрина с десятком каналов. `seed` добавляет свои до сборки файла."""
    def _site(seed=None, **settings):
        c = layer.channel
        c(1, "tg", "big_cook", display_name="Лучшие рецепты Повара", subscribers=3_000_000,
          description="Кулинария каждый день")
        c(2, "tg", "recepty", display_name="Рецепты", subscribers=50_000, description="Готовим дома")
        c(3, "vk", "small_food", display_name="Еда", subscribers=9_000_000,
          description="Рецепт дня. Рецепты. Рецепты и рецепты")
        c(4, "tg", "memolenta", display_name="Мемолента", subscribers=1_700_000, description="Мемы")
        c(5, "tg", "memolenta_old", display_name="Memolenta архив", subscribers=2_000_000, description="")
        c(6, "tg", "elka", display_name="Ёлка и игрушки", subscribers=700, description="Праздник",
          ad_share_30d=50.0, adv_total=0)
        c(7, "yt", "best-kitchen", display_name="Кухня", subscribers=400, description="",
          url="https://www.youtube.com/channel/UCAbC_123-xyz")
        c(8, "max", "perm_news", display_name="События", subscribers=5_000, description="",
          city="Пермь", city_slug="perm", is_local=True)
        c(9, "tg", "author_perm", display_name="Дневник", subscribers=5_000, description="",
          city="Пермь", city_slug="perm", is_local=False)
        layer.category(8, "Новости и СМИ", "news")
        layer.category(2, "Еда и кулинария", "food")
        layer.city("perm", "Пермь", "Перми")
        layer.city_section("max", "perm", channels=12)
        if seed:
            seed(layer)
        layer.go_live()
        return make_client(search_index=make_index(), noindex=False, **settings)
    return _site


def names(response) -> list[str]:
    """Имена каналов выдачи по порядку."""
    assert response.status_code == 200, response.text[:300]
    return re.findall(r'<div class="name">.*?<a href="/([^"]+)"', response.text, re.S)


def find(client, q, **params) -> list[str]:
    return names(client.get("/search", params={"q": q, **params}))


# ── что находится ────────────────────────────────────────────────────────────

def test_order_same_name_then_name_then_description(site):
    # Девять миллионов подписчиков не обгоняют совпадение в названии.
    assert find(site(), "рецепты") == ["tg/recepty", "tg/big_cook", "vk/small_food"]


@pytest.mark.parametrize("q", ["рецепт", "РЕЦЕПТОВ", "рецептами", "  рецепты  "])
def test_word_endings_and_case_do_not_matter(site, q):
    assert set(find(site(), q)) == {"tg/recepty", "tg/big_cook", "vk/small_food"}


@pytest.mark.parametrize("q", ["елка", "Ёлка", "ёлки"])
def test_yo_is_ye(site, q):
    assert find(site(), q) == ["tg/elka"]


def test_all_words_are_required(site):
    assert find(site(), "рецепты повара") == ["tg/big_cook"]


def test_exact_address_beats_bigger_channel(site):
    assert find(site(), "@memolenta")[0] == "tg/memolenta"


def test_topic_and_local_city_are_searchable(site):
    client = site()
    assert find(client, "новости") == ["max/perm_news"]
    # Город автора без признака местного канала городом канала не считается.
    assert "tg/author_perm" not in find(client, "пермь")
    assert "max/perm_news" in find(client, "пермь")


@pytest.mark.parametrize("link, card", [
    ("https://t.me/memolenta", "/tg/memolenta"),
    ("t.me/s/Memolenta?before=5", "/tg/memolenta"),
    ("https://t.me/memolenta/123", "/tg/memolenta"),
    ("vk.com/small_food", "/vk/small_food"),
    ("https://max.ru/perm_news", "/max/perm_news"),
    ("https://www.youtube.com/@best-kitchen", "/yt/best-kitchen"),
    ("https://www.youtube.com/channel/UCAbC_123-xyz", "/yt/best-kitchen"),
    ("https://fomobase.ru/tg/memolenta", "/tg/memolenta"),
    ("https://t.me/memolenta?utm_source=" + "x" * 150, "/tg/memolenta"),
])
def test_link_opens_the_card(site, link, card):
    answer = site().get("/search", params={"q": link}, follow_redirects=False)
    assert (answer.status_code, answer.headers["location"]) == (302, card)


def test_old_link_of_a_renamed_channel_opens_the_card(site):
    client = site(lambda layer: layer.alias(4, "memolenta_first"))
    answer = client.get("/search", params={"q": "t.me/memolenta_first"}, follow_redirects=False)
    assert answer.headers["location"] == "/tg/memolenta"


def test_link_never_leads_outside(site):
    client = site()
    for link in ("https://evil.example/tg/memolenta", "//evil.example/x", "https://t.me//evil.example"):
        answer = client.get("/search", params={"q": link}, follow_redirects=False)
        assert answer.headers.get("location", "/").startswith("/")
        assert not answer.headers.get("location", "/").startswith("//")


# ── когда как спросили не нашлось ────────────────────────────────────────────

def test_wrong_keyboard_layout(site):
    answer = site().get("/search", params={"q": "htwtgns"})
    assert "tg/recepty" in names(answer)
    assert "показываем «рецепты»" in answer.text


def test_transliteration(site):
    answer = site(lambda layer: layer.channel(20, "tg", "dubravin_blog", display_name="Dubravin",
                                              description="")).get("/search", params={"q": "дубравин"})
    assert names(answer) == ["tg/dubravin_blog"]
    assert "показываем «dubravin»" in answer.text


def test_any_word_ignores_service_words(site):
    answer = site().get("/search", params={"q": "рецепты на марсе"})
    assert "tg/recepty" in names(answer)
    assert "хотя бы одно" in answer.text


def test_any_word_puts_more_matches_first(site):
    def seed(layer):
        layer.channel(30, "tg", "one_word", display_name="Огород", subscribers=100, description="")
        layer.channel(31, "tg", "two_words", display_name="Огород и теплица", subscribers=100,
                      description="")
    assert find(site(seed), "огород теплица марсоход") == ["tg/two_words", "tg/one_word"]


@pytest.mark.parametrize("link", [
    "https://t.me/+AbCdEf123", "https://t.me/joinchat/AbC", "https://www.youtube.com/watch?v=abc",
    "https://example.com/page", "t.me/c/123/4",
])
def test_link_without_a_channel_says_so(site, link):
    client = site(lambda layer: layer.channel(30, "tg", "linky", description="https://t.me/x com watch"))
    answer = client.get("/search", params={"q": link})
    assert names(answer) == [] and "Это не ссылка на канал" in answer.text
    assert client.get("/search/suggest", params={"q": link}).json() == {"items": []}


def test_link_to_an_unknown_channel_finds_nothing(site):
    assert find(site(), "https://t.me/nobody_here_big") == []


def test_huge_numbers_are_not_an_error(site):
    client = site()
    huge = "9" * 25
    assert find(client, "рецепты", subs_min=huge) == []
    assert len(find(client, "рецепты", subs_max=huge)) == 3
    assert client.get("/search", params={"q": "рецепты", "page": huge}).status_code == 404


def test_nothing_found(site):
    answer = site().get("/search", params={"q": "ъъъыыы"})
    assert names(answer) == []
    assert "Ничего не нашлось" in answer.text


@pytest.mark.parametrize("q", ['"', "'", '" OR 1', "name:рецепты", "рецепты*", "NEAR(а б)",
                               "(((", "рецепты AND", "-рецепты", "^рецепты", "🍷🍷", "\x00\x01ab",
                               "а'; DROP TABLE ch;--", "%%", "𝐌𝐄𝐌𝐎", "и" * 80, "1 2 3 4 5 6 7 8"])
def test_special_characters_never_break_the_page(site, q):
    client = site()
    assert client.get("/search", params={"q": q}).status_code == 200
    assert client.get("/search/suggest", params={"q": q}).status_code == 200


def test_query_is_escaped(site):
    body = site().get("/search", params={"q": '"><script>alert(1)</script>'}).text
    assert "<script>alert(1)" not in body
    assert_only_allowed_scripts(body)


@pytest.mark.parametrize("q", ["", " ", "к"])
def test_short_query_asks_for_more(site, q):
    answer = site().get("/search", params={"q": q})
    assert answer.status_code == 200
    assert "хотя бы два знака" in answer.text


# ── фильтры, порядок, адрес ──────────────────────────────────────────────────

@pytest.mark.parametrize("params, expected", [
    ({"platform": "vk"}, ["vk/small_food"]),
    ({"cat": "food"}, ["tg/recepty"]),
    ({"subs_min": "1000000"}, ["tg/big_cook", "vk/small_food"]),
    ({"subs_max": "60000"}, ["tg/recepty"]),
    ({"sort": "subscribers"}, ["vk/small_food", "tg/big_cook", "tg/recepty"]),
])
def test_filters_and_sort(site, params, expected):
    assert find(site(), "рецепты", **params) == expected


def test_city_ads_and_flag_filters(site):
    client = site()
    assert find(client, "события", city="perm") == ["max/perm_news"]
    assert find(client, "елка", ads_min="40") == ["tg/elka"]
    assert find(client, "елка", has_ads="1") == []


def test_filters_that_hide_everything_say_so(site):
    answer = site().get("/search", params={"q": "елка", "platform": "vk"})
    assert names(answer) == []
    assert "без них есть" in answer.text and "Сбросить фильтры" in answer.text


@pytest.mark.parametrize("raw, clean", [
    ("q=a+b&platform=&subs_min=&sort=relevance", "/search?q=a+b"),
    ("q=ab&utm_source=x", "/search?q=ab"),
    ("subs_min=5&q=ab", "/search?q=ab&subs_min=5"),
    ("q=ab&platform=zen&city=nowhere", "/search?q=ab"),
])
def test_address_is_cleaned(site, raw, clean):
    answer = site().get(f"/search?{raw}", follow_redirects=False)
    assert (answer.status_code, answer.headers["location"]) == (302, clean)


@pytest.mark.parametrize("raw", ["q=a%20b", "q=a+b", "q=%D1%91%28%7E%2A", "q=ab&sort=views&page=1"])
def test_cleaning_never_loops(site, raw):
    client = site()
    answer = client.get(f"/search?{raw}", follow_redirects=False)
    if answer.status_code == 302:
        answer = client.get(answer.headers["location"], follow_redirects=False)
    assert answer.status_code == 200


def test_pages(site):
    client = site(page_size=2)
    first = client.get("/search", params={"q": "рецепты"})
    assert len(names(first)) == 2 and "page=2" in first.text
    assert find(client, "рецепты", page="2") == ["vk/small_food"]
    for page in ("3", "0", "abc"):
        assert client.get("/search", params={"q": "рецепты", "page": page}).status_code == 404


def test_row_of_a_channel_gone_from_the_dump_is_skipped(site, layer):
    client = site()
    with layer.conn.cursor() as cur:
        cur.execute(f'DELETE FROM "{layer.schema}".channel WHERE id = 1')
    assert find(client, "рецепты") == ["tg/recepty", "vk/small_food"]


# ── подсказки ────────────────────────────────────────────────────────────────

def test_suggest_looks_only_at_name_and_address(site):
    client = site()
    items = client.get("/search/suggest", params={"q": "рецеп"}).json()["items"]
    assert [i["url"] for i in items] == ["/tg/big_cook", "/tg/recepty"]
    assert set(items[0]) == {"name", "url", "code", "platform", "subs"}
    assert client.get("/search/suggest", params={"q": "ре"}).json() == {"items": []}


def test_suggest_has_a_limit_and_knows_the_layout(site):
    def many(layer):
        for i in range(100, 120):
            layer.channel(i, "tg", f"garden_{i}", display_name=f"Огород {i}")
    client = site(many)
    assert len(client.get("/search/suggest", params={"q": "огород"}).json()["items"]) == 7
    assert client.get("/search/suggest", params={"q": "jujhjl"}).json()["items"]


def test_suggest_does_not_touch_postgres(site, monkeypatch):
    client = site()
    monkeypatch.setattr(client.app.state.db, "_conn", lambda: pytest.fail("поход в Postgres"))
    assert client.get("/search/suggest", params={"q": "рецепты"}).json()["items"]


# ── место на сайте ───────────────────────────────────────────────────────────

def test_box_and_script_are_on_every_page(site):
    client = site()
    for path in ("/", "/tg", "/tg/memolenta", "/privacy", "/report", "/search?q=ab", "/nope"):
        body = client.get(path).text
        assert body.count('id="hdr-search"') == 1, path
        assert body.count('<script data-script="search">') == 1, path
        assert_only_allowed_scripts(body, path)


def test_only_the_search_page_carries_the_query(site):
    client = site()
    box = r'id="hdr-q".*?value="([^"]*)"'
    assert re.search(box, client.get("/search?q=ab").text, re.S).group(1) == "ab"
    assert re.search(box, client.get("/tg").text, re.S).group(1) == ""


def test_search_stays_out_of_the_index(site):
    client = site()
    assert client.get("/search?q=ab").headers["X-Robots-Tag"] == "noindex, follow"
    assert client.get("/search/suggest?q=abc").headers["X-Robots-Tag"] == "noindex, follow"
    assert "Disallow: /search\n" in client.get("/robots.txt").text
    assert "/search" not in client.get("/sitemap-sections.xml").text


@pytest.mark.parametrize("content", [None, b"", b"not a database at all" * 50])
def test_without_the_file_only_search_is_down(layer, make_client, tmp_path, content):
    layer.channel(1)
    layer.go_live()
    path = tmp_path / "search.sqlite"
    if content is not None:
        path.write_bytes(content)
    client = make_client(search_index=str(path))
    answer = client.get("/search?q=ab")
    assert answer.status_code == 503 and answer.headers["Retry-After"]
    assert client.get("/search?q=ab&page=2").status_code == 503
    assert "ненадолго недоступен" in answer.text
    assert client.get("/search/suggest?q=abc").status_code == 503
    assert client.get("/").status_code == 200


def test_too_broad_query_is_stopped(site):
    from app import search
    client = site()

    class Eager(search.Index):
        def _open(self):
            conn = super()._open()
            conn.set_progress_handler(lambda: True, 1)
            return conn
    client.app.state.search = Eager(client.app.state.search.path)
    answer = client.get("/search?q=ab")
    assert answer.status_code == 200 and "Слишком общий запрос" in answer.text
