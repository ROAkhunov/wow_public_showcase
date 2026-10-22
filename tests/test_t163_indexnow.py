"""T-163: Яндекс узнаёт об открытых адресах через IndexNow.

Две части. Витрина отдаёт ключ по `/<ключ>.txt` (переменная
`SHOWCASE_INDEXNOW_KEY`). Отправитель `deploy/indexnow_sender.py` раз в час
сверяет имя живой схемы дампа с прошлой удачной отправкой и шлёт только новые и
убранные адреса; первый запуск шлёт весь открытый состав.

В настоящий IndexNow тесты не ходят: отправитель получает подменённый `post`,
который записывает партии и отвечает заданным кодом. Состояние отправителя
живёт в `public.indexnow_state` той же тестовой базы, таблицу создаёт миграция
из `deploy/migrations/`.
"""
import importlib.util
import json
import logging
import re
from pathlib import Path

import psycopg2
import pytest

from conftest import Layer

ROOT = Path(__file__).resolve().parent.parent
_SENDER = ROOT / "deploy" / "indexnow_sender.py"
_spec = importlib.util.spec_from_file_location("indexnow_sender", _SENDER)
sender = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sender)

MIGRATION = ROOT / "deploy" / "migrations" / "2026-10-22_t163_indexnow_state.sql"

KEY = "t163-test-key-0123456789"
ORIGIN = "https://fomobase.ru"


def locs(xml: str) -> list[str]:
    return re.findall(r"<loc>(.*?)</loc>", xml)


class FakeIndexNow:
    """Подмена приёма Яндекса: пишет партии, отвечает кодами по очереди."""

    def __init__(self, *codes: int):
        self.codes = list(codes) or [202]
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, endpoint: str, payload: dict) -> tuple[int, str]:
        self.calls.append((endpoint, json.loads(json.dumps(payload))))
        code = self.codes.pop(0) if len(self.codes) > 1 else self.codes[0]
        return code, '{"message": "тело ответа %d"}' % code

    @property
    def urls(self) -> list[str]:
        return [u for _, payload in self.calls for u in payload["urlList"]]


@pytest.fixture
def state_table(dsn):
    conn = psycopg2.connect(dsn)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(MIGRATION.read_text(encoding="utf-8"))
            cur.execute("DELETE FROM public.indexnow_state")
    finally:
        conn.close()
    return dsn


def saved_state(dsn) -> tuple[str, set] | None:
    conn = psycopg2.connect(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT schema_name, urls FROM public.indexnow_state")
            row = cur.fetchone()
    finally:
        conn.close()
    return (row[0], set(row[1])) if row else None


def seed(layer: Layer, *, cards=(("tg", "first_tg_a", "first"), ("tg", "first_tg_b", "first"),
                                 ("vk", "first_vk", "first"), ("tg", "known_tg", "indexed"),
                                 ("yt", "wave_yt", "wave-2"), ("vk", "тест_канал", "first"),
                                 ("tg", "closed_tg", None))) -> Layer:
    for i, (platform, name, grp) in enumerate(cards, start=1):
        layer.channel(i, platform, name, index_grp=grp)
    for platform, n in (("", 20), ("tg", 12), ("vk", 5), ("yt", 1)):
        layer.section(platform, "", channels=n)
    for platform in ("", "tg"):
        layer.section(platform, "finance", name="Финансы", channels=12)
        layer.section(platform, "18", name="18+", channels=12)
    layer.city("ufa", "Уфа", "Уфы")
    layer.city_section("tg", "ufa", channels=12)
    layer.city_section("vk", "ufa", channels=3)
    return layer


def settings(dsn, **kw):
    from app.settings import Settings
    return Settings(dsn=dsn, indexnow_key=KEY, **kw)


def run(dsn, post, **kw):
    return sender.run(settings(dsn), post=post, **kw)


# ── ключ ─────────────────────────────────────────────────────────────────────

def test_key_file_answers_with_the_key(layer, make_client):
    layer.go_live()
    site = make_client(indexnow_key=KEY)
    answer = site.get(f"/{KEY}.txt")
    assert answer.status_code == 200
    assert answer.text == KEY
    assert answer.headers["content-type"].startswith("text/plain")


def test_without_the_key_any_txt_is_404(layer, make_client):
    layer.go_live()
    site = make_client()
    assert site.get(f"/{KEY}.txt").status_code == 404
    assert site.get("/robots.txt").status_code == 200


def test_foreign_txt_is_404_even_with_the_key(layer, make_client):
    layer.go_live()
    site = make_client(indexnow_key=KEY)
    assert site.get("/other-key-12345.txt").status_code == 404
    assert site.get("/robots.txt").status_code == 200


def test_bad_key_in_env_is_treated_as_absent(monkeypatch):
    from app.settings import from_env
    monkeypatch.setenv("SHOWCASE_DSN", "postgresql://x@localhost/x")
    for bad in ("short", "has space key", "a" * 129, "кириллица-ключ"):
        monkeypatch.setenv("SHOWCASE_INDEXNOW_KEY", bad)
        assert from_env().indexnow_key is None, bad
    monkeypatch.setenv("SHOWCASE_INDEXNOW_KEY", KEY)
    assert from_env().indexnow_key == KEY
    monkeypatch.delenv("SHOWCASE_INDEXNOW_KEY")
    assert from_env().indexnow_key is None


# ── первый запуск ────────────────────────────────────────────────────────────

def test_first_run_sends_home_sections_and_all_open_cards(layer, state_table):
    seed(layer).go_live()
    post = FakeIndexNow(202)
    run(state_table, post, batch=4)

    sent = post.urls
    assert len(sent) == len(set(sent))
    paths = {u.removeprefix(ORIGIN) for u in sent}
    assert {"/", "/podborki", "/tg", "/vk", "/category/finance", "/category/finance/tg",
            "/city/ufa/tg", "/city/ufa"} <= paths
    assert {"/tg/first_tg_a", "/tg/first_tg_b", "/vk/first_vk", "/tg/known_tg",
            "/yt/wave_yt", "/vk/%D1%82%D0%B5%D1%81%D1%82_%D0%BA%D0%B0%D0%BD%D0%B0%D0%BB"} <= paths
    assert "/tg/closed_tg" not in paths
    assert "/category/18" not in paths and "/category/18/tg" not in paths

    assert all(len(p["urlList"]) <= 4 for _, p in post.calls)
    assert len(post.calls) == -(-len(sent) // 4)
    for endpoint, payload in post.calls:
        assert endpoint == "https://yandex.com/indexnow"
        assert payload["host"] == "fomobase.ru"
        assert payload["key"] == KEY
        assert payload["keyLocation"] == f"{ORIGIN}/{KEY}.txt"
    assert saved_state(state_table) == ("dump_t61_test", set(sent))


def test_default_batch_is_the_protocol_limit():
    assert sender.BATCH == 10_000


def test_sent_set_equals_the_sitemap_routes(layer, state_table, make_client):
    """Сверка с выдачей маршрутов карты, а не с общим модулем."""
    seed(layer).go_live()
    site = make_client(noindex=False)
    from_map = set(locs(site.get("/sitemap-sections.xml").text))
    for index_loc in locs(site.get("/sitemap.xml").text):
        if "sitemap-channels-" in index_loc:
            answer = site.get(index_loc.removeprefix(ORIGIN))
            assert answer.status_code == 200
            from_map |= set(locs(answer.text))

    post = FakeIndexNow(200)
    run(state_table, post)
    assert set(post.urls) == from_map
    assert len(post.urls) == len(from_map)


def test_info_line_sums_up_the_run(layer, state_table, caplog):
    seed(layer).go_live()
    caplog.set_level(logging.INFO)
    post = FakeIndexNow(202)
    run(state_table, post)
    lines = [r.getMessage() for r in caplog.records
             if r.levelno == logging.INFO and "dump_t61_test" in r.getMessage()]
    assert len(lines) == 1
    assert f"новых {len(post.urls)}" in lines[0] and "убранных 0" in lines[0]
    assert "партий 1" in lines[0] and "202" in lines[0]


# ── повтор и новая схема ─────────────────────────────────────────────────────

def test_second_run_on_the_same_schema_sends_nothing(layer, state_table):
    seed(layer).go_live()
    run(state_table, FakeIndexNow(202))
    again = FakeIndexNow(202)
    run(state_table, again)
    assert again.calls == []


def test_new_schema_sends_exactly_the_added_and_the_removed(layer, state_table, dsn):
    seed(layer).go_live()
    run(state_table, FakeIndexNow(202))

    nxt = Layer(dsn, "dump_t163_next")
    try:
        # Те же карточки, кроме: first_tg_b ушла из открытых, closed_tg пришла.
        # У остальных поменялись данные, это не повод слать.
        seed(nxt, cards=(("tg", "first_tg_a", "first"), ("tg", "first_tg_b", None),
                         ("vk", "first_vk", "first"), ("tg", "known_tg", "indexed"),
                         ("yt", "wave_yt", "wave-2"), ("vk", "тест_канал", "first"),
                         ("tg", "closed_tg", "wave-3")))
        with nxt.conn.cursor() as cur:
            cur.execute('UPDATE "dump_t163_next".channel SET subscribers = subscribers + 1')
        nxt.go_live()
        post = FakeIndexNow(202)
        run(state_table, post)
    finally:
        nxt.conn.close()

    assert sorted(post.urls) == [f"{ORIGIN}/tg/closed_tg", f"{ORIGIN}/tg/first_tg_b"]
    schema, urls = saved_state(state_table)
    assert schema == "dump_t163_next"
    assert f"{ORIGIN}/tg/closed_tg" in urls and f"{ORIGIN}/tg/first_tg_b" not in urls


def test_new_schema_with_the_same_set_sends_nothing_and_moves_on(layer, state_table, dsn):
    seed(layer).go_live()
    run(state_table, FakeIndexNow(202))
    nxt = Layer(dsn, "dump_t163_next")
    try:
        seed(nxt).go_live()
        post = FakeIndexNow(202)
        run(state_table, post)
    finally:
        nxt.conn.close()
    assert post.calls == []
    assert saved_state(state_table)[0] == "dump_t163_next"


# ── отказы ───────────────────────────────────────────────────────────────────

def test_429_warns_keeps_the_state_and_the_next_run_repeats(layer, state_table, caplog):
    seed(layer).go_live()
    caplog.set_level(logging.INFO)
    refused = FakeIndexNow(429)
    run(state_table, refused)

    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("429" in m and "тело ответа 429" in m for m in warned)
    assert saved_state(state_table) is None

    retry = FakeIndexNow(202)
    run(state_table, retry)
    assert sorted(retry.urls) == sorted(refused.urls)
    assert saved_state(state_table) == ("dump_t61_test", set(retry.urls))


def test_failed_later_batch_repeats_the_whole_run(layer, state_table):
    """Вторая партия отвергнута: следующий запуск шлёт и принятую первую."""
    seed(layer).go_live()
    partly = FakeIndexNow(202, 422)
    run(state_table, partly, batch=4)
    assert len(partly.calls) == 2
    assert saved_state(state_table) is None

    retry = FakeIndexNow(202)
    run(state_table, retry, batch=4)
    assert set(partly.calls[0][1]["urlList"]) <= set(retry.urls)
    assert saved_state(state_table)[1] == set(retry.urls)


def test_dump_without_open_cards_sends_nothing_and_keeps_the_state(layer, state_table, dsn,
                                                                     caplog):
    seed(layer).go_live()
    run(state_table, FakeIndexNow(202))
    before = saved_state(state_table)

    nxt = Layer(dsn, "dump_t163_next")
    try:
        seed(nxt, cards=(("tg", "first_tg_a", None), ("vk", "first_vk", None))).go_live()
        caplog.set_level(logging.INFO)
        post = FakeIndexNow(202)
        run(state_table, post)
    finally:
        nxt.conn.close()

    assert post.calls == []
    assert saved_state(state_table) == before
    assert any(r.levelno == logging.WARNING and "dump_t163_next" in r.getMessage()
               for r in caplog.records)


def test_run_without_the_key_sends_nothing(layer, state_table, caplog):
    from app.settings import Settings
    seed(layer).go_live()
    caplog.set_level(logging.INFO)
    post = FakeIndexNow(202)
    sender.run(Settings(dsn=state_table), post=post)
    assert post.calls == []
    assert saved_state(state_table) is None
    assert any(r.levelno == logging.WARNING for r in caplog.records)
