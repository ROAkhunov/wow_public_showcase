"""T-65: площадки автора полными блоками и пагинация ленты.

Решение PO 27.07, подтверждённое 20.08: табов нет, площадки автора выводятся
целиком вертикальным скроллом. В T-61 они собрались строкой чипсов — это дефект
приёмки, а не смена рамок.

Лента при этом пагинируется (решение PO 20.08, отменяет «пагинации ленты нет» от
11.08): 10 постов и кнопка «Ещё» — переход на следующий адрес (с T-155 это
кнопка GET-формы, а не ссылка: по `?posts=N` ходил Google). Клиентского JS на сайте нет,
поэтому «прогрузить ещё» означает открыть следующий адрес.

Правка T-146 (PO 22.10): соседние площадки на карточке только вкладками, без
метрик, ленты и рекламодателей (отменяет полные блоки 27.07). Лента без
параметра — три поста и «Все публикации за месяц (N)» на `?posts=2#post-4`,
дальше по десятку. Тесты обоих правил переписаны под это.
"""
import pytest

from conftest import assert_only_allowed_scripts, forms


def more_form(body):
    """Форма «Ещё» своей ленты, если она есть (T-155)."""
    found = [f for f in forms(body) if "posts" in f["fields"]]
    assert len(found) <= 1, found
    return found[0] if found else None

pytestmark = pytest.mark.integration


def family(layer):
    """Автор с тремя площадками: две в базе, третья своей страницей."""
    main = layer.channel(1, "tg", "main_channel", subscribers=120_000, blogger_id=7,
                         blogger_has_siblings=True)
    vk = layer.channel(2, "vk", "vk_page", subscribers=48_000, blogger_id=7,
                       blogger_has_siblings=True, views_organic=9_000,
                       coverage_ratio=18.7, ad_share_30d=12.0)
    layer.sibling(1, 2)
    layer.sibling(2, 1)
    return main, vk


# ── площадки автора (T-146: вкладки вместо полных блоков) ───────────────────

def test_sibling_platform_is_a_tab_not_a_full_block(layer, client):
    """T-146 (PO 22.10) отменяет полные блоки 27.07: у соседа на карточке
    вкладка с именем и подписчиками, без метрик, ленты и рекламодателей."""
    family(layer)
    layer.post(2, "vp1", text="Пост во вконтакте про кухню")
    layer.history(2, [("2026-05-01", 40_000), ("2026-06-01", 44_000),
                      ("2026-07-01", 48_000)])
    layer.advertiser(2, "ООО «Соседи»", inn="7712345678")
    layer.go_live()

    body = client.get("/tg/main_channel").text
    tabs = body[body.index('<nav class="card-tabs"'):body.index("</nav>",
                                                               body.index('<nav class="card-tabs"'))]
    assert "48 тыс." in tabs.replace("\xa0", " "), "у вкладки соседа нет подписчиков"
    assert "про кухню" not in body, "лента соседа на карточке"
    assert "ООО «Соседи»" not in body, "рекламодатели соседа на карточке"
    assert "Динамика подписчиков" not in body


def test_platforms_are_tabs_linking_to_their_own_pages(layer, client):
    family(layer)
    layer.go_live()
    body = client.get("/tg/main_channel").text
    assert 'href="/vk/vk_page"' in body
    assert 'id="ch-2"' not in body and 'href="#ch-2"' not in body


def test_author_line_names_only_what_we_have(layer, client):
    """Дзен, инстаграм и тикток в дамп не попадают вовсе, часть площадок автора
    не появится никогда. Строка «Автор ведёт» называет только площадки базы."""
    family(layer)
    layer.go_live()
    body = client.get("/tg/main_channel").text
    assert "Автор ведёт Telegram, ВКонтакте" in body


def test_single_channel_has_no_platforms_block_at_all(layer, client):
    layer.channel(1, "tg", "lonely")
    layer.go_live()
    body = client.get("/tg/lonely").text
    assert "площадки автора" not in body.lower()


def test_sibling_block_links_to_its_own_page(layer, client):
    family(layer)
    layer.go_live()
    assert '/vk/vk_page' in client.get("/tg/main_channel").text


# ── пагинация ленты (T-146: три поста, дальше по десятку) ───────────────────

def feed_of(layer, cid, n):
    for i in range(n):
        layer.post(cid, f"p{i}", text=f"Публикация номер {i}", days_ago=i)


def test_feed_shows_three_posts_and_offers_the_whole_month(layer, client):
    layer.channel(1, "tg", "talky")
    feed_of(layer, 1, 25)
    layer.go_live()

    body = client.get("/tg/talky").text
    assert body.count("Публикация номер") == 3
    more = more_form(body)
    assert more, "кнопки «Все публикации за месяц» нет"
    assert more["fields"] == {"posts": "2"}
    assert more["attrs"]["action"] == "/tg/talky#post-4", (
        "кнопка без якоря на новый пост вернёт на верх страницы")
    assert more["buttons"][0]["text"] == "Все публикации за месяц (25)"


def test_second_page_of_the_feed_continues_the_same_channel(layer, client):
    """Лента накопительная (T-108): с T-146 страница N несёт посты
    1…(N−1)·10, вторая — первый десяток."""
    layer.channel(1, "tg", "talky")
    feed_of(layer, 1, 25)
    layer.go_live()

    body = client.get("/tg/talky?posts=2").text
    assert body.count("Публикация номер") == 10
    assert "Публикация номер 0" in body and "Публикация номер 9" in body


def test_last_page_of_the_feed_offers_nothing_more(layer, client):
    layer.channel(1, "tg", "talky")
    feed_of(layer, 1, 12)
    layer.go_live()
    # Подстрока `posts=3` на странице есть и законно: в скрытом `back` формы
    # «Сообщить». Ищется сама форма «Ещё». Страниц у 12 постов три.
    assert more_form(client.get("/tg/talky?posts=2").text) is not None
    assert more_form(client.get("/tg/talky?posts=3").text) is None


def test_feed_anchor_lands_on_the_first_new_post_own_channel_only(layer, client):
    """T-108: якорь «Ещё» клеит первый новый пост, не секцию целиком. Лента
    соседа на карточке не выводится вовсе (T-146)."""
    main, vk = family(layer)
    feed_of(layer, 1, 25)
    layer.post(2, "vp1", text="Пост во вконтакте")
    layer.go_live()

    page3 = client.get("/tg/main_channel?posts=3").text
    assert page3.count("Публикация номер") == 20
    assert 'id="post-11"' in page3
    assert page3.count('id="post-') == 20
    assert "Пост во вконтакте" not in page3
    assert "Все публикации канала" not in page3


def test_feed_page_beyond_the_last_is_404_not_an_empty_page(layer, client):
    """`posts` это номер страницы: мусор в нём означает несуществующую страницу,
    как и у `page`, то есть 404, а не редирект."""
    layer.channel(1, "tg", "talky")
    feed_of(layer, 1, 12)
    layer.go_live()

    assert client.get("/tg/talky?posts=9").status_code == 404
    assert client.get("/tg/talky?posts=abc").status_code == 404
    assert client.get("/tg/talky?posts=0").status_code == 404


def test_first_page_of_the_feed_spelled_out_redirects_to_the_bare_address(layer, client):
    layer.channel(1, "tg", "talky")
    feed_of(layer, 1, 12)
    layer.go_live()
    r = client.get("/tg/talky?posts=1", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/tg/talky"


def test_feed_pages_are_closed_from_the_index_and_point_at_the_channel(layer, client,
                                                                       make_client):
    layer.channel(1, "tg", "talky")
    feed_of(layer, 1, 25)
    layer.go_live()

    r = make_client(noindex=False).get("/tg/talky?posts=2")
    assert r.headers["X-Robots-Tag"] == "noindex, follow"
    assert 'rel="canonical" href="https://fomobase.ru/tg/talky"' in r.text


def test_sibling_feed_sends_the_reader_to_the_siblings_own_page(layer, client):
    """У соседа «Ещё» ведёт на его страницу, а не на следующую страницу этой:
    адрес у него уже есть, новые плодить незачем."""
    family(layer)
    feed_of(layer, 2, 25)
    layer.go_live()

    body = client.get("/tg/main_channel").text
    assert more_form(body) is None, "у соседа нет формы «Ещё» на следующую страницу"
    assert 'href="/vk/vk_page"' in body


def test_channel_page_has_no_script_but_metrika(layer, client):
    """«Ещё» это ссылка, а не подгрузка: шов 3 не ослабляется."""
    family(layer)
    feed_of(layer, 1, 25)
    layer.go_live()
    assert_only_allowed_scripts(client.get("/tg/main_channel").text)


# ── мёртвая метрика ──────────────────────────────────────────────────────────

def test_er_tile_is_hidden_while_the_coverage_is_tiny(layer, client):
    layer.channel(1, "tg", "example_channel", er_percent=4.2)
    layer.go_live(channels_total=140_015, er_covered=37)
    assert "4,2" not in client.get("/tg/example_channel").text


def test_er_tile_returns_once_the_coverage_crosses_a_half(layer, client):
    layer.channel(1, "tg", "example_channel", er_percent=4.2)
    layer.go_live(channels_total=140_015, er_covered=90_000)
    assert "4,2" in client.get("/tg/example_channel").text
