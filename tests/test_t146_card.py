"""T-146: новая карточка канала (вид M2) — п. 2.1–2.7 задания.

Шов тот же: засеяли публичный слой — дёрнули адрес. Место в подборках, вывод,
заходы рекламодателей, посты в неделю и подписчики автора приезжают колонками
слоя (`channel_place`, `channel_fact`, `channel_advertiser.visits`,
`channel.posts_week`, `channel.family_subscribers`), витрина подбирает слова.

Каналы, компании и города выдуманные: репозиторий публичный.
"""
import html as htmllib
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from conftest import NOW, assert_only_allowed_scripts, forms

pytestmark = pytest.mark.integration

AUTHOR = ("Авторский блог", "авторский-блог")
HUMOR = ("Юмор и мемы", "yumor-i-memy")
NEWS = ("Новости и СМИ", "novosti-i-smi")
TEMPLATE = Path(__file__).resolve().parent.parent / "app" / "templates" / "channel.html"


def text(fragment: str) -> str:
    """Текст разметки без тегов, пробелы схлопнуты, неразрывный — обычный."""
    plain = htmllib.unescape(re.sub(r"<[^>]+>", " ", fragment)).replace("\xa0", " ")
    plain = " ".join(plain.split())
    return re.sub(r" ([:,.])", r"\1", plain)


def _cls(cls: str) -> str:
    """Атрибут class, в котором есть ровно этот класс (`card`, а не `card-tabs`)."""
    return rf'class="(?:[^"]*\s)?{re.escape(cls)}(?:\s[^"]*)?"'


def block(body: str, cls: str) -> str:
    """Разметка первого элемента с классом `cls` до его закрывающего тега."""
    m = re.search(rf"<(\w+)[^>]*{_cls(cls)}[^>]*>", body)
    assert m, f"на странице нет .{cls}"
    tag, start = m.group(1), m.start()
    depth = 0
    for t in re.finditer(rf"<(/?){tag}\b[^>]*>", body[start:]):
        depth += -1 if t.group(1) else 1
        if depth == 0:
            return body[start:start + t.end()]
    return body[start:]


def has(body: str, cls: str) -> bool:
    return re.search(_cls(cls), body) is not None


def h1(body: str) -> str:
    return text(re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S).group(1))


def author_family(layer, **main):
    """Авторский блог в TG с соседом во ВКонтакте и ещё одним в YouTube."""
    layer.channel(1, "tg", "kotiki_blog", display_name="Котики Иры", blogger_id=7,
                  blogger_has_siblings=True, subscribers=120_000, family_subscribers=1_470_000,
                  **main)
    layer.channel(2, "vk", "kotiki_vk", display_name="Котики Иры ВК", blogger_id=7,
                  blogger_has_siblings=True, subscribers=50_000,
                  description="Описание соседа во ВКонтакте")
    layer.channel(3, "yt", "kotiki_yt", display_name="Котики Иры на YouTube про всё на свете",
                  blogger_id=7, blogger_has_siblings=True, subscribers=1_300_000)
    for a, b in ((1, 2), (1, 3), (2, 1), (2, 3), (3, 1), (3, 2)):
        layer.sibling(a, b)
    layer.category(1, *AUTHOR)
    layer.category(1, *HUMOR)


# ── 2.1 соседние площадки только вкладками ───────────────────────────────────

def test_sibling_is_a_tab_not_a_full_block(layer, client):
    author_family(layer)
    layer.post(2, "vk-post", text="Пост соседа во ВКонтакте")
    layer.advertiser(2, 'ООО "СОСЕДНЯЯ РЕКЛАМА"')
    layer.post(1, "own-post", text="Свой пост в Telegram")
    layer.go_live()

    body = client.get("/tg/kotiki_blog").text

    assert "Свой пост в Telegram" in body
    for foreign in ("Пост соседа во ВКонтакте", "СОСЕДНЯЯ РЕКЛАМА",
                    "Описание соседа во ВКонтакте", "Ещё одна площадка автора"):
        assert foreign not in body
    assert not has(body, "ch-block")
    assert not has(body, "sites-nav")
    assert "Площадки автора в нашей базе" not in body


def test_tabs_follow_the_family_with_the_current_one_first_and_not_a_link(layer, client):
    author_family(layer)
    layer.go_live()

    tabs = block(client.get("/tg/kotiki_blog").text, "card-tabs")

    names = re.findall(r'<(?:a|span) class="card-tab[^"]*"', tabs)
    assert names == ['<span class="card-tab on"', '<a class="card-tab"', '<a class="card-tab"']
    assert text(tabs) == ("TG Котики Иры 120 тыс. YT Котики Иры на YouTube про… 1,3 млн "
                          "VK Котики Иры ВК 50 тыс.")
    assert tabs.index('href="/yt/kotiki_yt"') < tabs.index('href="/vk/kotiki_vk"')
    assert 'href="/tg/kotiki_blog"' not in tabs


def test_no_tabs_without_siblings(layer, client):
    layer.channel(1, "tg", "lonely")
    layer.go_live()
    assert not has(client.get("/tg/lonely").text, "card-tabs")


# ── 2.2 порядок сверху вниз ──────────────────────────────────────────────────

def test_h1_names_the_author_platforms_or_the_platform(layer, client):
    author_family(layer)
    layer.channel(9, "vk", "lonely_group", display_name="Одна группа")
    layer.go_live()

    assert h1(client.get("/tg/kotiki_blog").text) == \
        "Котики Иры: площадки автора, реклама и статистика"
    assert h1(client.get("/vk/lonely_group").text) == \
        "Одна группа: ВКонтакте, реклама и статистика"


def test_meta_line_of_an_author_blog_and_of_a_plain_channel(layer, client):
    author_family(layer)
    layer.channel(9, "tg", "plain_one", display_name="Простой канал")
    layer.go_live()

    meta = text(block(client.get("/tg/kotiki_blog").text, "card-meta"))
    assert meta.startswith("Авторский блог · Telegram · kotiki_blog")
    assert "Автор ведёт Telegram, YouTube, ВКонтакте · всего 1,5 млн подписчиков" in meta
    assert text(block(client.get("/tg/plain_one").text, "card-meta")) == "Telegram · plain_one"


def test_author_runs_each_network_once_and_without_a_total_when_it_is_empty(layer, client):
    layer.channel(1, "tg", "two_tg_a", blogger_id=7, blogger_has_siblings=True,
                  family_subscribers=None)
    layer.channel(2, "tg", "two_tg_b", blogger_id=7, blogger_has_siblings=True)
    layer.channel(3, "max", "two_tg_max", blogger_id=7, blogger_has_siblings=True)
    for a, b in ((1, 2), (1, 3), (2, 1), (2, 3), (3, 1), (3, 2)):
        layer.sibling(a, b)
    layer.go_live()

    meta = text(block(client.get("/tg/two_tg_a").text, "card-meta"))

    assert meta.endswith("Автор ведёт Telegram, MAX")
    assert "всего" not in meta
    assert "Telegram, Telegram" not in meta


def test_total_agrees_with_the_number_shown(layer, client):
    layer.channel(1, "tg", "few_a", blogger_id=7, blogger_has_siblings=True,
                  family_subscribers=1_001)
    layer.channel(2, "vk", "few_b", blogger_id=7, blogger_has_siblings=True)
    layer.sibling(1, 2)
    layer.sibling(2, 1)
    layer.go_live()

    assert "· всего 1 001 подписчик" in text(block(client.get("/tg/few_a").text, "card-meta"))


def test_plaques_on_the_avatar(layer, client):
    author_family(layer)
    layer.city("kazan", "Казань", "Казани")
    for i in range(10, 20):
        layer.channel(i, "tg", f"kazan_{i}", subscribers=5_000 - i, city="Казань",
                      city_slug="kazan", is_local=True)
    layer.city_section("tg", "kazan", channels=10)
    layer.channel(30, "tg", "small_town", city="Казань", city_slug="kazan", is_local=False)
    layer.go_live()

    author = block(client.get("/tg/kotiki_blog").text, "card-plaques")
    assert text(author) == "Авторский блог"
    local = block(client.get("/tg/kazan_10").text, "card-plaques")
    assert text(local) == "Казань"
    assert not has(client.get("/tg/small_town").text, "card-plaques")


def test_categories_line_carries_the_place_and_the_city(layer, client):
    layer.city("kazan", "Казань", "Казани")
    layer.channel(1, "tg", "placed", city="Казань", city_slug="kazan", is_local=True)
    layer.category(1, *HUMOR)
    layer.category(1, *NEWS)
    layer.category(1, "Еда", "eda")
    layer.place(1, slug=HUMOR[1], rank=3, total=120)
    layer.place(1, slug=NEWS[1], rank=51, total=1_234)
    layer.place(1, city="kazan", rank=2, total=12)
    layer.go_live()

    body = client.get("/tg/placed").text
    cats = block(body, "card-cats")

    assert text(cats) == ("Еда · Новости и СМИ № 51 из 1 234 · Юмор и мемы № 3 из 120 · "
                          "Казань № 2 из 12")
    assert 'href="/category/eda"' in cats
    assert f'href="/category/{NEWS[1]}/tg?page=2"' in cats
    assert f'href="/category/{HUMOR[1]}/tg"' in cats
    assert 'href="/city/kazan/tg"' in cats
    # отдельных блоков чипов «Тематики» и «Город» больше нет
    assert '<span class="ds-label">Тематики</span>' not in body
    assert '<span class="ds-label">Город</span>' not in body


def test_city_place_keeps_its_page(layer, client):
    layer.city("kazan", "Казань", "Казани")
    layer.channel(1, "vk", "deep_city", city="Казань", city_slug="kazan", is_local=True)
    layer.place(1, platform="vk", city="kazan", rank=101, total=300)
    layer.go_live()

    cats = block(client.get("/vk/deep_city").text, "card-cats")
    assert 'href="/city/kazan/vk?page=3"' in cats
    assert text(cats) == "Казань № 101 из 300"


def test_plain_channel_has_its_description_in_the_head_and_no_about(layer, client):
    layer.channel(1, "tg", "plain_one", description="Новости района каждый день")
    layer.go_live()

    body = client.get("/tg/plain_one").text

    assert text(block(body, "card-desc")) == "Новости района каждый день"
    assert "О чём блог" not in body


def test_author_blog_quotes_its_description_below_the_head(layer, client):
    author_family(layer, description="Пишу про котиков и немного про себя")
    layer.go_live()

    body = client.get("/tg/kotiki_blog").text

    assert not has(body, "card-desc")
    about = block(body, "card-about")
    assert text(about) == ("О чём блог Пишу про котиков и немного про себя "
                           "Котики Иры автор блога, из описания канала")
    assert body.index("card-about") > body.index('<section class="card')


def test_author_blog_without_description_has_no_about(layer, client):
    author_family(layer, description="  ")
    layer.go_live()
    assert "О чём блог" not in client.get("/tg/kotiki_blog").text


def test_no_strong_panel_without_facts_and_returns(layer, client):
    layer.channel(1, "tg", "nothing_special")
    layer.advertiser(1, 'ООО "РАЗОВЫЙ ЗАКАЗЧИК"', inn="7700000001")
    layer.go_live()

    body = client.get("/tg/nothing_special").text
    assert "Чем выделяется" not in body
    assert not has(body, "card-strong")


def test_order_button_left_the_head_on_every_width(layer, client):
    layer.channel(1, "tg", "listed_one", wowblogger_slug="vykhino-zhulebino-2")
    layer.channel(2, "tg", "other_one")
    layer.fact(1, 1, "views", 8)
    layer.place(1, slug=HUMOR[1], rank=1, total=40, compare=True)
    layer.category(1, *HUMOR)
    layer.go_live()

    body = client.get("/tg/listed_one").text

    assert "order-btn" not in body
    head = block(body, "card")
    assert "Заказать рекламу" not in head
    main = body.split('<aside class="side channel-side">')[0]
    # на телефоне — панель сразу после «Чем выделяется», на компьютере — в колонке
    assert main.count("Заказать рекламу") == 1
    assert main.index("Чем выделяется") < main.index('class="invite-mobile"') \
        < main.index("Кто рекламировался")
    aside = body.split('<aside class="side channel-side">')[1]
    assert aside.count("Заказать рекламу") == 1


def test_advertiser_list_says_how_many_times_it_came_back(layer, client):
    layer.channel(1, "tg", "returns")
    layer.advertiser(1, 'ООО "ЗЮКВАТЕСТ"', rank=1, inn="7700000001", visits=6,
                     last_placed_at=NOW - timedelta(days=3))
    layer.advertiser(1, 'ООО "ГРЫМБОЛЬТ"', rank=2, inn="7700000002", visits=1)
    layer.go_live()

    lines = re.findall(r'<div class="adv-line">(.*?)</div>', client.get("/tg/returns").text,
                       re.S)
    first, second = (text(x) for x in lines)
    assert "· приходил 6 раз · последний пост" in first
    assert "приходил" not in second


# ── 2.3 плитки группами ──────────────────────────────────────────────────────

def groups_of(body: str) -> dict[str, list[tuple[str, str]]]:
    """Группа → [(подпись, значение и подстрочник через пробел)]."""
    out = {}
    for g in re.findall(r'<section class="card-group".*?</section>', body, re.S):
        title = text(re.search(r'<span class="ds-label">(.*?)</span>', g).group(1))
        tiles = []
        for tile in re.findall(r'<div class="card-tile">(.*?)</div>', g, re.S):
            value = re.search(r'<span class="v[^"]*">(.*?)</span>', tile, re.S).group(1)
            label = re.search(r'<span class="l">(.*?)</span>', tile, re.S).group(1)
            sub = re.search(r'<span class="s[^"]*">(.*?)</span>', tile, re.S)
            tiles.append((text(label), text(value) + (" " + text(sub.group(1)) if sub else "")))
        out[title] = tiles
    return out


def test_tiles_stand_in_three_groups_with_short_numbers(layer, client):
    layer.channel(1, "tg", "long_numbers", subscribers=1_234_567, growth_90d=-12.3,
                  views_organic=778_000, posts_30d=15, posts_week=4, coverage_ratio=63.0,
                  ads_30d=3, ad_share_30d=20.0, views_ad=1_700_000, er_percent=None)
    layer.go_live()

    body = client.get("/tg/long_numbers").text

    assert groups_of(body) == {
        "Аудитория": [("Подписчики", "1,2 млн"), ("Изменение за 90 дней", "−12,3%")],
        "Охват": [("Просмотры поста", "778 тыс."), ("Посты в неделю", "4"),
                  ("Коэффициент охвата", "63,0%")],
        "Реклама": [("Рекламные посты", "3 20,0% ленты"),
                    ("Охват рекламного поста", "1,7 млн")],
    }
    assert re.search(r'<span class="v down">−12,3%</span>', body)
    assert "Динамика подписчиков" not in body


def test_eighth_tile_moves_the_groups_under_the_avatar(layer, client):
    """Справа от аватарки помещается семь плиток; с ER их восемь, и группы
    уходят под аватарку на всю ширину блока, плитки не теряются."""
    full = dict(subscribers=1_234_567, growth_90d=-12.3, views_organic=778_000, posts_week=4,
                coverage_ratio=63.0, ads_30d=3, ad_share_30d=20.0, views_ad=1_700_000)
    layer.channel(1, "tg", "seven", er_percent=None, **full)
    layer.channel(2, "tg", "eight", er_percent=4.2, **full)
    layer.go_live(er_covered=2)

    seven, eight = (client.get(f"/tg/{n}").text for n in ("seven", "eight"))
    assert sum(len(t) for t in groups_of(seven).values()) == 7
    assert not has(seven, "card--groups-below")
    assert sum(len(t) for t in groups_of(eight).values()) == 8
    assert has(eight, "card--groups-below")


def test_zero_on_the_screen_drops_the_tile_and_the_caption(layer, client):
    layer.channel(1, "tg", "zeros", ads_30d=0, ad_share_30d=0.0, growth_90d=0.0,
                  views_ad=None, coverage_ratio=0.04)
    layer.channel(2, "tg", "tiny_share", ads_30d=1, ad_share_30d=0.04, views_ad=None)
    layer.go_live()

    zeros = groups_of(client.get("/tg/zeros").text)
    assert "Реклама" not in zeros
    assert [lbl for lbl, _ in zeros["Аудитория"]] == ["Подписчики"]
    assert "Коэффициент охвата" not in [lbl for lbl, _ in zeros["Охват"]]
    tiny = groups_of(client.get("/tg/tiny_share").text)
    assert tiny["Реклама"] == [("Рекламные посты", "1")]


def test_posts_a_month_when_a_week_is_less_than_one(layer, client):
    layer.channel(1, "tg", "rare", posts_30d=2, posts_week=None)
    layer.channel(2, "tg", "silent", posts_30d=0, posts_week=None, ads_30d=0,
                  ad_share_30d=None, views_organic=None, views_ad=None)
    layer.go_live()

    assert ("Посты в месяц", "2") in groups_of(client.get("/tg/rare").text)["Охват"]
    silent = groups_of(client.get("/tg/silent").text)
    assert "Посты в месяц" not in str(silent) and "Посты в неделю" not in str(silent)


def test_empty_group_is_not_set(layer, client):
    layer.channel(1, "tg", "bare", subscribers=500, growth_90d=None, views_organic=None,
                  coverage_ratio=None, er_percent=None, posts_30d=0, ads_30d=0,
                  ad_share_30d=None, views_ad=None)
    layer.go_live()

    body = client.get("/tg/bare").text

    assert list(groups_of(body)) == ["Аудитория"]
    assert re.search(r'<section class="card-group"[^>]*style="flex-grow: 1"', body)


def history(layer, cid, values):
    start = date(2026, 6, 1)
    layer.history(cid, [(start + timedelta(days=14 * i), v) for i, v in enumerate(values)])


def test_spark_under_the_audience_and_not_when_the_line_is_flat(layer, client):
    layer.channel(1, "tg", "growing")
    history(layer, 1, [100_000, 104_000, 110_000, 120_000])
    layer.channel(2, "tg", "flat")
    history(layer, 2, [100_000, 100_500, 101_000, 101_500])     # размах меньше 3 %
    layer.go_live()

    growing = block(client.get("/tg/growing").text, "card-groups")
    audience = re.search(r'<section class="card-group".*?</section>', growing, re.S).group(0)
    assert '<svg class="card-spark"' in audience
    assert "с 1 июня 2026" in text(audience)
    assert "card-spark" not in client.get("/tg/flat").text


# ── 2.4 вывод ────────────────────────────────────────────────────────────────

def strong(body: str) -> str:
    return text(block(body, "card-strong"))


def test_conclusion_words_come_from_the_facts_with_the_landing_once(layer, client):
    layer.channel(1, "tg", "strong_one", views_organic=22_200, posts_30d=12, posts_week=3,
                  ad_share_30d=25.0)
    layer.category(1, *HUMOR)
    layer.place(1, slug=HUMOR[1], rank=4, total=200, compare=True)
    layer.fact(1, 1, "views", 8)
    layer.fact(1, 2, "posts", 9)
    layer.fact(1, 3, "ads", 10)
    layer.go_live()

    assert strong(client.get("/tg/strong_one").text) == (
        "Чем выделяется канал "
        "Обычный пост набирает 22 тыс. просмотров: больше, чем у 8 из 10 каналов подборки "
        "«Юмор и мемы» в Telegram. "
        "Выходит 3 поста в неделю: чаще, чем у 9 из 10 каналов подборки. "
        "Реклама 25,0% ленты: меньше, чем у почти всех каналов подборки.")


def test_posts_a_month_and_no_ads_in_the_conclusion(layer, client):
    layer.city("kazan", "Казань", "Казани")
    layer.channel(1, "vk", "quiet_city", posts_30d=6, posts_week=None, ad_share_30d=0.0,
                  ads_30d=0, city="Казань", city_slug="kazan", is_local=True)
    layer.category(1, *AUTHOR)
    layer.place(1, platform="vk", city="kazan", rank=1, total=40, compare=True)
    layer.fact(1, 1, "ads", 9)
    layer.fact(1, 2, "posts", 7)
    layer.go_live()

    assert strong(client.get("/vk/quiet_city").text) == (
        "Чем выделяется блог "
        "Рекламы в ленте за месяц нет: меньше, чем у 9 из 10 каналов подборки «Казань» "
        "во ВКонтакте. Выходит 6 постов в месяц: чаще, чем у 7 из 10 каналов подборки.")


@pytest.mark.parametrize("platform, where", [("max", "в MAX"), ("yt", "на YouTube")])
def test_landing_is_named_with_its_platform(layer, client, platform, where):
    layer.channel(1, platform, "elsewhere", views_organic=1_000)
    layer.category(1, *HUMOR)
    layer.place(1, platform=platform, slug=HUMOR[1], rank=1, total=40, compare=True)
    layer.fact(1, 1, "views", 7)
    layer.go_live()

    assert f"подборки «Юмор и мемы» {where}." in strong(client.get(f"/{platform}/elsewhere").text)


# ── 2.5 строка возвратов ─────────────────────────────────────────────────────

def returning(layer, cid=1, *, author=True, rows=(), returning_total=None, **kw):
    layer.channel(cid, "tg", f"ret_{cid}", **kw)
    if author:
        layer.category(cid, *AUTHOR)
    n = 0
    for rank, (label, visits, days, extra) in enumerate(rows, start=1):
        layer.advertiser(cid, label, rank=rank, visits=visits,
                         last_placed_at=NOW - timedelta(days=days), **extra)
        n += visits >= 2
    with layer.conn.cursor() as cur:
        cur.execute(f'UPDATE "{layer.schema}".channel SET adv_returning = %s WHERE id = %s',
                    (n if returning_total is None else returning_total, cid))


UL = dict(inn="7700000001", entity_type="ul")
IP = dict(inn=None, ogrn="304500116000157", entity_type="fl")


def test_returns_line_names_up_to_three_companies_with_a_tail(layer, client):
    returning(layer, rows=[
        ('ООО "ГРЫМБОЛЬТ"', 2, 40, UL),
        ('ООО "ЗЮКВАТЕСТ"', 6, 10, UL),
        ("ИП", 3, 5, IP),
        ('ООО "РАЗОВЫЙ"', 1, 1, UL),
    ])
    layer.go_live()

    assert strong(client.get("/tg/ret_1").text) == (
        "Чем выделяется блог Рекламодатели возвращаются в этот блог: ООО «ЗЮКВАТЕСТ» приходил "
        "6 раз, ООО «ГРЫМБОЛЬТ» 2 раза и ещё 1 рекламодатель за полгода")


def test_returns_line_without_a_tail_joins_the_last_with_and(layer, client):
    returning(layer, author=False, rows=[
        ('ООО "ГРЫМБОЛЬТ"', 2, 40, UL),
        ('ООО "ЗЮКВАТЕСТ"', 2, 10, UL),
    ], adv_window_days=90)
    layer.go_live()

    assert strong(client.get("/tg/ret_1").text) == (
        "Чем выделяется канал Рекламодатели возвращаются в этот канал: ООО «ЗЮКВАТЕСТ» "
        "приходил 2 раза и ООО «ГРЫМБОЛЬТ» 2 раза за 90 дней")


def test_returns_line_with_one_company(layer, client):
    returning(layer, rows=[('ООО "ЗЮКВАТЕСТ"', 4, 10, UL)])
    layer.go_live()

    assert strong(client.get("/tg/ret_1").text).endswith(
        "в этот блог: ООО «ЗЮКВАТЕСТ» приходил 4 раза за полгода")


def test_four_returning_companies_show_three_and_a_tail(layer, client):
    returning(layer, rows=[(f'ООО "КОМПАНИЯ {i}"', 2 + i, 10, UL) for i in range(4)]
              + [("ИНН 7700000009", 9, 1, dict(inn="7700000009", entity_type="ul"))])
    layer.go_live()

    line = strong(client.get("/tg/ret_1").text)
    assert line.endswith("ООО «КОМПАНИЯ 3» приходил 5 раз, ООО «КОМПАНИЯ 2» 4 раза, "
                         "ООО «КОМПАНИЯ 1» 3 раза и ещё 2 рекламодателя за полгода")
    assert "ИНН" not in line


def test_no_returns_line_without_a_returning_company(layer, client):
    returning(layer, rows=[("ИП", 5, 3, IP), ("ИНН 7700000009", 4, 3,
                                                dict(inn="7700000009", entity_type="ul")),
                           ('ООО "РАЗОВЫЙ"', 1, 1, UL)])
    layer.go_live()

    body = client.get("/tg/ret_1").text
    assert "возвращаются" not in body
    assert not has(body, "card-strong")


# ── 2.6 лента ────────────────────────────────────────────────────────────────

def feed(layer, n, cid=1, username="feedy"):
    layer.channel(cid, "tg", username, posts_30d=n)
    for i in range(n):
        layer.post(cid, f"p{i:03d}", text=f"Пост номер {i + 1}.", days_ago=i)


def shown_posts(body: str) -> list[int]:
    return [int(n) for n in re.findall(r'<article class="post[^"]*" id="post-(\d+)"', body)]


def test_three_posts_and_no_button(layer, client):
    feed(layer, 3)
    layer.go_live()

    body = client.get("/tg/feedy").text
    assert shown_posts(body) == [1, 2, 3]
    assert "Все публикации за месяц" not in body
    assert client.get("/tg/feedy?posts=2").status_code == 404


def test_more_than_three_posts_open_with_a_form_on_the_fourth(layer, client):
    feed(layer, 25)
    layer.go_live()

    body = client.get("/tg/feedy").text

    assert shown_posts(body) == [1, 2, 3]
    [more] = forms(body, "/tg/feedy")
    assert more["attrs"]["method"] == "get"
    assert more["attrs"]["action"] == "/tg/feedy#post-4"
    assert more["fields"] == {"posts": "2"}
    assert more["buttons"][0]["text"] == "Все публикации за месяц (25)"
    assert 'href="/tg/feedy?posts' not in body


def test_feed_pages_go_by_ten_and_end_where_the_posts_end(layer, client):
    feed(layer, 25)
    layer.go_live()

    second = client.get("/tg/feedy?posts=2")
    assert second.status_code == 200
    assert second.headers.get("x-robots-tag") in ("noindex, follow", "noindex, nofollow")
    assert shown_posts(second.text) == list(range(1, 11))
    [more] = forms(second.text, "/tg/feedy")
    assert more["attrs"]["action"] == "/tg/feedy#post-11"
    assert more["fields"] == {"posts": "3"}
    assert more["buttons"][0]["text"] == "Ещё"

    last = client.get("/tg/feedy?posts=4").text
    assert shown_posts(last) == list(range(1, 26))
    assert forms(last, "/tg/feedy") == []
    assert client.get("/tg/feedy?posts=5").status_code == 404
    first = client.get("/tg/feedy?posts=1", follow_redirects=False)
    assert first.status_code == 301
    assert first.headers["location"] == "/tg/feedy"


def test_four_posts_have_a_second_page(layer, client):
    feed(layer, 4)
    layer.go_live()

    assert shown_posts(client.get("/tg/feedy?posts=2").text) == [1, 2, 3, 4]
    assert client.get("/tg/feedy?posts=3").status_code == 404


@pytest.mark.parametrize("page, back", [(1, "/tg/feedy#feed"), (2, "/tg/feedy?posts=2#post-4"),
                                        (3, "/tg/feedy?posts=3#post-11")])
def test_report_returns_to_the_first_new_post(layer, client, page, back):
    feed(layer, 25)
    layer.go_live()

    body = client.get("/tg/feedy" + (f"?posts={page}" if page > 1 else "")).text
    [report] = forms(body, "/report")
    assert report["fields"]["back"] == back


# ── 2.7 политика ─────────────────────────────────────────────────────────────

def test_privacy_says_returns_are_published(layer, client):
    layer.channel(1, "tg", "example_channel")
    layer.go_live()

    body = client.get("/privacy").text
    assert "сколько раз рекламодатель возвращался в канал" in body
    assert "Редакция от 22 октября 2026 года" in body


# ── дамп без новых колонок и таблиц ──────────────────────────────────────────

def test_card_survives_a_dump_without_the_new_columns_and_tables(layer, client):
    author_family(layer, posts_30d=12, wowblogger_slug="kotiki-iry")
    layer.advertiser(1, 'ООО "ЗЮКВАТЕСТ"', inn="7700000001")
    layer.post(1, "p1")
    layer.drop_card()
    layer.go_live()

    response = client.get("/tg/kotiki_blog")

    assert response.status_code == 200
    body = response.text
    assert "Кто рекламировался" in body and "ЗЮКВАТЕСТ" in body
    head = block(body, "card")
    assert "№" not in head
    assert text(block(head, "card-meta")).endswith("Автор ведёт Telegram, YouTube, ВКонтакте")
    for gone in ("Чем выделяется", "приходил", "Посты в неделю"):
        assert gone not in body, gone
    assert ("Посты в месяц", "12") in groups_of(body)["Охват"]
    tiles = re.findall(r'<span class="v[^"]*">(.*?)</span>', body)
    assert tiles and "—" not in tiles


# ── страница целиком ─────────────────────────────────────────────────────────

def test_full_cards_have_no_none_nan_empty_groups_or_panels(layer, client):
    author_family(layer, description="Пишу про котиков", wowblogger_slug="kotiki-iry",
                  views_ad=1_700_000, growth_90d=-12.3)
    layer.place(1, slug=HUMOR[1], rank=3, total=120, compare=True)
    layer.fact(1, 1, "views", 8)
    layer.advertiser(1, 'ООО "ЗЮКВАТЕСТ"', inn="7700000001", visits=3)
    with layer.conn.cursor() as cur:
        cur.execute(f'UPDATE "{layer.schema}".channel SET adv_returning = 1 WHERE id = 1')
    layer.channel(9, "tg", "plain_one", description="Обычный канал")
    layer.go_live()

    for path in ("/tg/kotiki_blog", "/tg/plain_one", "/vk/kotiki_vk"):
        response = client.get(path)
        assert response.status_code == 200, path
        body = response.text
        visible = text(re.sub(r"<script.*?</script>", "", body, flags=re.S))
        for junk in ("None", "nan", "NaN", "undefined"):
            assert junk not in visible, (path, junk)
        assert not re.search(r'<section class="card-group"[^>]*>\s*<span class="ds-label">'
                             r'[^<]*</span>\s*<div class="card-group-row">\s*</div>', body)
        assert not re.search(r'<section class="panel[^"]*">\s*(<h2>[^<]*</h2>)?\s*</section>',
                             body)
        assert_only_allowed_scripts(body, path)


def test_the_card_template_does_no_arithmetic_over_metrics():
    """Витрина ничего не вычисляет: цифра и сравнение на карточке — колонка слоя
    или функция форматирования. В выражениях шаблона над метриками нет деления,
    суммы и сравнения с порогом."""
    source = TEMPLATE.read_text(encoding="utf-8")
    metrics = ("subscribers", "views_organic", "views_ad", "posts_30d", "ads_30d",
               "ad_share_30d", "growth_90d", "coverage_ratio", "er_percent", "posts_week",
               "family_subscribers", "adv_returning", "visits", "placements_count", "rank",
               "total", "tenths")
    for expr in re.findall(r"{[{%](.*?)[%}]}", source, re.S):
        expr = expr.strip().strip("-")
        if not any(re.search(rf"\b{m}\b", expr) for m in metrics):
            continue
        bare = re.sub(r"'[^']*'|\"[^\"]*\"", "", expr)
        assert not re.search(r"[-+*/%]|<|>|\bsum\b", bare), expr
