"""T-160: в индексе подборки и карточки первого этапа, остальные закрыты.

Признак приезжает из дампа готовым: `channel.index_grp` — группа карточки
(`indexed`, `first`, `wave-<N>`), NULL — карточка закрыта и отвечает с
`noindex, follow`. Карта карточек разложена по группам, номер файла закреплён за
группой: 1–4 — first на tg, vk, max, yt, 5 — indexed, wave-<N> — N + 4.

Индексируемость проверяется на клиенте с открытым переключателем: на закрытом
`noindex` стоит на каждом ответе, и тест зазеленел бы, ничего не проверив.
"""
import logging
import re

import pytest


def locs(xml: str) -> list[str]:
    return [url.split("fomobase.ru")[-1] for url in re.findall(r"<loc>(.*?)</loc>", xml)]


@pytest.fixture
def staged(layer):
    """Слой с группами: first на tg и vk, indexed, две волны и закрытые."""
    layer.channel(1, "tg", "first_tg_a", index_grp="first")
    layer.channel(2, "tg", "first_tg_b", index_grp="first")
    layer.channel(3, "vk", "first_vk", index_grp="first")
    layer.channel(4, "tg", "known_tg", index_grp="indexed")
    layer.channel(5, "max", "known_max", index_grp="indexed")
    layer.channel(6, "yt", "wave_yt", index_grp="wave-2")
    layer.channel(7, "tg", "wave_tg", index_grp="wave-2")
    layer.channel(8, "tg", "wave3_tg", index_grp="wave-3")
    layer.channel(9, "tg", "closed_tg")
    layer.channel(10, "vk", "closed_vk")
    layer.channel(11, "tg", "adult_tg")
    layer.category(11, "18+", "18")
    layer.channel(12, "tg", "finance_tg", index_grp="first")
    layer.category(12, "Финансы", "finance")
    for platform, n in (("", 12), ("tg", 8), ("vk", 2), ("max", 1), ("yt", 1)):
        layer.section(platform, "", channels=n)
    # Цифры разделов кладёт сборщик: здесь обе тематики над порогом.
    for platform in ("", "tg"):
        layer.section(platform, "18", name="18+", channels=12)
        layer.section(platform, "finance", name="Финансы", channels=12)
    return layer.go_live()


@pytest.fixture
def site(staged, make_client):
    return make_client(noindex=False)


# ── карточки ─────────────────────────────────────────────────────────────────

def test_open_card_answers_without_a_robots_header(site):
    for path in ("/tg/first_tg_a", "/vk/first_vk", "/tg/known_tg", "/yt/wave_yt",
                 "/tg/wave3_tg"):
        answer = site.get(path)
        assert answer.status_code == 200, path
        assert "x-robots-tag" not in answer.headers, path


def test_closed_card_opens_but_answers_noindex_follow(site):
    for path in ("/tg/closed_tg", "/vk/closed_vk", "/tg/adult_tg"):
        answer = site.get(path)
        assert answer.status_code == 200, path
        assert answer.headers["x-robots-tag"] == "noindex, follow", path


def test_feed_pages_keep_their_header_on_open_and_closed_cards(layer, make_client):
    layer.channel(1, "tg", "open_feed", index_grp="first", posts_30d=11)
    layer.channel(2, "tg", "closed_feed", posts_30d=11)
    for cid in (1, 2):
        for i in range(11):
            layer.post(cid, f"{cid}-{i}", days_ago=i)
    layer.go_live()
    site = make_client(noindex=False)

    for path in ("/tg/open_feed?posts=2", "/tg/closed_feed?posts=2"):
        answer = site.get(path)
        assert answer.status_code == 200, path
        assert answer.headers["x-robots-tag"] == "noindex, follow", path


def test_closed_switch_still_closes_every_card_completely(staged, client):
    for path in ("/tg/first_tg_a", "/tg/closed_tg"):
        assert client.get(path).headers["x-robots-tag"] == "noindex, nofollow", path


# ── подборки 18+ ─────────────────────────────────────────────────────────────

def test_adult_sections_open_but_stay_out_of_the_index(site):
    for path in ("/category/18", "/category/18/tg"):
        answer = site.get(path)
        assert answer.status_code == 200, path
        assert answer.headers["x-robots-tag"] == "noindex, follow", path
    assert "x-robots-tag" not in site.get("/category/finance").headers
    assert "x-robots-tag" not in site.get("/category/finance/tg").headers


def test_sections_map_drops_adult_sections_and_lastmod(site):
    xml = site.get("/sitemap-sections.xml").text
    paths = locs(xml)
    assert "/category/18" not in paths and "/category/18/tg" not in paths
    # С T-160.1 в карте и страница «Все подборки»: подборки она не считается.
    assert sorted(paths) == sorted(["/", "/podborki", "/tg", "/vk", "/max", "/yt",
                                    "/category/finance", "/category/finance/tg",
                                    "/reklama-v-telegram"])
    assert "lastmod" not in xml


# ── карта карточек по группам ────────────────────────────────────────────────

def test_sitemap_index_lists_group_files_under_their_pinned_numbers(site):
    assert locs(site.get("/sitemap.xml").text) == [
        "/sitemap-sections.xml",
        "/sitemap-channels-1.xml",      # first, tg
        "/sitemap-channels-2.xml",      # first, vk
        "/sitemap-channels-5.xml",      # indexed
        "/sitemap-channels-6.xml",      # wave-2
        "/sitemap-channels-7.xml",      # wave-3
    ]


@pytest.mark.parametrize("number, cards", [
    (1, ["/tg/first_tg_a", "/tg/first_tg_b", "/tg/finance_tg"]),
    (2, ["/vk/first_vk"]),
    (5, ["/tg/known_tg", "/max/known_max"]),
    (6, ["/yt/wave_yt", "/tg/wave_tg"]),
    (7, ["/tg/wave3_tg"]),
])
def test_each_group_file_holds_exactly_its_cards_in_id_order(site, number, cards):
    answer = site.get(f"/sitemap-channels-{number}.xml")
    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("application/xml")
    assert locs(answer.text) == cards
    assert answer.text.count("<lastmod>") == len(cards)


def test_number_of_an_empty_or_unknown_group_is_a_404_page(site):
    for n in (3, 4, 8, 9, 99):
        for path in (f"/sitemap-channels-{n}.xml", f"/sitemap-{n}.xml"):
            answer = site.get(path)
            assert answer.status_code == 404, path
            assert "text/html" in answer.headers["content-type"], path


def test_old_file_names_give_the_same_content(site):
    for n in (1, 2, 5, 6, 7):
        old, new = site.get(f"/sitemap-{n}.xml"), site.get(f"/sitemap-channels-{n}.xml")
        assert old.status_code == 200, n
        assert old.text == new.text, n


def test_group_longer_than_a_file_is_cut_with_a_warning(layer, make_client, caplog):
    for i in range(1, 4):
        layer.channel(i, "tg", f"many_{i}", index_grp="first")
    layer.go_live()
    site = make_client(sitemap_chunk=2)

    with caplog.at_level(logging.WARNING, logger="showcase"):
        answer = site.get("/sitemap-channels-1.xml")

    assert locs(answer.text) == ["/tg/many_1", "/tg/many_2"]
    assert any("first" in r.getMessage() and "3" in r.getMessage()
               for r in caplog.records if r.levelno == logging.WARNING), caplog.text


# ── дамп без признака: всё как до T-160 ──────────────────────────────────────

def _chunked_as_before(layer, make_client, caplog):
    site = make_client(noindex=False, sitemap_chunk=2)
    with caplog.at_level(logging.WARNING, logger="showcase"):
        for path in ("/tg/chan_1", "/tg/chan_5"):
            assert "x-robots-tag" not in site.get(path).headers, path
        assert locs(site.get("/sitemap.xml").text) == [
            "/sitemap-sections.xml", "/sitemap-channels-1.xml",
            "/sitemap-channels-2.xml", "/sitemap-channels-3.xml"]
        assert locs(site.get("/sitemap-channels-3.xml").text) == ["/tg/chan_5"]
        assert site.get("/sitemap-2.xml").text == site.get("/sitemap-channels-2.xml").text
    return [r for r in caplog.records
            if r.levelno == logging.WARNING and layer.schema in r.getMessage()]


def test_dump_without_the_column_works_as_before_and_warns_once(layer, make_client, caplog):
    for i in range(1, 6):
        layer.channel(i, "tg", f"chan_{i}")
    with layer.conn.cursor() as cur:
        cur.execute(f'ALTER TABLE "{layer.schema}".channel DROP COLUMN index_grp')
    layer.go_live()

    assert len(_chunked_as_before(layer, make_client, caplog)) == 1


def test_dump_without_open_cards_works_as_before_and_warns_once(layer, make_client, caplog):
    for i in range(1, 6):
        layer.channel(i, "tg", f"chan_{i}")
    layer.go_live()

    assert len(_chunked_as_before(layer, make_client, caplog)) == 1
