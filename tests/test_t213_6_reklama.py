"""T-213.6: страница `/reklama-v-telegram`, доля рекламы по неделям.

Цифры считает коллектор и кладёт в слой (`ad_share_week`, `ad_share_rules`),
здесь проверяется только то, что отдаёт HTTP. Данные синтетические.
"""
from __future__ import annotations

import re
from datetime import date

import pytest

from app.sitemap import open_paths
from conftest import assert_only_allowed_scripts

PAGE = "/reklama-v-telegram"
NB = "\u00a0"
W0, W1, W2 = date(2026, 12, 14), date(2026, 12, 21), date(2026, 12, 28)
CLOSED_W01, CLOSED_W2 = date(2027, 1, 4), date(2027, 1, 11)


def week(layer, platform: str, monday: date, share, *, channels=200, counted=180,
         closed_on=CLOSED_W01):
    layer._insert("ad_share_week", dict(
        platform=platform, week=monday, share=share, channels=channels,
        counted=counted, closed_on=closed_on))


def seed(layer):
    layer.channel(1, username="secret_blog", display_name="Секретный блог")
    layer.advertiser(1, "ООО «Секретный заказчик»")
    week(layer, "tg", W0, 0.031)
    week(layer, "tg", W1, 0.052)
    week(layer, "tg", W2, 0.047, channels=1500, counted=1234, closed_on=CLOSED_W2)
    week(layer, "vk", W0, 0.02)
    week(layer, "vk", W1, 0.036, channels=70, counted=61)
    week(layer, "yt", W0, 0.07, channels=21, counted=21)
    return layer


def text_of(html: str) -> str:
    """Видимый текст без тегов; неразрывный пробел остаётся пробелом числа."""
    html = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", html)
    return re.sub(r"[ \t\r\n]+", " ", re.sub(r"<[^>]+>", " ", html))


def block(html: str, platform: str) -> str:
    """Разметка блока площадки."""
    found = re.search(rf'(?s)<section[^>]*\bid="{platform}"[^>]*>.*?</section>', html)
    assert found, f"блока {platform} нет"
    return found[0]


def dots(html: str) -> int:
    return len(re.findall(r'class="share-dot"', html))


def lines(html: str) -> list[str]:
    return re.findall(r'class="share-line" d="([^"]*)"', html)


def marks(html: str) -> int:
    return len(re.findall(r'class="share-mark"', html))


@pytest.fixture
def page(layer, make_client):
    """Засеять слой и вернуть текст страницы."""
    def _get(prepare=seed):
        prepare(layer).go_live()
        answer = make_client(noindex=False).get(PAGE)
        assert answer.status_code == 200
        return answer.text
    return _get


# ── цифры ────────────────────────────────────────────────────────────────────

def test_last_closed_week_of_every_platform(page):
    html = page()
    tg = text_of(block(html, "tg"))
    assert "4,7%" in tg and "с 28 декабря 2026 по 3 января 2027" in tg, tg
    assert f"1{NB}234 из 1{NB}500" in tg, tg
    vk = text_of(block(html, "vk"))
    assert "3,6%" in vk and "с 21 по 27 декабря 2026" in vk, vk
    assert "61 из 70" in vk, vk
    assert "7,0%" in text_of(block(html, "yt"))


def test_update_date_is_the_latest_close(page):
    text = text_of(page())
    assert "Обновлено 11 января 2027" in text, text
    assert "Последнее обновление 11 января 2027" in text, "в подвале та же дата"


def test_chart_has_a_point_per_week(page):
    html = page()
    tg = block(html, "tg")
    assert dots(tg) == 3
    (line,) = lines(tg)
    assert line.count("M") == 1 and line.count("L") == 2, line
    assert "с 14 декабря 2026" in text_of(tg)
    assert dots(block(html, "vk")) == 2


def test_higher_share_is_higher_on_the_chart(page):
    (line,) = lines(block(page(), "tg"))
    y = [float(p.split(",")[1]) for p in re.findall(r"[ML]([\d.]+,[\d.]+)", line)]
    assert y[1] < y[2] < y[0], line  # 5,2 > 4,7 > 3,1


def test_week_without_point_breaks_the_line(page):
    def prepare(layer):
        week(layer, "tg", W0, 0.03)
        week(layer, "tg", W1, None, counted=100)
        week(layer, "tg", W2, 0.04, closed_on=CLOSED_W2)
        return layer

    tg = block(page(prepare), "tg")
    assert dots(tg) == 2
    assert not lines(tg) or all("L" not in d for d in lines(tg)), "через пропуск линии нет"


def test_last_week_without_point_shows_no_number(page):
    def prepare(layer):
        week(layer, "tg", W0, 0.031)
        week(layer, "tg", W1, None, channels=200, counted=140)
        return layer

    tg = block(page(prepare), "tg")
    text = text_of(tg)
    assert "прочитано меньше 75% каналов" in text, text
    assert "140 из 200" in text, text
    value = re.search(r'(?s)class="share-value[^"]*">(.*?)<', tg)[1]
    assert "%" not in value, "цифру прошлой недели за последнюю не выдаём"


# ── до первой закрытой недели ────────────────────────────────────────────────

def test_placeholders_before_the_first_closed_week(page):
    html = page(lambda layer: layer)
    assert "данные появятся 25 января" in text_of(block(html, "max"))
    for platform in ("tg", "vk", "yt"):
        assert "данные появятся 4 января" in text_of(block(html, platform))
    assert dots(html) == 0
    assert "Обновлено" not in text_of(html)


def test_max_waits_while_others_have_data(page):
    html = page()
    assert "данные появятся 25 января" in text_of(block(html, "max"))
    assert "данные появятся 4 января" not in text_of(html)


def test_dump_built_without_the_tables(layer, make_client):
    layer.drop("ad_share_week", "ad_share_rules")
    layer.go_live()
    answer = make_client().get(PAGE)
    assert answer.status_code == 200
    assert "данные появятся 25 января" in answer.text


# ── смена правил поиска рекламы ──────────────────────────────────────────────

def test_rules_change_is_marked_with_date(page):
    def prepare(layer):
        seed(layer)
        layer._insert("ad_share_rules", dict(seen_on=date(2027, 1, 8)))
        return layer

    tg = block(page(prepare), "tg")
    assert marks(tg) == 1
    assert "8 января 2027" in text_of(tg)
    # отметка между неделей, закрытой по старым правилам, и неделей по новым
    at = float(re.search(r'class="share-mark" d="M([\d.]+)', tg)[1])
    x = [float(v) for v in re.findall(r"[ML]([\d.]+),", lines(tg)[0])]
    assert x[1] < at < x[2], (x, at)


def test_rules_change_after_the_last_week_is_marked_at_the_edge(page):
    def prepare(layer):
        seed(layer)
        layer._insert("ad_share_rules", dict(seen_on=date(2027, 2, 1)))
        return layer

    tg = block(page(prepare), "tg")
    assert marks(tg) == 1 and "1 февраля 2027" in text_of(tg)
    at = float(re.search(r'class="share-mark" d="M([\d.]+)', tg)[1])
    x = [float(v) for v in re.findall(r"[ML]([\d.]+),", lines(tg)[0])]
    assert at > x[-1], (x, at)


def test_rules_change_before_the_first_week_is_not_marked(page):
    def prepare(layer):
        seed(layer)
        layer._insert("ad_share_rules", dict(seen_on=date(2026, 12, 30)))
        return layer

    html = page(prepare)
    assert marks(html) == 0


# ── метод и чего на странице нет ─────────────────────────────────────────────

def test_method_is_described(page):
    text = text_of(page()).lower()
    for phrase in ("с маркировкой и явными признаками",
                   "если маркировку перестанут ставить, доля упадёт, а реклама останется",
                   "сравнивать площадки между собой нельзя",
                   "у max данные с января",
                   "на карточках каналов считаются иначе",
                   "кроме иностранных",
                   "меньше 75% каналов",
                   "через 7 дней"):
        assert phrase in text, phrase


def test_no_channel_or_advertiser_names(page):
    html = page()
    assert "Секретный" not in html and "secret_blog" not in html


def test_no_long_dashes_in_the_text(page):
    html = page()
    body = re.search(r"(?s)<main\b.*?</main>", html)[0]
    assert "—" not in re.sub(r'(?s)class="share-value[^"]*">.*?<', "", body)


def test_only_allowed_scripts(page):
    assert_only_allowed_scripts(page(), PAGE)


# ── поиск, карта сайта, метки ────────────────────────────────────────────────

def test_open_for_search_when_the_gate_is_open(layer, make_client):
    seed(layer).go_live()
    answer = make_client(noindex=False).get(PAGE)
    assert "x-robots-tag" not in answer.headers
    assert not re.search(r'<meta name="robots"[^>]*noindex', answer.text)
    closed = make_client(noindex=True).get(PAGE)
    assert closed.headers["x-robots-tag"] == "noindex, nofollow"


def test_page_is_in_the_sitemap(layer, make_client):
    seed(layer).go_live()
    xml = make_client(noindex=False).get("/sitemap-sections.xml").text
    assert xml.count(f"<loc>https://fomobase.ru{PAGE}</loc>") == 1


def test_page_goes_to_indexnow_with_the_sitemap(layer, dsn):
    """Отправитель IndexNow берёт тот же состав, что и карта."""
    from app.db import Showcase

    seed(layer)
    layer.go_live()
    with layer.conn.cursor() as cur:
        cur.execute(f'UPDATE "{layer.schema}".channel SET index_grp = \'first\'')
    db = Showcase(dsn)
    _, paths = open_paths(db, 100)
    assert paths.count(PAGE) == 1


@pytest.mark.parametrize("query", ["?utm_source=smi&utm_medium=link", "?yclid=1"])
def test_marks_in_address_do_not_redirect(layer, make_client, query):
    seed(layer).go_live()
    answer = make_client(noindex=False).get(PAGE + query, follow_redirects=False)
    assert answer.status_code == 200
    assert f'rel="canonical" href="https://fomobase.ru{PAGE}"' in answer.text


def test_conditional_request(layer, make_client):
    seed(layer).go_live()
    site = make_client()
    first = site.get(PAGE)
    again = site.get(PAGE, headers={"if-none-match": first.headers["etag"]})
    assert again.status_code == 304


# ── новый вид ────────────────────────────────────────────────────────────────

def test_page_in_the_new_view(layer, make_client):
    """Та же страница в обёртке нового вида: открыта для поиска, своя метка для 304."""
    seed(layer).go_live()
    site = make_client(noindex=False, front_open=True)
    new = {"X-Fomobase-UI": "2"}
    answer = site.get(PAGE + "?utm_source=smi", headers=new, follow_redirects=False)
    assert answer.status_code == 200
    assert "/assets/v2/v2.css" in answer.text and "/assets/components.css" not in answer.text
    assert "x-robots-tag" not in answer.headers and "noindex" not in answer.text
    assert f'rel="canonical" href="https://fomobase.ru{PAGE}"' in answer.text
    assert "4,7%" in text_of(block(answer.text, "tg")) and dots(answer.text) == 6

    tag = answer.headers["etag"]
    assert tag != site.get(PAGE).headers["etag"]
    assert site.get(PAGE, headers={**new, "if-none-match": tag}).status_code == 304
    assert site.get(PAGE, headers={"if-none-match": tag}).status_code == 200


def test_new_view_is_closed_while_it_is_not_open(layer, make_client):
    seed(layer).go_live()
    answer = make_client(noindex=False).get(PAGE, headers={"X-Fomobase-UI": "2"})
    assert "noindex" in answer.headers["x-robots-tag"] and 'name="robots" content="noindex' in answer.text


def test_new_view_styles_cover_the_chart():
    from app.v2.app import ASSETS

    css = (ASSETS / "v2.css").read_text(encoding="utf-8")
    for name in ("share-value", "share-plot", "share-line", "share-dot", "share-mark", "share-axis"):
        assert f".{name}" in css, name
