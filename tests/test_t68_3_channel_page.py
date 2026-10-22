"""T-68.3: страница канала — отступ плиток, выравнивание цифр, верхние кромки.

Раскладку CSS тест не проверяет: он держит разметочные швы, без которых правка
молча разъедется обратно — крошки над обеими колонками, оглавление площадок
двумя вставками, текущая площадка без ссылки, длинные имена обрезаны.

Правка T-146 (PO 22.10): оглавление площадок двумя вставками убрано, площадки
автора — вкладками под заголовком. Тесты оглавления переписаны на вкладки:
текущая без ссылки, длинное имя обрезано, подписчики стоят во вкладке.
"""
import pytest

from conftest import assert_only_allowed_scripts

pytestmark = pytest.mark.integration


def family(layer, name_main="Канал main_channel", name_sib="Канал vk_page", **kw):
    layer.channel(1, "tg", "main_channel", subscribers=120_000, blogger_id=7,
                  blogger_has_siblings=True, display_name=name_main, **kw)
    layer.channel(2, "vk", "vk_page", subscribers=48_000, blogger_id=7,
                  blogger_has_siblings=True, display_name=name_sib)
    layer.sibling(1, 2)
    layer.sibling(2, 1)


# ── верхние кромки колонок ──────────────────────────────────────────────────

def test_breadcrumbs_stand_above_both_columns(layer, client):
    """Крошки внутри колонки опускали белую карточку на свою высоту, и правая
    колонка выглядела поднятой над основной."""
    layer.channel(1, "tg", "lonely")
    layer.go_live()
    body = client.get("/tg/lonely").text
    assert body.index('class="breadcrumbs"') < body.index('class="channel-layout"')


def tabs_of(body: str) -> str:
    start = body.index('<nav class="card-tabs"')
    return body[start:body.index("</nav>", start)]


def test_platforms_are_tabs_above_the_first_block_not_in_a_column(layer, client):
    """T-146 (PO 22.10): оглавление площадок (правая колонка и вставка для
    телефона) убрано, площадки автора — вкладками под заголовком, над первым
    блоком и над обеими колонками."""
    family(layer)
    layer.go_live()
    body = client.get("/tg/main_channel").text
    assert "sites-nav" not in body
    assert body.index('<nav class="card-tabs"') < body.index('<section class="card') \
        < body.index('class="channel-layout"')
    side = body.split('<aside class="side channel-side">')[1]
    assert "Площадки автора" not in side


def test_side_column_keeps_placement_then_feedback(layer, client):
    family(layer, wowblogger_slug="vykhino-zhulebino-2")
    layer.go_live()
    body = client.get("/tg/main_channel").text
    side = body.split('<aside class="side channel-side">')[1]
    assert side.index("Вашу рекламу в этом канале") < side.index("Нашли неточность?") \
        < side.index("Последнее обновление")


# ── вкладки площадок ────────────────────────────────────────────────────────

def test_tabs_are_set_once(layer, client):
    """Одна разметка вкладок на все ширины: на телефоне полоса листается вбок."""
    family(layer)
    layer.go_live()
    body = client.get("/tg/main_channel").text
    assert body.count('<nav class="card-tabs"') == 1
    assert body.count('href="/vk/vk_page"') == 1


def test_current_platform_is_marked_but_is_not_a_link(layer, client):
    family(layer)
    layer.go_live()
    tabs = tabs_of(client.get("/tg/main_channel").text)
    assert '<span class="card-tab on" aria-current="page">' in tabs
    assert 'href="/tg/main_channel"' not in tabs, "ссылка «сюда же» во вкладках не нужна"


def test_long_platform_name_is_clipped(layer, client):
    family(layer, name_main="Очень длинное название канала про всё на свете")
    layer.go_live()
    body = client.get("/tg/main_channel").text
    assert "Очень длинное название канала про всё на свете" in body, "в шапке имя целиком"
    assert "Очень длинное название…" in tabs_of(body), "во вкладке имя обрезано"


def test_subscribers_stand_in_the_tabs(layer, client):
    family(layer)
    layer.go_live()
    tabs = tabs_of(client.get("/tg/main_channel").text).replace("\xa0", " ")
    assert '<span class="n">48 тыс.</span>' in tabs
    assert '<span class="n">120 тыс.</span>' in tabs


def test_no_platform_list_without_siblings(layer, client):
    layer.channel(1, "tg", "lonely")
    layer.go_live()
    body = client.get("/tg/lonely").text
    assert "card-tabs" not in body
    assert "площадки автора" not in body.lower()


def test_no_client_side_code_but_metrika_appeared(layer, client):
    family(layer)
    layer.go_live()
    assert_only_allowed_scripts(client.get("/tg/main_channel").text)
