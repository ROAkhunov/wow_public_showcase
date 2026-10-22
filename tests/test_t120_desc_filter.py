"""T-120: описание канала не продаёт рекламу мимо нас.

Описание стояло в шапке выше метрик и любой нашей кнопки, и у 54% телеграм-каналов
с кнопкой в нём лежал контакт «по рекламе @…», у 39% адрес биржи-конкурента.
Закупщик видел «купить рекламу» и адрес раньше нашего выхода.

Фильтр `strip_ad_contacts` вырезает подпись контакта и сам контакт по правилу
«маркер + токен контакта» (прототип C из замера 22.09, остаток 1,1%). Абзац
описания показывается по результату фильтра, а не по оригиналу. Случаи ниже —
дословно из замера.

С T-124 описание вернулось в шапку, под подпись канала: причину ухода вниз
снял фильтр, а не место. Свёртка и порог длины — в `test_t124_desc_in_head`.
"""
import re

import pytest

from app.format import strip_ad_contacts
from conftest import assert_only_allowed_scripts

pytestmark = pytest.mark.integration


# ── фильтр ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("before, after", [
    # адрес биржи-конкурента: сам себе и маркер, и контакт
    ("3d модели stl для 3д принтера\nКупить рекламу https://telega.in/?r=w4EhDFMLLNTV",
     "3d модели stl для 3д принтера"),
    ("Купить рекламу https://telega.io/c/a", ""),
    # эмодзи между маркером и контактом не рвёт подпись; служебные слова уходят назад
    ("Вопросы по рекламе 👉 @mgrace_pr", ""),
    ("Реклама: @promo Мы пишем о котиках", "Мы пишем о котиках"),
    # перенос строки допустим, если до него после маркера только двоеточие
    ("Реклама:\n@promo", ""),
    # висящая точка за контактом снимается (правка 5)
    ("Связь с нами — @promo. Канал о кино", "Канал о кино"),
    # цепочка контактов через «/», запятую, «или» (правка 3)
    ("Реклама: @aaa / @bbb, @ccc или @ddd", ""),
    # реестр РКН контактом не считается
    ("Купить рекламу: https://telega.in/c/a https://gosuslugi.ru/snet/1",
     "https://gosuslugi.ru/snet/1"),
    # назад расширяемся только по служебным словам
    ("Апогей идиотии Связь @xxx", "Апогей идиотии"),
    # все вхождения, не первое; переносы остаются, их схлопнет `clip`
    ("Про кино. Реклама: @one\nСотрудничество: @two\nСмотрим вместе", "Про кино.\n\nСмотрим вместе"),
])
def test_ad_contact_is_cut(before, after):
    assert strip_ad_contacts(before) == after


@pytest.mark.parametrize("text", [
    # конец фразы между маркером и контактом — стоп
    "Реклама в канале не размещается. Подпишись @promo",
    # перенос со словами после маркера — стоп
    "Реклама не размещается\nПодпишись @promo",
    # ссылка на реестр РКН
    "Страница включена в перечень РКН https://knd.gov.ru/license?id=1",
    "Включена РКН в перечень персональных страниц https://clck.ru/abc",
    # исключения из маркеров: услуга и должность
    "Прайс на услуги https://site.ru/",
    "Менеджер по продажам @promo",
    # контакт без маркера остаётся
    "Наш сайт site.ru",
    "Подпишись @promo и заходи на t.me/promo",
    # маркер без контакта в окне — ничего не трогать (правка 4)
    "Реклама на канале не продаётся, только авторские материалы",
    # «предложени*» не маркер (правка 1)
    "Принимаем предложения от местного бизнеса мояноваярига.рф",
])
def test_plain_text_is_kept(text):
    assert strip_ad_contacts(text) == text


@pytest.mark.parametrize("text", [None, ""])
def test_empty_gives_empty_string(text):
    assert strip_ad_contacts(text) == ""


def test_filter_is_pure():
    text = "Реклама: @promo Мы пишем о котиках"
    assert strip_ad_contacts(text) == strip_ad_contacts(text)
    assert text == "Реклама: @promo Мы пишем о котиках"


# ── страница ─────────────────────────────────────────────────────────
#
# T-146: описание обычного канала стоит в первом блоке под строками шапки
# (`p.card-desc`, три строки), у авторского блога — цитатой «О чём блог» ниже
# первого блока. Соседей полными блоками на карточке больше нет, их описания на
# ней не выводятся. Фильтр контактов тот же в обоих местах.

HEAD = re.compile(r'<section class="card(?: [^"]*)?" id="ch-\d+">(.*?)\n</section>', re.S)
META = '<div class="card-meta">'
DESC = '<p class="card-desc">'
ABOUT = '<section class="card-about">'


def head_of(body: str) -> str:
    found = HEAD.search(body)
    assert found, "на странице нет первого блока карточки"
    return found.group(1)


def test_description_is_shown_without_the_ad_contact(layer, client):
    layer.channel(1, "tg", "kittens", description="Про котиков\nРеклама: @manager")
    layer.go_live()
    body = client.get("/tg/kittens").text
    assert_only_allowed_scripts(body, "/tg/kittens")
    assert "Про котиков" in body
    assert "@manager" not in body


def test_description_stands_in_the_head_under_the_meta_and_topics(layer, client):
    """T-124 вернула описание в шапку, T-146 оставила его там: под подписью и
    строкой тематик, над плитками, одной копией."""
    layer.channel(1, "tg", "kittens",
                  description="Про котиков и их повадки каждый день\nРеклама: @manager")
    layer.category(1, "Животные", "zhivotnye")
    layer.go_live()
    body = client.get("/tg/kittens").text
    head = head_of(body)
    assert DESC in head, "описания в первом блоке нет"
    assert head.index(META) < head.index('class="card-cats"') < head.index(DESC)
    assert head.index(DESC) < head.index('class="card-groups"'), "описание ушло под плитки"
    assert body.count("Про котиков и их повадки") == 1, "вторая копия описания"


def test_description_stays_in_the_head_when_there_are_no_topics(layer, client):
    layer.channel(1, "tg", "kittens", description="Про котиков и их повадки каждый день")
    layer.go_live()
    head = head_of(client.get("/tg/kittens").text)
    assert 'class="card-cats"' not in head
    assert head.index(META) < head.index(DESC) < head.index('class="card-groups"')


def test_emptied_description_leaves_no_paragraph(layer, client):
    """Опустевшее после фильтра описание не даёт ни абзаца, ни «О чём блог»."""
    layer.channel(1, "tg", "kittens", description="Реклама: @promo")
    layer.category(1, "Авторский блог", "авторский-блог")
    layer.channel(2, "tg", "puppies", description="Реклама: @promo2")
    layer.go_live()
    for path in ("/tg/kittens", "/tg/puppies"):
        body = client.get(path).text
        assert "@promo" not in body
        assert DESC not in body
        assert ABOUT not in body


def test_missing_description_leaves_no_paragraph(layer, client):
    layer.channel(1, "tg", "kittens", description=None)
    layer.go_live()
    head = head_of(client.get("/tg/kittens").text)
    assert DESC not in head, "у канала без описания в шапке пустая строка"


def test_author_blog_description_is_filtered_in_the_about_block(layer, client):
    """У авторского блога описание уходит из шапки в «О чём блог» — тем же
    фильтром. Описание соседа на карточке не выводится вовсе (T-146)."""
    layer.channel(1, "tg", "main_channel", blogger_id=7, blogger_has_siblings=True,
                  description="Про котиков и их повадки каждый день\nПо всем вопросам: @own_manager")
    layer.category(1, "Авторский блог", "авторский-блог")
    layer.channel(2, "vk", "vk_page", blogger_id=7, blogger_has_siblings=True,
                  description="Про собак и их повадки каждый день")
    layer.sibling(1, 2)
    layer.sibling(2, 1)
    layer.go_live()
    body = client.get("/tg/main_channel").text
    assert DESC not in head_of(body)
    about = body[body.index(ABOUT):]
    assert "Про котиков и их повадки каждый день" in about
    assert "@own_manager" not in body
    assert "Про собак" not in body


# ── стиль ────────────────────────────────────────────────────────────────────

@pytest.fixture
def css(client):
    body = client.get("/assets/components.css")
    assert body.status_code == 200
    return re.sub(r"/\*.*?\*/", " ", body.text, flags=re.S)


def test_description_no_longer_carries_the_separator_line(css):
    """T-124: отбивки T-120 сняты — описание теперь часть шапки, а не хвост.

    `max-width: 62ch` тоже снят: в колонке шапки он обрезал бы свёрнутую
    строку посреди белого места.
    """
    rule = ""
    for selector, decls in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        if ".desc" in [one.strip() for one in selector.split(",")]:
            rule += decls + ";"
    assert rule, "правила `.desc` нет"
    assert "border-top" not in rule
    assert "max-width" not in rule
