"""Паспорт канала: приём снимка и блок «О канале» на карточке."""
import gzip
import importlib.util
import io
import json
import time
from pathlib import Path

import psycopg2
import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "passport_load.py"
_spec = importlib.util.spec_from_file_location("passport_load", _SCRIPT)
loader = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(loader)

COOK = [1, "Домашние рецепты и советы", "Женщины 25-45 лет", "Казань", "2026-12-05"]


def packed(*rows, count=None, head=None):
    head = head or {"format": 1, "count": len(rows) if count is None else count}
    lines = [json.dumps(x, ensure_ascii=False) for x in (head, *rows)]
    return gzip.compress(("\n".join(lines) + "\n").encode())


@pytest.fixture
def base(dsn, layer):
    conn = psycopg2.connect(dsn)
    yield conn
    conn.close()


def load(conn, blob):
    return loader.load(conn, io.BytesIO(blob))


def live(make_client, layer):
    layer.go_live()
    return make_client()


def table(conn):
    with conn, conn.cursor() as cur:
        cur.execute("SELECT channel_id, about FROM public.channel_passport ORDER BY 1")
        return dict(cur.fetchall())


def many(n, about="Новости города"):
    return [[i, about, None, None, "2026-12-05"] for i in range(1, n + 1)]


def test_snapshot_replaces_the_table_and_writes_only_changes(base):
    assert load(base, packed(*many(20))) == {"total": 20, "written": 20, "deleted": 0}
    assert load(base, packed(*many(20)))["written"] == 0
    rows = many(19)
    rows[0][1] = r"Музыка \N и\t обзоры"
    assert load(base, packed(*rows)) == {"total": 19, "written": 1, "deleted": 1}
    assert table(base)[1] == r"Музыка \N и\t обзоры" and 20 not in table(base)


@pytest.mark.parametrize("blob", [
    b"", b"not gzip", packed(*many(20))[:-20], packed(*many(20), count=21), packed(*many(20), count=19),
    packed(*many(20), head={"format": 2, "count": 20}), packed(*many(20), head=["x"]),
    packed(*many(19), [20, "Пишите https://spam.example", None, None, "2026-12-05"]),
    packed(*many(19), [20, "Пишите @spam_name", None, None, "2026-12-05"]),
    packed(*many(19), [20, "Звоните +7 999 123-45-67", None, None, "2026-12-05"]),
    packed(*many(19), [20, "Ремонт на example.ru", None, None, "2026-12-05"]),
    packed(*many(19), [20, "<b>жирно</b>", None, None, "2026-12-05"]),
    packed(*many(19), [20, "а" * 301, None, None, "2026-12-05"]),
    packed(*many(19), [20, None, None, None, "2026-12-05"]),
    packed(*many(19), ["20", "Новости", None, None, "2026-12-05"]),
    packed(*many(19), [20, "Новости", None, None, "вчера"]),
    packed(*many(19), [20, "Новости"]), packed(*many(17)),
])
def test_bad_snapshot_leaves_the_table_alone(base, blob):
    load(base, packed(*many(20, "Прежнее")))
    with pytest.raises(loader.BadSnapshot):
        load(base, blob)
    assert table(base) == {i: "Прежнее" for i in range(1, 21)}


def test_card_shows_the_passport(make_client, layer, base):
    layer.channel(1, "tg", "kazan_cook")
    load(base, packed(COOK))
    body = live(make_client, layer).get("/tg/kazan_cook").text
    block = body.split('card-passport">')[1].split("</section>")[0]
    for part in ("О канале", "Домашние рецепты и советы", "Женщины 25-45 лет", "Казань",
                 "нейросетью"):
        assert part in block
    assert "2026" not in block      # дату составления не показываем (решение CEO)


def test_empty_lines_are_not_printed_and_text_is_escaped(make_client, layer, base):
    layer.channel(1, "tg", "kazan_cook")
    load(base, packed([1, 'Кофе & "чай"', None, None, "2026-12-05"]))
    body = live(make_client, layer).get("/tg/kazan_cook").text
    assert "Кофе &amp; &#34;чай&#34;" in body
    assert "Кто читает" not in body and "География" not in body


def test_no_passport_no_block(make_client, layer, base):
    layer.channel(1, "tg", "kazan_cook")
    layer.channel(2, "tg", "other_one")
    load(base, packed(COOK))
    answer = live(make_client, layer).get("/tg/other_one")
    assert answer.status_code == 200 and "card-passport" not in answer.text


def test_card_lives_without_the_table(make_client, layer, base):
    layer.channel(1, "tg", "kazan_cook")
    client = live(make_client, layer)
    with base, base.cursor() as cur:
        cur.execute("ALTER TABLE public.channel_passport RENAME TO channel_passport_away")
    try:
        answer = client.get("/tg/kazan_cook")
    finally:
        with base, base.cursor() as cur:
            cur.execute("ALTER TABLE public.channel_passport_away RENAME TO channel_passport")
    assert answer.status_code == 200 and "card-passport" not in answer.text


def test_card_does_not_wait_for_a_locked_table(make_client, layer, base):
    layer.channel(1, "tg", "kazan_cook")
    load(base, packed(COOK))
    client = live(make_client, layer)
    with base, base.cursor() as cur:
        cur.execute("LOCK TABLE public.channel_passport IN ACCESS EXCLUSIVE MODE")
        started = time.monotonic()
        answer = client.get("/tg/kazan_cook")
        assert time.monotonic() - started < 2
    assert answer.status_code == 200 and "card-passport" not in answer.text
    # Соединение вернулось в пул чистым: предел ожидания на нём не остался.
    assert "card-passport" in client.get("/tg/kazan_cook").text


# ── формат 2: реклама, «не подойдёт» и род занятий (новый фронт) ─────────────

COOK2 = COOK + ["Посуда, доставка продуктов", "Политика, азартные игры"]
FIRM = ["7700000001", "Продукты и напитки"]


def packed2(rows, firms=(), **head):
    head = {"format": 2, "count": len(rows), "companies": len(firms), **head}
    return packed(*rows, *firms, head=head)


def select(conn, sql):
    with conn, conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchall()


def test_wide_snapshot_fills_both_tables(base):
    assert load(base, packed2([COOK2], [FIRM])) == {"total": 1, "written": 1, "deleted": 0, "companies": 1}
    assert select(base, "SELECT advertised, avoid FROM public.channel_passport") == [tuple(COOK2[5:])]
    assert select(base, "SELECT inn, kind FROM public.company_kind") == [tuple(FIRM)]
    # Прежний формат новых полей не знает и не стирает.
    assert load(base, packed(COOK))["written"] == 0
    assert select(base, "SELECT advertised FROM public.channel_passport") == [(COOK2[5],)]
    assert select(base, "SELECT count(*) FROM public.company_kind") == [(1,)]


@pytest.mark.parametrize("blob", [
    packed2([COOK]), packed2([COOK2], [["770000000012", "Образование"]]), packed2([COOK2], [["7700000001", None]]),
    packed2([COOK2], [FIRM], companies=2), packed2([COOK2], [FIRM], companies=0), packed(COOK2),
    packed2([COOK2[:5] + ["Пишите @spam_name", None]])])
def test_bad_wide_snapshot_changes_nothing(base, blob):
    load(base, packed2([COOK2], [FIRM]))
    with pytest.raises(loader.BadSnapshot):
        load(base, blob)
    assert select(base, "SELECT count(*) FROM public.company_kind") == [(1,)]
    assert select(base, "SELECT avoid FROM public.channel_passport") == [(COOK2[6],)]


# ── формат 3: этот же канал в других соцсетях и похожие ──────────────────────

def packed3(near, **head):
    return packed(COOK2, *near, head={"format": 3, "count": 1, "companies": 0, "near": len(near), **head})


def test_near_snapshot_fills_the_table_and_older_formats_keep_it(base):
    assert load(base, packed3([[1, [2], [3, 4]], [2, [1], []]]))["near"] == 2
    load(base, packed2([COOK2]))
    load(base, packed3([]))
    assert select(base, "SELECT * FROM public.channel_near ORDER BY 1") == [(1, [2], [3, 4]), (2, [1], [])]
    load(base, packed3([[1, [], [4]], [5, [], [1]]]))
    assert select(base, "SELECT * FROM public.channel_near ORDER BY 1") == [(1, [], [4]), (5, [], [1])]


@pytest.mark.parametrize("bad", [
    [1, [1], []], [1, [2, 2], []], [1, ["2"], []], [1, [2]], [0, [], []], [1, [True], []], [1, [], list(range(2, 40))]])
def test_bad_near_snapshot_changes_nothing(base, bad):
    load(base, packed3([[7, [8], []]]))
    with pytest.raises(loader.BadSnapshot):
        load(base, packed3([bad]))
    assert select(base, "SELECT channel_id FROM public.channel_near") == [(7,)]


# ── формат 4: темы каналов ───────────────────────────────────────────────────

def packed4(topics, **head):
    return packed(COOK2, *topics, head={"format": 4, "count": 1, "companies": 0, "near": 0, "topics": len(topics), **head})


def test_topics_snapshot_fills_the_table_and_older_formats_keep_it(base):
    assert load(base, packed4([[1, ["еда-и-кафе", "18"]], [2, ["спорт"]]]))["topics"] == 2
    load(base, packed3([]))
    load(base, packed4([]))
    assert select(base, "SELECT * FROM public.channel_topic ORDER BY 1") == [(1, ["еда-и-кафе", "18"]), (2, ["спорт"])]
    load(base, packed4([[1, ["спорт"]], [5, ["игры"]]]))
    assert select(base, "SELECT * FROM public.channel_topic ORDER BY 1") == [(1, ["спорт"]), (5, ["игры"])]


@pytest.mark.parametrize("bad", [
    [1, []], [1, "спорт"], [1, ["a,b"]], [1, ['a"b']], [1, ["спорт", "спорт"]], [0, ["спорт"]], [1], [1, [5]],
    [1, list("абвгде")]])
def test_bad_topics_snapshot_changes_nothing(base, bad):
    load(base, packed4([[7, ["спорт"]]]))
    with pytest.raises(loader.BadSnapshot):
        load(base, packed4([bad]))
    assert select(base, "SELECT channel_id FROM public.channel_topic") == [(7,)]


# ── формат 5: каналы, которых на сайте быть не должно ────────────────────────

def packed5(ids, **head):
    return packed(COOK2, *ids, head={"format": 5, "count": 1, "companies": 0, "near": 0, "topics": 0,
                                         "removed": len(ids), **head})


def test_removed_list_is_replaced_even_by_an_empty_one(base):
    ids = "SELECT channel_id FROM public.channel_removed ORDER BY 1"
    assert load(base, packed5([[3], [9]]))["removed"] == 2
    load(base, packed4([]))
    assert select(base, ids) == [(3,), (9,)]
    load(base, packed5([[4]]))
    assert select(base, ids) == [(4,)]
    load(base, packed5([]))
    assert select(base, ids) == []


@pytest.mark.parametrize("blob", [packed5([[0]]), packed5([[1, 2]]), packed5([["1"]]), packed5([[1]], removed=None),
                                  packed5([[1]], removed=2), packed5([[1]], removed=5000), packed5([[1], [1]])])
def test_bad_removed_list_changes_nothing(base, blob):
    load(base, packed5([[7]]))
    with pytest.raises((loader.BadSnapshot, psycopg2.Error)):
        load(base, blob)
    assert select(base, "SELECT channel_id FROM public.channel_removed") == [(7,)]
