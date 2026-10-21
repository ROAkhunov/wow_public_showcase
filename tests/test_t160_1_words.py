"""T-160.1, п. 6.4: слова и числа вывода подборки.

Витрина не считает: сборщик кладёт факты и ключи (`landing_fact`), а здесь
к ним подбираются слова. Проверяется чистая функция на строке факта, без базы:
вариантов фраз два десятка, засевать под каждую слой незачем. Что фраза
доезжает до страницы, проверяет `test_t160_1_block.py`.
"""
from decimal import Decimal

import pytest

from app import texts as tx

NB = "\u00a0"  # неразрывный пробел в разрядах


# ── согласование ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("n, expected", [
    (1, "1 канал"), (2, "2 канала"), (5, "5 каналов"), (11, "11 каналов"),
    (21, "21 канал"), (22, "22 канала"), (152, "152 канала"),
    (1131, f"1{NB}131 канал"),
])
def test_count_agrees_with_the_number(n, expected):
    assert tx.with_count(n, tx.CHANNEL) == expected


@pytest.mark.parametrize("n, expected", [
    (1, "в 1 канале"), (2, "в 2 каналах"), (11, "в 11 каналах"), (21, "в 21 канале"),
])
def test_prepositional_agrees_with_the_number(n, expected):
    assert f"в {tx.with_count(n, tx.IN_CHANNEL)}" == expected


def test_fraction_takes_the_few_form_and_shortened_the_many_form():
    assert tx.agree("9,5", tx.POST) == "поста"
    assert tx.agree(tx.short(1_234_567), tx.SUBSCRIBER) == "подписчиков"
    assert f"{tx.short(1_234_567)} {tx.agree(tx.short(1_234_567), tx.SUBSCRIBER)}" \
        == "1,2 млн подписчиков"
    assert tx.agree(tx.short(12_000), tx.SUBSCRIBER) == "подписчиков"


@pytest.mark.parametrize("n, forms, expected", [
    (1, "LOCAL_TG", "1 местный тг-канал"),
    (3, "LOCAL_TG", "3 местных тг-канала"),
    (5, "LOCAL_TG", "5 местных тг-каналов"),
    (101, "LOCAL_CHANNEL", "101 местный канал"),
    (5, "LOCAL_CHANNEL", "5 местных каналов"),
])
def test_adjective_agrees_together_with_the_noun(n, forms, expected):
    assert tx.with_count(n, getattr(tx, forms)) == expected


# ── числа ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value, expected", [
    (33.0, "33%"), (5.4, "5,4%"), (6.0, "6%"), (9.96, "10%"), (12.5, "13%"),
    (0.05, "0,1%"), (Decimal("41.3"), "41%"),
])
def test_percent_is_whole_from_ten_and_one_digit_below(value, expected):
    assert tx.percent(value) == expected


@pytest.mark.parametrize("value, expected", [
    (1.5, "+1,5%"), (-0.3, "−0,3%"), (0, "0%"), (0.04, "0%"), (-0.04, "0%"),
    (12.46, "+12%"), (-0.25, "−0,3%"), (Decimal("2.40"), "+2,4%"),
])
def test_growth_carries_a_sign_and_a_real_minus(value, expected):
    assert tx.signed_percent(value) == expected


@pytest.mark.parametrize("value, expected", [
    (12, "12"), (Decimal("12.0"), "12"), (9.5, "9,5"), (Decimal("9.50"), "9,5"),
])
def test_posts_median_is_whole_unless_it_has_a_fraction(value, expected):
    assert tx.posts_number(value) == expected


@pytest.mark.parametrize("value, expected", [
    (9_999, f"9{NB}999"), (10_000, "10 тыс."), (12_499, "12 тыс."), (12_500, "13 тыс."),
    (1_234_567, "1,2 млн"), (1_000_000, "1 млн"),
])
def test_short_number_in_slices(value, expected):
    assert tx.short(value) == expected


# ── имя компании ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("label, expected", [
    ('ООО "СЗ "X"', "ООО «СЗ „X“»"),
    ('ООО "ЗЮКВАТЕСТ"', "ООО «ЗЮКВАТЕСТ»"),
    ('АНО "ЖМУРКО, ЧЕМ ШПЫНДРА", АНО "ЖЧШ"', "АНО «ЖМУРКО, ЧЕМ ШПЫНДРА»"),
    ('ООО "КВЯКСА"; ООО "ПЫРЛОНД"', "ООО «КВЯКСА»"),
    ('ООО  "ДЫБРЕ  ЗУКС"', "ООО «ДЫБРЕ ЗУКС»"),
    ('ООО "ХЛЮМБРАТ', "ООО «ХЛЮМБРАТ»"),
    ('ПАО (ФЫРК "ЩЕКВЫЗ")', "ПАО (ФЫРК «ЩЕКВЫЗ»)"),
    # Кавычка на глубине 0 перед буквой или цифрой открывает, пробел перед ней
    # ставится; прочая кавычка на глубине 0 выбрасывается (п. 6.4).
    ('ООО"X"', "ООО «X»"),
    ('ООО X"', "ООО X"),
    ('ООО"ЗЮКВАТЕСТ"', "ООО «ЗЮКВАТЕСТ»"),
    ('ООО"7ЖМЫХ"', "ООО «7ЖМЫХ»"),
    ('ООО ЗЮКВАТЕСТ"', "ООО ЗЮКВАТЕСТ"),
    ('ООО"СЗ "ВЫХРЯПС"', "ООО «СЗ „ВЫХРЯПС“»"),
    # Несколько кавычек подряд — одна; кавычка между буквами на глубине 1 и
    # дальше — вложенная открывающая, если правее есть ещё кавычка (п. 6.4).
    ('ООО ""X"', "ООО «X»"),
    ('ООО "СЗ"X"', "ООО «СЗ „X“»"),
    ('ООО ""ЗЮКВАТЕСТ""', "ООО «ЗЮКВАТЕСТ»"),
    ('ООО "СЗ"ВЫХРЯПС"', "ООО «СЗ „ВЫХРЯПС“»"),
    ('ООО "ГРЫМ"БОЛЬТ', "ООО «ГРЫМ»БОЛЬТ"),
])
def test_company_name_takes_the_first_name_and_proper_quotes(label, expected):
    assert tx.company(label) == expected
    assert '"' not in tx.company(label)


# ── фразы вывода ─────────────────────────────────────────────────────────────

STATS = {"base": "", "companies": 832, "ip_count": 4, "ip_channels": 3}


def fact(kind, direction=None, value=None, base_value=None, band=None, band_n=None,
         variant=0, label=None, **kw):
    return dict(kind=kind, direction=direction, value=value, base_value=base_value,
                band=band, band_n=band_n, variant=variant, label=label, **kw)


PHRASES = [
    # (факт, база, ожидаемая фраза)
    (fact("ads", "above", 33, 10, "x2", variant=0), "",
     "Реклама здесь вдвое плотнее, чем в среднем по всем площадкам: размещения за "
     "полгода были у 33% каналов против 10%."),
    (fact("ads", "above", 33, 10, "x2", variant=1), "",
     "Рекламу здесь берут вдвое чаще, чем по всем площадкам: за полгода она была у 33% "
     "каналов, в среднем у 10%."),
    (fact("ads", "below", 5.4, 9, "notable", variant=0), "tg",
     "Рекламы здесь заметно меньше, чем в среднем по Telegram: размещения за полгода "
     "были у 5,4% каналов против 9%."),
    (fact("ads", "below", 5.4, 9, "notable", variant=1), "tg",
     "Рекламу здесь берут заметно реже: за полгода она была у 5,4% каналов, в среднем "
     "по Telegram у 9%."),
    (fact("views", "above", 1130, 379, "x3", variant=0), "tg",
     f"Посты здесь читают втрое лучше обычного: медианный охват 1{NB}130 против 379 по "
     "Telegram."),
    (fact("views", "above", 1130, 379, "x3", variant=1), "tg",
     f"Охват поста здесь втрое выше, чем по Telegram: медиана 1{NB}130 просмотров "
     "против 379."),
    (fact("views", "below", 250, 400, "x1_5", variant=0), "local:tg",
     "Охват здесь в полтора раза ниже, чем по городским Telegram-каналам: медиана 250 "
     "просмотров на пост против 400."),
    (fact("views", "below", 250, 400, "x1_5", variant=1), "local:tg",
     "Посты здесь читают в полтора раза хуже обычного: медианный охват 250 против 400 "
     "по городским Telegram-каналам."),
    (fact("posts", "above", 21, 5, "xn", 4, variant=0), "vk",
     "Каналы здесь пишут в 4 раза чаще: медиана 21 пост в месяц против 5 по ВКонтакте."),
    (fact("posts", "above", 21, 5, "xn", 4, variant=1), "vk",
     "Публикуют здесь чаще обычного: у типичного канала 21 пост в месяц, в среднем по "
     "ВКонтакте 5."),
    (fact("posts", "below", Decimal("9.5"), 14, "notable", variant=0), "",
     "Пишут здесь заметно реже: медиана 9,5 поста в месяц против 14 по всем площадкам."),
    (fact("posts", "below", Decimal("9.5"), 14, "notable", variant=1), "",
     "Публикуют здесь реже обычного: у типичного канала 9,5 поста в месяц, в среднем по "
     "всем площадкам 14."),
    (fact("posts", "above", 30, 5, "xn", 6, variant=0), "max",
     "Каналы здесь пишут в 6 раз чаще: медиана 30 постов в месяц против 5 по MAX."),
    (fact("growth", "above", 2.4, 0.8, variant=0), "tg",
     "Растут здесь быстрее, чем по Telegram: медианный прирост за 28 дней +2,4% против "
     "+0,8%."),
    (fact("growth", "above", 2.4, 0.8, variant=1), "tg",
     "Подписчиков здесь прибавляют быстрее обычного: медиана за 28 дней +2,4% против "
     "+0,8% по Telegram."),
    (fact("growth", "below", 0.6, 1.5, variant=0), "tg",
     "Растут здесь медленнее, чем по Telegram: медианный прирост за 28 дней +0,6% против "
     "+1,5%."),
    (fact("growth", "below", 0.6, 1.5, variant=1), "tg",
     "Подписчиков здесь прибавляют медленнее обычного: медиана за 28 дней +0,6% против "
     "+1,5% по Telegram."),
    (fact("growth", "above", -0.2, -1.1, variant=0), "tg",
     "Подписчиков здесь теряют меньше, чем по Telegram: медиана за 28 дней −0,2% против "
     "−1,1%."),
    (fact("growth", "above", -0.2, -1.1, variant=1), "tg",
     "Подписчиков здесь теряют меньше, чем по Telegram: медиана за 28 дней −0,2% против "
     "−1,1%."),
    (fact("growth", "below", -1.4, -0.3, variant=1), "tg",
     "Подписчиков здесь теряют больше, чем по Telegram: медиана за 28 дней −1,4% против "
     "−0,3%."),
    (fact("growth", "below", -0.5, 0, variant=0), "local",
     "Здесь подписчиков теряют, а в среднем по городам число подписчиков не меняется: "
     "медиана за 28 дней −0,5% против 0%."),
    (fact("growth", "above", 0.03, -0.6, variant=1), "local",
     "Здесь число подписчиков не меняется, а в среднем по городам подписчиков теряют: "
     "медиана за 28 дней 0% против −0,6%."),
    (fact("growth", "above", 1.2, -0.4, variant=0), "tg",
     "Здесь подписчиков прибавляют, а в среднем по Telegram подписчиков теряют: медиана "
     "за 28 дней +1,2% против −0,4%."),
    (fact("biggest", None, 1_200_000, 41.3, ch_name="Канал big"), "",
     f"Крупнейший канал подборки Канал big: 1{NB}200{NB}000 подписчиков, это 41% "
     "аудитории всего списка."),
    (fact("adv", "leader", 41, label='ООО "ЗЮКВАТЕСТ"', variant=0), "",
     "Чаще других здесь размещается ООО «ЗЮКВАТЕСТ»: 41 канал за полгода."),
    (fact("adv", "leader", 41, label='ООО "ЗЮКВАТЕСТ"', variant=1), "",
     "Главный рекламодатель подборки: ООО «ЗЮКВАТЕСТ», 41 канал за полгода."),
    (fact("adv", "local_leader", 3, label='ООО "ЗЮКВАТЕСТ"', variant=0), "local:tg",
     "Заметнее, чем по городским Telegram-каналам, здесь размещается ООО «ЗЮКВАТЕСТ»: 3 "
     "канала за полгода."),
    (fact("adv", "local_leader", 3, label='ООО "ЗЮКВАТЕСТ"', variant=1), "local:tg",
     "Здесь чаще обычного размещается ООО «ЗЮКВАТЕСТ»: 3 канала за полгода."),
    (fact("adv", "scattered", 41, label='ООО "ЗЮКВАТЕСТ"', variant=0), "",
     "Рекламодателей много, и никто не выделяется: 832 компании за полгода, у самой "
     "частой, ООО «ЗЮКВАТЕСТ», 41 канал."),
    (fact("adv", "scattered", 41, label='ООО "ЗЮКВАТЕСТ"', variant=1), "",
     "Компаний-рекламодателей за полгода 832, самая заметная из них ООО «ЗЮКВАТЕСТ»: 41 "
     "канал."),
    (fact("adv", "scattered", 1, variant=0), "",
     "Рекламодателей много, и никто не выделяется: 832 компании за полгода, каждая в "
     "одном канале."),
    (fact("adv", "scattered", 2, variant=1), "",
     "Компаний-рекламодателей за полгода 832, у каждой один-два канала."),
    (fact("adv", "few", 3, label='ООО "ЗЮКВАТЕСТ"', variant=0), "",
     "Рекламодателей за полгода немного: 832 компании, чаще других ООО «ЗЮКВАТЕСТ», 3 "
     "канала."),
    (fact("adv", "few", 3, label='ООО "ЗЮКВАТЕСТ"', variant=1), "",
     "Рекламодателей за полгода немного: 832 компании, чаще других ООО «ЗЮКВАТЕСТ», 3 "
     "канала."),
    (fact("adv", "few", 1, variant=1), "",
     "Рекламодателей за полгода немного: 832 компании, каждая в одном канале."),
    (fact("adv", "single", 2, label='ООО "ЗЮКВАТЕСТ"', variant=0), "",
     "За полгода здесь рекламировалась одна компания: ООО «ЗЮКВАТЕСТ», 2 канала."),
    (fact("adv", "single", 2, label='ООО "ЗЮКВАТЕСТ"', variant=1), "",
     "За полгода здесь рекламировалась одна компания: ООО «ЗЮКВАТЕСТ», 2 канала."),
    # Компания без имени не называется (решение по умолчанию 38).
    (fact("adv", "single", 3, variant=0), "",
     "За полгода здесь рекламировалась одна компания, в 3 каналах."),
    (fact("adv", "single", 1, variant=1), "",
     "За полгода здесь рекламировалась одна компания, в 1 канале."),
    (fact("adv", "ip_only", variant=0), "",
     "Компании здесь за полгода не рекламировались, были только ИП: 4 в 3 каналах."),
    (fact("adv", "ip_only", variant=1), "",
     "Компании здесь за полгода не рекламировались, были только ИП: 4 в 3 каналах."),
    (fact("adv", "none", variant=0), "",
     "Маркированной рекламы за полгода здесь не нашли."),
    (fact("adv", "none", variant=1), "",
     "Маркированной рекламы за полгода здесь не нашли."),
]


@pytest.mark.parametrize("row, base, expected", PHRASES)
def test_every_phrase_in_both_variants(row, base, expected):
    stats = dict(STATS, base=base)
    assert tx.fact_text(row, stats) == expected


@pytest.mark.parametrize("direction, value, variant, expected", [
    ("scattered", 1, 0, "Рекламодателей много, и никто не выделяется: 832 компании за "
                        "полгода, каждая в одном канале."),
    ("scattered", 2, 0, "Рекламодателей много, и никто не выделяется: 832 компании за "
                        "полгода, у каждой один-два канала."),
    ("scattered", 3, 0, "Рекламодателей много, и никто не выделяется: 832 компании за "
                        "полгода."),
    ("scattered", None, 0, "Рекламодателей много, и никто не выделяется: 832 компании за "
                           "полгода."),
    ("scattered", 1, 1, "Компаний-рекламодателей за полгода 832, каждая в одном канале."),
    ("scattered", 2, 1, "Компаний-рекламодателей за полгода 832, у каждой один-два канала."),
    ("scattered", 7, 1, "Компаний-рекламодателей за полгода 832."),
    ("scattered", None, 1, "Компаний-рекламодателей за полгода 832."),
    ("few", 1, 0, "Рекламодателей за полгода немного: 832 компании, каждая в одном канале."),
    ("few", 2, 1, "Рекламодателей за полгода немного: 832 компании, у каждой один-два "
                  "канала."),
    ("few", 3, 0, "Рекламодателей за полгода немного: 832 компании."),
    ("few", None, 1, "Рекламодателей за полгода немного: 832 компании."),
    ("few", 2.0, 0, "Рекламодателей за полгода немного: 832 компании, у каждой один-два "
                    "канала."),
])
def test_tail_without_a_company_name_follows_the_first_company(direction, value, variant,
                                                               expected):
    """Решение по умолчанию 42: хвост у `scattered` и `few` с `label` NULL —
    при 1 и 2 каналах первой компании, от 3 или без значения хвоста нет."""
    row = fact("adv", direction, value, variant=variant)
    assert tx.fact_text(row, STATS) == expected


def test_companies_agree_in_the_few_phrase():
    stats = dict(STATS, companies=4)
    assert tx.fact_text(fact("adv", "few", 3, label='ООО "ЫЖЬКВА"'), stats) == (
        "Рекламодателей за полгода немного: 4 компании, чаще других ООО «ЫЖЬКВА», 3 канала.")


def test_ip_only_agrees_on_one_channel():
    stats = dict(STATS, ip_count=1, ip_channels=1)
    assert tx.fact_text(fact("adv", "ip_only"), stats).endswith("ИП: 1 в 1 канале.")


@pytest.mark.parametrize("band, band_n, word", [
    ("notable", None, "заметно"), ("x1_5", None, "в полтора раза"), ("x2", None, "вдвое"),
    ("x3", None, "втрое"), ("xn", 4, "в 4 раза"), ("xn", 5, "в 5 раз"),
    ("xn", 21, "в 21 раз"), ("xn", 22, "в 22 раза"),
])
def test_strength_word_follows_the_band(band, band_n, word):
    text = tx.fact_text(fact("ads", "above", 60, 10, band, band_n), STATS)
    assert text.startswith(f"Реклама здесь {word} плотнее"), text


@pytest.mark.parametrize("row, base", [(row, base) for row, base, _ in PHRASES])
def test_float_and_decimal_columns_read_the_same(row, base):
    """`value`, `base_value` и медианы роста в слое `DOUBLE PRECISION`, а
    `posts_median` — `NUMERIC`: одна и та же цифра приезжает то `float`, то
    `Decimal`, и фраза от этого не меняется."""
    stats = dict(STATS, base=base)
    as_float = {k: float(v) if isinstance(v, (int, float, Decimal))
                and not isinstance(v, bool) and k in ("value", "base_value") else v
                for k, v in row.items()}
    as_decimal = {k: Decimal(str(v)) if isinstance(v, (int, float))
                  and k in ("value", "base_value") else v for k, v in row.items()}
    assert tx.fact_text(as_float, stats) == tx.fact_text(as_decimal, stats) \
        == tx.fact_text(row, stats)


def test_contract_empties_give_no_none():
    """Сборщик пишет NULL там, где поля нет: у `biggest` направления, у `adv`
    базы, у `ip_only` и `none` подписи и значения."""
    stats = dict(STATS, base="tg")
    big = fact("biggest", None, 45_000.0, 12.5, ch_name="Канал", ch_platform="tg",
               ch_username_lower="kanal")
    assert tx.fact_text(big, stats).startswith("Крупнейший канал подборки Канал: 45")
    for direction in ("ip_only", "none"):
        text = tx.fact_text(fact("adv", direction, None, None, label=None), stats)
        assert text and "None" not in text
    leader = fact("adv", "leader", 3.0, None, label='ООО "ЫЖЬКВА"')
    assert tx.fact_text(leader, stats) == (
        "Чаще других здесь размещается ООО «ЫЖЬКВА»: 3 канала за полгода.")


def test_unknown_or_near_fact_gives_no_sentence():
    assert tx.fact_text(fact("ads", "near", 10, 10), STATS) == ""
    assert tx.fact_text(fact("mystery", "above", 1, 1), STATS) == ""


def test_biggest_in_the_block_links_the_channel_and_escapes_its_name():
    row = fact("biggest", None, 5_000, 12, ch_name="Кот & <пёс>", ch_platform="tg",
               ch_username_lower="kot")
    html = str(tx.fact_html(row, STATS))
    assert '<a href="/tg/kot">Кот &amp; &lt;пёс&gt;</a>' in html
    assert "<пёс>" not in html


def test_biggest_name_is_trimmed_before_the_colon():
    """Имя с пробелом в конце («Канал ») не даёт пробела перед двоеточием ни во
    фразе, ни в ссылке, ни в description (живая страница 21.10)."""
    stats = dict(STATS, base="tg")
    row = fact("biggest", None, 45_000, 12.5, ch_name="Канал ", ch_platform="tg",
               ch_username_lower="kanal")
    phrase = (f"Крупнейший канал подборки Канал: 45{NB}000 подписчиков, это 13% "
              "аудитории всего списка.")
    assert tx.fact_text(row, stats) == phrase
    assert '<a href="/tg/kanal">Канал</a>: 45' in str(tx.fact_html(row, stats))
    assert tx.first_phrase({"facts": [row], "stats": stats}) == phrase


# ── title длиннее 60 (п. 6.2, решение по умолчанию 39) ───────────────────────

def test_title_after_all_replacements_is_cut_at_a_word_to_sixty():
    """62 знака после «ВК» и без бренда — по последнему пробелу до 60, без
    многоточия и без висящих знаков."""
    name = "Шпындра и хлюмбраты: очень длинная рубрика"
    words = tx.pair_texts("нет-в-словаре-62", name, "vk", 10, "")
    assert words["h1"] == f"Группы ВКонтакте рубрики «{name}»"
    assert len(words["h1"].replace("ВКонтакте", "ВК")) == 62
    # Незакрытой «» не остаётся: закрывающая в счёте 60 (поправка приёмки 21.10).
    assert words["title"] == "Группы ВК рубрики «Шпындра и хлюмбраты: очень длинная»"
    assert len(words["title"]) <= 60
    assert not words["title"].endswith(("…", ",", ":", "·", "—", " "))


def test_title_cut_drops_a_hanging_mark():
    name = "Ыжьква квякса, жмурко — пырлонд дыбре зукс щеквыз фырк"
    words = tx.pair_texts("нет-в-словаре-знак", name, "max", 10, "")
    assert len(words["title"]) <= 60
    assert words["title"][-1] not in ",:·— "


def test_long_category_title_keeps_the_channels_and_groups_form_or_is_cut():
    short = tx.category_texts("Хобби, отдых и развлечения", 4,
                              {"tg": 1, "vk": 1, "max": 1, "yt": 1}, "")
    assert short["title"] == "Хобби, отдых и развлечения: каналы и группы — Fomobase"
    longer = tx.category_texts("Жмурко, шпындра, хлюмбрат и прочие пырлонды", 4,
                               {"tg": 1, "vk": 1, "max": 1, "yt": 1}, "")
    assert len(longer["title"]) <= 60
    assert longer["title"].startswith("Жмурко, шпындра, хлюмбрат и прочие пырлонды: каналы")


# ── разметка крошек (п. 6.7) ─────────────────────────────────────────────────

def test_breadcrumb_markup_skips_a_step_without_an_address():
    """Звено без адреса в карте видно текстом, а в разметку не идёт: Google
    требует `item` у всех, кроме последнего. Позиции подряд."""
    from app.jsonld import breadcrumbs

    mark = breadcrumbs("https://fomobase.ru", [("Все подборки", "/podborki"),
                                               ("18+", None),
                                               ("Telegram-каналы 18+", None)])
    items = mark["itemListElement"]
    assert [(i["position"], i["name"]) for i in items] == [
        (1, "Все подборки"), (2, "Telegram-каналы 18+")]
    assert items[0]["item"] == "https://fomobase.ru/podborki"
    assert "item" not in items[1]


def test_company_name_is_escaped_in_the_block():
    html = str(tx.fact_html(fact("adv", "leader", 5, label='ООО "ЗЮК&БРЫМ"'), STATS))
    assert "ООО «ЗЮК&amp;БРЫМ»" in html


def test_no_sentence_ever_says_level_or_none():
    for row, base, _ in PHRASES:
        text = tx.fact_text(row, dict(STATS, base=base))
        assert "вровень" not in text and "None" not in text and "nan" not in text
        assert "{" not in text and "}" not in text
