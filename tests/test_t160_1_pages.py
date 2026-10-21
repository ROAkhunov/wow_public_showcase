"""T-160.1: свои цифры на подборках — блок «Что в подборке», тексты, крошки.

Шов тот же: засеяли публичный слой — дёрнули адрес. Цифры, срезы, компании и
вывод приезжают из дампа (`landing_*`), витрина подставляет слова и печатает.
Слой засевает `seed_podborki` из conftest: подборки всех пяти типов, у части
строки цифр нет.
"""
import json
import logging
import re
from html.parser import HTMLParser
from urllib.parse import unquote

import pytest

from app.format import date_ru
from conftest import NOW, assert_only_allowed_scripts, seed_podborki

NB = "\u00a0"  # неразрывный пробел в разрядах
BLOG = "авторский-блог"
DATE = date_ru(NOW)


@pytest.fixture
def podborki(layer):
    return seed_podborki(layer).go_live()


def h1(html: str) -> str:
    return re.search(r"<h1>(.*?)</h1>", html, re.S).group(1).strip()


def title(html: str) -> str:
    return re.search(r"<title>(.*?)</title>", html, re.S).group(1).strip()


def description(html: str) -> str:
    return re.search(r'<meta name="description" content="([^"]*)"', html).group(1)


def subtitle(html: str) -> str:
    hero = re.search(r'<div class="hero">(.*?)</div>', html, re.S).group(1)
    return re.search(r"<p>(.*?)</p>", hero, re.S).group(1).strip()


def digest(html: str) -> str:
    """Блок «Что в подборке» вместе со строкой «Как посчитано» под ним."""
    found = re.search(r'<section class="panel digest">.*?<p class="sub digest-how">.*?</p>',
                      html, re.S)
    return found.group(0) if found else ""


def text_of(fragment: str) -> str:
    """Текст куска разметки без тегов, с раскрытыми сущностями."""
    import html as h
    # Пробелы схлопываются только обычные: неразрывный в разрядах числа
    # («1 130») — часть проверки.
    return re.sub(r"[ \t\r\n]+", " ", h.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def lead(html: str) -> str:
    """Абзац вывода текстом. Ссылка внутри фразы снимается без пробела вокруг."""
    found = re.search(r'<p class="digest-lead">(.*?)</p>', html, re.S)
    return text_of(re.sub(r"</?a\b[^>]*>", "", found.group(1))) if found else ""


class _Crumbs(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.inside = False
        self.items: list[list] = []
        self.href = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "nav" and a.get("class") == "breadcrumbs":
            self.inside = True
        elif self.inside and tag == "a":
            self.href = a.get("href")
            self.items.append(["", self.href])

    def handle_endtag(self, tag):
        if tag == "nav":
            self.inside = False
        elif tag == "a":
            self.href = None

    def handle_data(self, data):
        if not self.inside:
            return
        if self.href is not None:
            self.items[-1][0] += data
            return
        for piece in data.split("·"):
            if piece.strip():
                self.items.append([piece, None])


def crumbs(html: str) -> list[tuple[str, str | None]]:
    """Видимые крошки: (текст, адрес без процентного кодирования или None)."""
    p = _Crumbs()
    p.feed(html)
    return [(" ".join(t.split()), unquote(href) if href else None) for t, href in p.items]


def marks(html: str) -> list[dict]:
    return [json.loads(m) for m in
            re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]


def of_type(html: str, kind: str) -> dict | None:
    return next((m for m in marks(html) if m.get("@type") == kind), None)


# ── блок: где он есть и где его нет ──────────────────────────────────────────

FIRST_PAGES = ("/tg", f"/category/{BLOG}", f"/category/{BLOG}/tg", "/city/kazan/tg",
               "/city/kazan", "/max")


@pytest.mark.parametrize("path", FIRST_PAGES)
def test_block_stands_on_the_first_page_of_every_kind(podborki, client, path):
    body = client.get(path).text
    assert "<h2>Что в подборке</h2>" in body, path
    assert digest(body), path
    # Начало списка, перед строкой сортировки.
    assert body.index('class="panel digest"') < body.index('class="bar"'), path


@pytest.mark.parametrize("path", [
    "/",                                   # главную не с чем сравнить
    "/category/18", "/category/18/tg",     # 18+ вне индекса
    "/category/новости-и-сми",             # строки цифр нет
    "/category/новости-и-сми/tg",
    "/category/авторский-блог/max",
    "/city/tbilisi/tg",
    f"/category/{BLOG}/tg?sort=views",     # с сортировкой список уже не подборка
    f"/category/{BLOG}/tg?subs_min=1000",  # с фильтром тоже
    f"/tg?cat={BLOG}",
])
def test_no_block_where_it_does_not_belong(podborki, client, path):
    body = client.get(path).text
    assert "Что в подборке" not in body, path
    assert "digest" not in body, path


def test_no_block_on_the_second_page(podborki, make_client):
    body = make_client(page_size=10).get(f"/category/{BLOG}/tg?page=2").text
    assert "Что в подборке" not in body


def test_lead_is_the_facts_in_rank_order(podborki, client):
    assert lead(client.get(f"/category/{BLOG}/tg").text) == (
        "Реклама здесь вдвое плотнее, чем в среднем по Telegram: размещения за полгода "
        "были у 33% каналов против 10%. "
        f"Охват поста здесь втрое выше, чем по Telegram: медиана 1{NB}130 просмотров "
        "против 379. "
        "Рекламодателей много, и никто не выделяется: 12 компаний за полгода, у самой "
        "частой, ООО «ЗЮКВАТЕСТ», 41 канал.")


def test_biggest_channel_in_the_lead_is_a_link_to_its_card(podborki, client):
    body = client.get("/max").text
    assert '<a href="/max/blog_max_131">Макс 131</a>' in digest(body)
    assert lead(body) == (
        f"Крупнейший канал подборки Макс 131: 45{NB}000 подписчиков, это 13% аудитории "
        "всего списка. Маркированной рекламы за полгода здесь не нашли.")


def test_channel_name_is_trimmed_in_the_lead_description_and_slices(podborki, client,
                                                                   layer):
    """Пробел по краям имени канала не попадает ни во фразу «Крупнейший канал»
    (абзац и description), ни в срез (живая страница 21.10)."""
    with layer.conn.cursor() as cur:
        cur.execute(f'UPDATE "{layer.schema}".channel SET display_name = %s WHERE id = 81',
                    ("Казань 81 ",))
        cur.execute(f'UPDATE "{layer.schema}".channel SET display_name = %s WHERE id = 4',
                    (" Блог 4 ",))
    html = client.get("/city/kazan/tg").text
    phrase = (f"Крупнейший канал подборки Казань 81: 69{NB}190 подписчиков, это 9,4% "
              "аудитории всего списка.")
    assert '<a href="/tg/kazan_tg_81">Казань 81</a>:' in digest(html)
    assert lead(html).startswith(phrase)
    assert description(html).endswith(phrase)
    block = digest(client.get(f"/category/{BLOG}/tg").text)
    assert 'title="Блог 4">Блог 4</a>' in block


def test_ip_only_lead_on_the_category_page(podborki, client):
    assert lead(client.get(f"/category/{BLOG}").text) == (
        "Пишут здесь заметно реже: медиана 9,5 поста в месяц против 14 по всем "
        "площадкам. Компании здесь за полгода не рекламировались, были только ИП: 2 в 2 "
        "каналах.")


def test_city_compares_with_the_city_channels(podborki, client):
    assert lead(client.get("/city/kazan").text) == (
        "Здесь подписчиков теряют, а в среднем по городам число подписчиков не "
        "меняется: медиана за 28 дней −0,5% против 0%.")


# ── срезы ────────────────────────────────────────────────────────────────────

def test_slices_go_in_order_and_an_empty_one_is_not_shown(podborki, client):
    block = digest(client.get(f"/category/{BLOG}/tg").text)
    assert block.index("Быстрее всех растут") < block.index("Самый большой охват")
    assert "Меньше всего рекламы" not in block
    assert "Больше всех прибавили" not in block


def test_growth_slice_rows(podborki, client):
    block = digest(client.get(f"/category/{BLOG}/tg").text)
    col = block.split("Быстрее всех растут", 1)[1].split("</ol>", 1)[0]
    assert re.findall(r'href="(/tg/[^"]+)"', col) == ["/tg/blog_tg_1", "/tg/blog_tg_2",
                                                      "/tg/blog_tg_3"]
    text = text_of(col)
    for piece in ("1 Блог 1 +12% +1" + NB + "470 за 28 дней",
                  "2 Блог 2 +5,4% +32 тыс. за 28 дней",
                  "3 Блог 3 +1,5% +12 за 28 дней"):
        assert piece in text, text
    assert "прирост подписчиков за 28 дней" in block


def test_reach_slice_rows(podborki, client):
    block = digest(client.get(f"/category/{BLOG}/tg").text)
    text = text_of(block.split("Самый большой охват", 1)[1].split("</ol>", 1)[0])
    assert "1 Блог 4 22 тыс. 120 тыс. подписчиков" in text, text
    assert "2 Блог 5 778 тыс. 1,2 млн подписчиков" in text, text
    assert "охват обычного поста" in block


def test_max_shows_who_gained_most_instead_of_reach(podborki, client):
    block = digest(client.get("/max").text)
    assert "Самый большой охват" not in block
    text = text_of(block.split("Больше всех прибавили", 1)[1].split("</ol>", 1)[0])
    assert f"1 Макс 131 +1{NB}200 45 тыс. подписчиков" in text, text
    assert "2 Макс 132 +800 1,2 млн подписчиков" in text, text
    assert "новых подписчиков за 28 дней" in block


def slice_rows(block: str, name: str) -> list:
    col = block.split(name, 1)[1].split("</ol>", 1)[0]
    return [text_of(li) for li in re.findall(r"<li>(.*?)</li>", col, re.S)]


def test_slice_without_subscribers_has_no_note(podborki, client, layer):
    """Канал без числа подписчиков в срезах «охват» и «прибавили» идёт без
    подписи, а не «— подписчиков» (живые страницы 21.10)."""
    with layer.conn.cursor() as cur:
        cur.execute(f'UPDATE "{layer.schema}".channel SET subscribers = NULL '
                    "WHERE id IN (4, 132)")
    reach = digest(client.get(f"/category/{BLOG}/tg").text)
    assert slice_rows(reach, "Самый большой охват") == [
        "1 Блог 4 22 тыс.", "2 Блог 5 778 тыс. 1,2 млн подписчиков"]
    gained = digest(client.get("/max").text)
    assert slice_rows(gained, "Больше всех прибавили") == [
        f"1 Макс 131 +1{NB}200 45 тыс. подписчиков", "2 Макс 132 +800"]


def test_clean_slice_values(podborki, client, layer):
    with layer.conn.cursor() as cur:
        cur.execute(f'UPDATE "{layer.schema}".channel SET ad_share_30d = 5.4, posts_30d = 1 '
                    "WHERE id = 6")
        cur.execute(f'UPDATE "{layer.schema}".channel SET ad_share_30d = NULL, '
                    "posts_30d = 22, views_organic = 307000 WHERE id = 7")
    layer.landing_slice("clean", [7, 6], platform="tg", slug=BLOG)
    block = digest(client.get(f"/category/{BLOG}/tg").text)
    text = text_of(block.split("Меньше всего рекламы", 1)[1].split("</ol>", 1)[0])
    assert "1 Блог 7 без рекламы 22 поста, охват 307 тыс." in text, text
    assert f"2 Блог 6 реклама 5,4% 1 пост, охват 22 тыс." in text, text
    assert "доля рекламных постов за 30 дней" in block
    max_block = text_of(digest(client.get("/max").text))
    assert "без рекламы 16 постов" in max_block and "16 постов, охват" not in max_block


def test_no_slice_row_without_slices(podborki, client):
    for path in (f"/category/{BLOG}", "/city/kazan/tg", "/tg"):
        assert "digest-cols" not in client.get(path).text, path


# ── компании и ИП ────────────────────────────────────────────────────────────

def test_companies_are_chips_without_links_with_the_ip_tail(podborki, client):
    block = digest(client.get(f"/category/{BLOG}/tg").text)
    adv = block.split("Кто рекламировался за полгода", 1)[1]
    assert "компании по маркировке рекламы (erid) и число их каналов" in adv
    chips = [text_of(c) for c in re.findall(r'<span class="chip">(.*?)</span>', adv, re.S)]
    assert chips == ["ООО «ЗЮКВАТЕСТ» · 41", "АО «СЗ „ВЫХРЯПС“» · 7"]
    assert "<a " not in adv.split("</section>", 1)[0]
    assert "и ещё 3 ИП в 2 каналах" in text_of(adv)


def test_no_company_row_when_there_are_no_companies(podborki, client):
    for path in ("/max", f"/category/{BLOG}"):
        assert "Кто рекламировался" not in client.get(path).text, path


def test_no_ip_tail_without_ip(podborki, client):
    block = digest(client.get("/city/kazan/tg").text)
    assert "ООО «ГРЫМБОЛЬТ» · 3" in text_of(block)
    assert "ИП" not in text_of(block)


# ── «Как посчитано» ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("path, base", [
    (f"/category/{BLOG}/tg", "весь Telegram"),
    ("/tg", "все площадки"),
    ("/city/kazan/tg", "местные Telegram-каналы всех городов"),
    ("/city/kazan", "местные каналы всех городов"),
])
def test_how_it_was_counted_line(podborki, client, path, base):
    how = re.search(r'<p class="sub digest-how">(.*?)</p>', client.get(path).text, re.S)
    assert text_of(how.group(1)) == (
        f"База сравнения: {base}. Реклама по маркировке erid за 180 дней, охват и посты "
        f"за 30 дней, рост подписчиков за 28 дней. Данные на {DATE}.")


# ── схема без таблиц T-160.1 ─────────────────────────────────────────────────

def test_without_landing_tables_the_page_is_as_before_and_warns_once(layer, client, caplog):
    seed_podborki(layer).drop_landing()
    layer.go_live()
    caplog.set_level(logging.WARNING, logger="showcase")
    for _ in range(2):
        answer = client.get(f"/category/{BLOG}/tg")
        assert answer.status_code == 200
        assert "Что в подборке" not in answer.text
        assert '/tg/blog_tg_1"' in answer.text
    assert client.get("/tg").status_code == 200
    warned = [r for r in caplog.records if "landing" in r.getMessage()]
    assert len(warned) == 1, [r.getMessage() for r in warned]


def test_section_note_is_gone_everywhere(podborki, client):
    for path in ("/", *FIRST_PAGES, "/category/новости-и-сми", "/city/leninogorsk",
                 "/podborki"):
        body = client.get(path).text
        assert "section-note" not in body, path
        assert "В подборке " not in body, path
        assert "вровень" not in body, path
        assert "None" not in body, path


def test_block_keeps_the_no_client_code_rule(podborki, client):
    for path in FIRST_PAGES:
        assert_only_allowed_scripts(client.get(path).text, path)


# ── тексты: H1, title, подзаголовок, description ─────────────────────────────

TEXTS = [
    ("/tg", "Telegram-каналы",
     "Каталог Telegram-каналов с охватами и рекламой — Fomobase",
     "В базе 80 тг-каналов, список по числу подписчиков",
     "80 Telegram-каналов с охватом поста, долей рекламы и рекламодателями по "
     f"маркировке. Без регистрации, данные на {DATE}."),
    ("/vk", "Группы ВКонтакте",
     "Каталог групп ВКонтакте с охватами и рекламой — Fomobase",
     "В базе 8 сообществ ВК, список по числу подписчиков",
     "8 групп ВКонтакте с охватом поста, долей рекламы и рекламодателями по "
     f"маркировке. Без регистрации, данные на {DATE}."),
    ("/max", "Каналы MAX",
     "Каталог каналов MAX: подписчики, посты и реклама — Fomobase",
     "В базе 12 каналов в Максе, список по числу подписчиков",
     "12 каналов MAX с частотой постов, долей рекламы и рекламодателями по "
     f"маркировке. Без регистрации, данные на {DATE}."),
    (f"/category/{BLOG}", "Авторский блог: каналы в Telegram, ВКонтакте и MAX",
     "Авторский блог: каналы в Telegram, ВК и MAX — Fomobase",
     "38 каналов на 3 площадках, больше всего в Telegram: 25",
     "38 каналов рубрики «Авторский блог»: Telegram 25, ВКонтакте 3, MAX 10. Пишут "
     "здесь заметно реже: медиана 9,5 поста в месяц против 14 по всем площадкам."),
    ("/category/новости-и-сми", "Новости и СМИ: каналы в Telegram",
     "Новости и СМИ: каналы в Telegram — Fomobase",
     "12 каналов, все в Telegram",
     "12 каналов рубрики «Новости и СМИ»: Telegram 12."),
    (f"/category/{BLOG}/tg", "Telegram-каналы блогеров",
     "Telegram-каналы блогеров — Fomobase",
     "25 тг-каналов рубрики «Авторский блог», по числу подписчиков",
     "25 Telegram-каналов рубрики «Авторский блог». Реклама здесь вдвое плотнее, чем в "
     "среднем по Telegram: размещения за полгода были у 33% каналов против 10%."),
    (f"/category/{BLOG}/max", "Каналы блогеров в MAX",
     "Каналы блогеров в MAX — Fomobase",
     "10 каналов в Максе рубрики «Авторский блог», по числу подписчиков",
     "10 каналов MAX рубрики «Авторский блог»."),
    ("/category/новости-и-сми/tg", "Новостные Telegram-каналы",
     "Новостные Telegram-каналы — Fomobase",
     "12 тг-каналов рубрики «Новости и СМИ», по числу подписчиков",
     "12 Telegram-каналов рубрики «Новости и СМИ»."),
    ("/city/kazan/tg", "Telegram-каналы Казани", "Telegram-каналы Казани — Fomobase",
     "12 местных тг-каналов, по числу подписчиков",
     f"12 местных Telegram-каналов Казани. Крупнейший канал подборки Казань 81: "
     f"69{NB}190 подписчиков, это 9,4% аудитории всего списка."),
    ("/city/tbilisi/tg", "Telegram-каналы Тбилиси", "Telegram-каналы Тбилиси — Fomobase",
     "10 местных тг-каналов, по числу подписчиков",
     "10 местных Telegram-каналов Тбилиси."),
    ("/city/kazan", "Каналы и группы Казани", "Каналы и группы Казани — Fomobase",
     "15 местных каналов: 12 в Telegram, 3 группы ВКонтакте",
     "Местные каналы Казани в одном списке: 12 в Telegram, 3 группы ВКонтакте. Здесь "
     "подписчиков теряют, а в среднем по городам число подписчиков не меняется: медиана "
     "за 28 дней −0,5% против 0%."),
    ("/city/leninogorsk", "Каналы и группы Лениногорска",
     "Каналы и группы Лениногорска — Fomobase",
     "13 местных каналов: 9 в Telegram, 2 группы ВКонтакте, 2 в MAX",
     "Местные каналы Лениногорска в одном списке: 9 в Telegram, 2 группы ВКонтакте, "
     "2 канала MAX."),
]


@pytest.mark.parametrize("path, head, name, line, desc", TEXTS)
def test_texts_of_every_kind(podborki, client, path, head, name, line, desc):
    html = client.get(path).text
    assert h1(html) == head
    assert title(html) == name
    assert subtitle(html) == line
    assert description(html) == desc
    # Ни числа каналов, ни «топ» в title (решение по умолчанию 25).
    assert not re.search(r"\d", name.replace("Fomobase", "")), name
    assert len(name) <= 60, name


@pytest.mark.parametrize("path, line", [
    (f"/tg?cat={BLOG}", "В базе 80 тг-каналов, список по числу подписчиков"),
    ("/tg?subs_min=150000", "В базе 80 тг-каналов, список по числу подписчиков"),
    (f"/category/{BLOG}/tg?subs_min=190000",
     "25 тг-каналов рубрики «Авторский блог», по числу подписчиков"),
    ("/city/kazan/tg?subs_min=69500", "12 местных тг-каналов, по числу подписчиков"),
    ("/city/kazan?cat=x", "15 местных каналов: 12 в Telegram, 3 группы ВКонтакте"),
])
def test_filtered_page_keeps_the_count_of_the_whole_collection(podborki, client, path, line):
    """С фильтром или `?cat=` число в подзаголовке — каналы подборки без
    фильтра, как на первой странице (решение по умолчанию 41)."""
    answer = client.get(path)
    assert answer.status_code == 200
    assert subtitle(answer.text) == line


def test_without_landing_tables_description_is_one_sentence(layer, client):
    """DoD «SC, тексты»: без таблиц `landing_*` description из одного первого
    предложения, у каждого типа подборки."""
    seed_podborki(layer).drop_landing()
    layer.go_live()
    expected = {
        f"/category/{BLOG}": "38 каналов рубрики «Авторский блог»: Telegram 25, "
                             "ВКонтакте 3, MAX 10.",
        f"/category/{BLOG}/tg": "25 Telegram-каналов рубрики «Авторский блог».",
        "/city/kazan/tg": "12 местных Telegram-каналов Казани.",
        "/city/kazan": "Местные каналы Казани в одном списке: 12 в Telegram, "
                       "3 группы ВКонтакте.",
    }
    for path, desc in expected.items():
        got = description(client.get(path).text)
        assert got == desc, (path, got)
        assert got.count(". ") == 0, (path, got)


def test_open_graph_title_follows_the_title(podborki, client):
    html = client.get(f"/category/{BLOG}/tg").text
    og = re.search(r'<meta property="og:title" content="([^"]*)"', html).group(1)
    assert og == title(html)


def test_second_page_title_says_so(podborki, make_client):
    html = make_client(page_size=10).get(f"/category/{BLOG}/tg?page=2").text
    assert title(html) == "Telegram-каналы блогеров, страница 2 — Fomobase"
    html = make_client(page_size=10).get("/tg?page=2").text
    assert title(html) == "Telegram-каналы, страница 2 — Fomobase"


def test_no_platform_spelling_lists_and_no_telegramm(podborki, client):
    for path in FIRST_PAGES:
        body = client.get(path).text.lower()
        assert "телеграмм" not in body, path
        assert "тг, телеграм" not in body, path


def test_long_category_title_falls_back_to_channels_and_groups(layer, client):
    slug, name = "хобби-отдых-и-развлечения", "Хобби, отдых и развлечения"
    for i, platform in enumerate(("tg", "vk", "max", "yt"), start=1):
        layer.channel(i, platform, f"hobby_{platform}")
        layer.category(i, name, slug)
        layer.section(platform, slug, name=name, channels=1)
    layer.section("", slug, name=name, channels=4)
    layer.go_live()
    html = client.get(f"/category/{slug}").text
    assert h1(html) == f"{name}: каналы в Telegram, ВКонтакте, MAX и YouTube"
    assert title(html) == f"{name}: каналы и группы — Fomobase"


def test_unknown_topic_gets_the_fallback_heading_and_one_warning(layer, make_client, caplog):
    slug, name = "неведомое-и-очень-длинное", "Неведомое и очень длинное название рубрики"
    for i in range(1, 11):
        layer.channel(i, "vk", f"unknown_{i}")
        layer.category(i, name, slug)
    layer.section("", slug, name=name, channels=10)
    layer.section("vk", slug, name=name, channels=10)
    layer.go_live()
    caplog.set_level(logging.WARNING, logger="showcase")
    client = make_client()
    for _ in range(2):
        html = client.get(f"/category/{slug}/vk").text
    assert h1(html) == f"Группы ВКонтакте рубрики «{name}»"
    # С «ВК» вместо «ВКонтакте» и без бренда всё ещё 62 знака: по последнему
    # пробелу до 60 вместе с закрывающей «», без многоточия (решение 39).
    assert len(f"Группы ВК рубрики «{name}»") == 62
    assert title(html) == "Группы ВК рубрики «Неведомое и очень длинное название»"
    warned = [r for r in caplog.records if slug in r.getMessage()]
    assert len(warned) == 1, [r.getMessage() for r in caplog.records]


def test_merged_duplicate_topics_have_the_heading_of_the_main(layer, client):
    """Дубли склейки в словаре с формой основной (п. 6.3): в окне раскатки
    витрина раньше сборщика, и подборка дубля ещё живёт на старом дампе."""
    for i in range(1, 11):
        layer.channel(i, "tg", f"it_{i}")
        layer.category(i, "Сфера IT", "сфера-it")
    layer.section("", "сфера-it", name="Сфера IT", channels=10)
    layer.section("tg", "сфера-it", name="Сфера IT", channels=10)
    layer.go_live()
    assert h1(client.get("/category/сфера-it/tg").text) == \
        "Telegram-каналы про IT и программирование"


# ── крошки ───────────────────────────────────────────────────────────────────

ALL = ("Все подборки", "/podborki")


@pytest.mark.parametrize("path, trail", [
    ("/max", [ALL, ("Каналы MAX", None)]),
    (f"/category/{BLOG}", [ALL, ("Авторский блог", None)]),
    (f"/category/{BLOG}/tg", [ALL, ("Авторский блог", f"/category/{BLOG}"),
                              ("Telegram-каналы блогеров", None)]),
    ("/city/kazan", [ALL, ("Казань", None)]),
    ("/city/kazan/tg", [ALL, ("Казань", "/city/kazan"), ("Telegram-каналы Казани", None)]),
    # Общей страницы Тбилиси в карте нет: звена города нет.
    ("/city/tbilisi/tg", [ALL, ("Telegram-каналы Тбилиси", None)]),
    # Тематики 18+ в карте нет: звено без ссылки.
    ("/category/18/tg", [ALL, ("18+", None), ("Telegram-каналы 18+", None)]),
])
def test_breadcrumbs_visible_and_for_the_robot(podborki, client, path, trail):
    html = client.get(path).text
    got = crumbs(html)
    assert got == trail, got
    # Видимые крошки над H1.
    assert html.index('class="breadcrumbs"') < html.index("<h1>")
    mark = of_type(html, "BreadcrumbList")
    assert mark, "нет BreadcrumbList"
    items = mark["itemListElement"]
    # Звено без адреса в карте видно текстом, а в разметку не идёт; позиции
    # подряд (Google требует `item` у всех, кроме последнего).
    marked = [step for i, step in enumerate(trail) if step[1] or i == len(trail) - 1]
    assert [(i["position"], i["name"]) for i in items] == [
        (n, t) for n, (t, _) in enumerate(marked, start=1)]
    for item, (_, href) in zip(items, marked):
        if href:
            assert unquote(item["item"]) == "https://fomobase.ru" + href
        else:
            assert "item" not in item
    # Список каналов размечен как раньше.
    assert of_type(html, "ItemList")


def test_adult_pair_has_two_steps_in_the_markup(podborki, client):
    items = of_type(client.get("/category/18/tg").text, "BreadcrumbList")["itemListElement"]
    assert [(i["position"], i["name"]) for i in items] == [
        (1, "Все подборки"), (2, "Telegram-каналы 18+")]


@pytest.fixture
def ufa(layer):
    """Уфа: имя из трёх букв, общая страница и пара tg в карте."""
    layer.city("ufa", "Уфа", "Уфы")
    for i in range(1, 13):
        layer.channel(i, "tg", f"ufa_tg_{i}", city="Уфа", city_slug="ufa", is_local=True)
    for i in range(13, 16):
        layer.channel(i, "vk", f"ufa_vk_{i}", city="Уфа", city_slug="ufa", is_local=True)
    layer.section("", "", channels=15)
    layer.section("tg", "", channels=12)
    layer.section("vk", "", channels=3)
    layer.city_section("tg", "ufa", channels=12)
    layer.city_section("vk", "ufa", channels=3)
    return layer.go_live()


def test_short_city_name_gets_the_town_mark(ufa, client):
    """Звено короче четырёх знаков Яндекс выбрасывает: «г. Уфа» (решение 40)."""
    html = client.get("/city/ufa/tg").text
    assert crumbs(html) == [ALL, ("г. Уфа", "/city/ufa"), ("Telegram-каналы Уфы", None)]
    names = [i["name"] for i in of_type(html, "BreadcrumbList")["itemListElement"]]
    assert names == ["Все подборки", "г. Уфа", "Telegram-каналы Уфы"]
    general = client.get("/city/ufa").text
    assert crumbs(general) == [ALL, ("г. Уфа", None)]
    # H1 и тексты страницы города не трогаются.
    assert h1(general) == "Каналы и группы Уфы"


def test_breadcrumbs_come_from_the_map_cached_per_schema(podborki, client, layer):
    """Крошки строятся из карты разделов на схему: после первого ответа выборки
    `section` и `city_section` ради крошек не повторяются. Проверка через
    данные: строки, на которых держится звено, убраны после первого ответа, а
    звено осталось."""
    client.get(f"/category/{BLOG}/tg")
    client.get("/city/kazan/tg")
    with layer.conn.cursor() as cur:
        cur.execute(f'DELETE FROM "{layer.schema}".section '
                    "WHERE platform = '' AND category_slug = %s", (BLOG,))
        cur.execute(f'DELETE FROM "{layer.schema}".city_section '
                    "WHERE platform = 'vk' AND city_slug = 'kazan'")
    assert crumbs(client.get(f"/category/{BLOG}/tg").text)[1] == (
        "Авторский блог", f"/category/{BLOG}")
    assert crumbs(client.get("/city/kazan/tg").text)[1] == ("Казань", "/city/kazan")


def test_new_schema_gets_a_new_map(podborki, client, layer):
    """Карта на схему: новая сборка — новая карта."""
    assert ("Казань", "/city/kazan") in crumbs(client.get("/city/kazan/tg").text)
    with layer.conn.cursor() as cur:
        cur.execute(f'ALTER SCHEMA "{layer.schema}" RENAME TO dump_t61_test_2')
        cur.execute("UPDATE build_meta SET schema_name = 'dump_t61_test_2' WHERE is_live")
        cur.execute('DELETE FROM "dump_t61_test_2".city_section '
                    "WHERE platform = 'vk' AND city_slug = 'kazan'")
    try:
        assert crumbs(client.get("/city/kazan/tg").text) == [
            ALL, ("Telegram-каналы Казани", None)]
    finally:
        with layer.conn.cursor() as cur:
            cur.execute(f'ALTER SCHEMA dump_t61_test_2 RENAME TO "{layer.schema}"')
            cur.execute("UPDATE build_meta SET schema_name = %s WHERE is_live",
                        (layer.schema,))


def test_breadcrumb_links_lead_only_into_the_sections_map(podborki, client):
    xml = client.get("/sitemap-sections.xml").text
    mapped = {unquote(u.split("fomobase.ru")[-1])
              for u in re.findall(r"<loc>(.*?)</loc>", xml)}
    for path in FIRST_PAGES + ("/city/tbilisi/tg", "/category/18/tg"):
        for _, href in crumbs(client.get(path).text):
            if href:
                assert href in mapped, (path, href)


def test_root_has_no_breadcrumbs(podborki, client):
    html = client.get("/").text
    assert 'class="breadcrumbs"' not in html
    assert of_type(html, "BreadcrumbList") is None
