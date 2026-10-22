"""T-118: «Заказать рекламу» — первое действие карточки канала.

До T-118 единственной акцентной кнопкой в шапке была «Открыть канал», а выход
в WOWBlogger у основного канала жил только в правой колонке. T-118 поставила
его первым в шапке. Надпись одна на все выходы (каталог, панель): «Заказать
рекламу» — так действие названо на стороне WOWBlogger.

Правка T-146 (PO 22.10): в первом блоке карточки кнопки заказа нет ни на
компьютере, ни на телефоне — выход остаётся в правой колонке и в панели для
телефона после «Чем выделяется». Тесты шапки переписаны под это правило: в
первом блоке только «Открыть канал», соседи — вкладки без своей кнопки.
"""
import re

import pytest

from conftest import assert_only_allowed_scripts

pytestmark = pytest.mark.integration

CARD = re.compile(r'<section class="card(?: [^"]*)?" id="ch-\d+">(.*?)\n</section>', re.S)
BUTTON = re.compile(r'<a class="btn([^"]*)"[^>]*href="([^"]*)"[^>]*>(.*?)</a>', re.S)
INVITE_PANEL = re.compile(r'<div class="group invite-panel">(.*?)</div>', re.S)


def text_of(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).replace("\xa0", " ").split())


def buttons_of(html: str) -> list[tuple[str, str, str]]:
    """Кнопки куска разметки по порядку: (классы, адрес, видимый текст)."""
    return [(cls.strip(), href, text_of(inner)) for cls, href, inner in BUTTON.findall(html)]


# ── первый блок карточки (T-146: без кнопки заказа) ─────────────────────────

def test_order_button_left_the_head_and_lives_in_the_panel(layer, client):
    layer.channel(1, "tg", "ordered", wowblogger_slug="ordered", blogger_id=77,
                  url="https://t.me/ordered", views_organic=22_200, views_ad=95_400)
    layer.go_live()

    body = client.get("/tg/ordered").text
    head = CARD.search(body).group(1)
    assert buttons_of(head) == [("btn--ghost card-open", "https://t.me/ordered",
                                 "Открыть канал")]
    assert "wowblogger.ru" not in head and "order-btn" not in body

    panel = INVITE_PANEL.search(body).group(1)
    [(cls, href, text)] = buttons_of(panel)
    assert href.startswith("https://wowblogger.ru/bloggers/ordered?")
    assert "utm_term=card" in href and "utm_content=77" in href
    assert text == "Заказать рекламу →"
    assert "до 95 тыс." in text_of(panel)       # тот же крючок, что в каталоге
    assert_only_allowed_scripts(body, where=" (карточка канала)")


def test_head_without_a_number_has_no_order_button_either(layer, client):
    layer.channel(1, "tg", "silent", wowblogger_slug="silent",
                  url="https://t.me/silent", views_organic=None, views_ad=None, ads_30d=0)
    layer.go_live()

    head = CARD.search(client.get("/tg/silent").text).group(1)
    assert "Заказать рекламу" not in head
    assert "увидят" not in head


def test_channel_without_a_slug_keeps_only_the_ghost_open_button(layer, client):
    layer.channel(1, "tg", "orphan", wowblogger_slug=None, url="https://t.me/orphan")
    layer.go_live()

    body = client.get("/tg/orphan").text
    head = CARD.search(body).group(1)
    assert buttons_of(head) == [("btn--ghost card-open", "https://t.me/orphan", "Открыть канал")]
    assert "wowblogger.ru" not in body


# ── соседняя площадка автора ─────────────────────────────────────────────────

def test_sibling_is_a_tab_without_its_own_order_button(layer, client):
    """T-146: соседа на карточке нет блоком, значит нет и его кнопки заказа:
    закажут на его собственной странице, куда ведёт вкладка."""
    layer.channel(1, "tg", "main_one", wowblogger_slug="author", blogger_id=5,
                  url="https://t.me/main_one", views_ad=95_400)
    layer.channel(2, "vk", "side_one", wowblogger_slug="author-vk", blogger_id=5,
                  url="https://vk.com/side_one", views_ad=None, views_organic=None, ads_30d=0)
    layer.sibling(1, 2)
    layer.sibling(2, 1)
    layer.go_live()

    body = client.get("/tg/main_one").text
    assert "author-vk" not in body
    assert 'href="/vk/side_one"' in body
    assert "Страница канала →" not in body
    assert body.count("Заказать рекламу") == 2           # панель и её копия для телефона
    assert "Разместить рекламу в WOWBlogger" not in body


# ── одно слово на все выходы ─────────────────────────────────────────────────

def test_every_exit_to_wowblogger_says_order_ads(layer, client):
    layer.channel(1, "tg", "worded", subscribers=300_000, wowblogger_slug="worded",
                  url="https://t.me/worded", views_ad=95_400)
    layer.channel(2, "tg", "worded_silent", subscribers=200_000, wowblogger_slug="worded-silent",
                  url="https://t.me/worded_silent", views_ad=None, views_organic=None, ads_30d=0)
    layer.go_live()

    catalog = client.get("/").text
    assert catalog.count("Заказать рекламу") == 2
    assert "Разместить" not in catalog

    card = client.get("/tg/worded").text
    panel = INVITE_PANEL.search(card)
    assert panel is not None
    assert text_of(panel.group(1)).endswith("Заказать рекламу →")
    assert "Подробнее" not in card and "Разместить" not in card

    silent = client.get("/tg/worded_silent").text
    panel = INVITE_PANEL.search(silent)
    assert text_of(panel.group(1)) == "Реклама в этом канале Заказать рекламу →"
