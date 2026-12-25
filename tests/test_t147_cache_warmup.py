"""T-147: кэш nginx живёт до следующей сборки дампа, после ротации сбрасывается и
прогревается по карте сайта.

Скрипт `deploy/cache_warmup.py` раз в 5 минут сверяет имя живой схемы из
`public.build_meta` с файлом состояния. Схема новая или файла нет — удаляет
файлы кэша, пишет состояние и обходит все адреса из вложенных карт сайта.

Живая схема берётся из настоящей тестовой базы (`layer.go_live()`). В nginx
тесты не ходят: прогрев получает подменённый `fetch`, который отдаёт ответы
приложения через TestClient, то есть карта сайта в тестах та же, что на проде.
Каталог кэша и файл состояния — во временном каталоге теста.
"""
import importlib.util
import http.server
import logging
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from conftest import Layer

ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = ROOT / "deploy" / "cache_warmup.py"
_spec = importlib.util.spec_from_file_location("cache_warmup", _SCRIPT)
warmup = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(warmup)


def seed(layer: Layer) -> Layer:
    cards = (("tg", "first_tg_a", "first"), ("tg", "first_tg_b", "first"),
             ("vk", "first_vk", "first"), ("tg", "known_tg", "indexed"),
             ("yt", "wave_yt", "wave-2"), ("vk", "тест_канал", "first"),
             ("tg", "closed_tg", None))
    for i, (platform, name, grp) in enumerate(cards, start=1):
        layer.channel(i, platform, name, index_grp=grp)
    for i in (1, 2):
        layer.category(i, "Финансы", "finance")
    for platform, n in (("", 20), ("tg", 12), ("vk", 5), ("yt", 1)):
        layer.section(platform, "", channels=n)
    layer.section("", "finance", name="Финансы", channels=12)
    layer.section("tg", "finance", name="Финансы", channels=12)
    return layer


class Site:
    """Подмена nginx: путь → ответ приложения, с записью обращений.

    `broken` — пути, на которые «nginx» отвечает 500. Считает, сколько
    запросов шло одновременно: прогрев обязан держать не больше двух.
    """

    def __init__(self, client, broken=()):
        self.client = client
        self.broken = set(broken)
        self.calls: list[str] = []
        self.inflight = 0
        self.max_inflight = 0
        self._lock = threading.Lock()
        self._client_lock = threading.Lock()

    def __call__(self, path: str) -> tuple[int, bytes]:
        with self._lock:
            self.calls.append(path)
            self.inflight += 1
            self.max_inflight = max(self.max_inflight, self.inflight)
        try:
            time.sleep(0.003)
            if path in self.broken:
                return 500, b""
            with self._client_lock:
                answer = self.client.get(path, follow_redirects=False)
            return answer.status_code, answer.content
        finally:
            with self._lock:
                self.inflight -= 1


class Alerts:
    def __init__(self):
        self.texts: list[str] = []

    def __call__(self, text: str) -> None:
        self.texts.append(text)


def page_paths(client) -> list[str]:
    """Адреса страниц из карты сайта, разобранные отдельно от скрипта."""
    def locs(xml: str) -> list[str]:
        return re.findall(r"<loc>(.*?)</loc>", xml)

    def path(url: str) -> str:
        parts = urlsplit(url)
        return parts.path + (f"?{parts.query}" if parts.query else "")

    pages = []
    for nested in locs(client.get("/sitemap.xml").text):
        pages += [path(u) for u in locs(client.get(path(nested)).text)]
    return pages


@pytest.fixture
def cache(tmp_path):
    """Каталог кэша как у nginx с `levels=1:2`: файлы в подкаталогах."""
    root = tmp_path / "fomobase"
    for level in ("a/1b", "c/2d", "e/3f"):
        (root / level).mkdir(parents=True)
        (root / level / f"{level.replace('/', '')}0123456789").write_bytes(b"x" * 100)
    return root


@pytest.fixture
def state(tmp_path):
    return tmp_path / "state" / "cache_schema"


def cached_files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


def run(dsn, cache, state, fetch, alert, *, force=False):
    from app.settings import Settings
    return warmup.run(Settings(dsn=dsn), force=force, cache_dir=cache, state_file=state,
                      fetch=fetch, alert=alert)


# ── смена схемы ──────────────────────────────────────────────────────────────

def test_new_schema_resets_cache_and_warms_every_sitemap_address(
        layer, make_client, cache, state, caplog):
    seed(layer).go_live()
    state.parent.mkdir()
    state.write_text("dump_20261029_063000\n", encoding="utf-8")
    site = Site(make_client())
    alerts = Alerts()

    with caplog.at_level(logging.INFO):
        assert run(layer.dsn, cache, state, site, alerts) is True

    assert cached_files(cache) == []
    assert cache.is_dir(), "сам каталог кэша остаётся: владелец и права у него от nginx"
    assert state.read_text(encoding="utf-8").strip() == layer.schema
    expected = page_paths(site.client)
    warmed = [p for p in site.calls if not p.endswith(".xml")]
    assert sorted(warmed) == sorted(expected)
    assert len(warmed) == len(set(warmed)), "каждый адрес обходится один раз"
    assert alerts.texts == []
    summary = [r.getMessage() for r in caplog.records if "прогрев" in r.getMessage()]
    assert summary and f"адресов {len(expected)}" in summary[-1]
    assert "не-200 0" in summary[-1] and "мин" in summary[-1]


def test_without_state_file_resets_and_warms(layer, make_client, cache, state):
    seed(layer).go_live()
    site = Site(make_client())

    assert run(layer.dsn, cache, state, site, Alerts()) is True

    assert cached_files(cache) == []
    assert state.read_text(encoding="utf-8").strip() == layer.schema
    assert "/tg/first_tg_a" in site.calls


def test_nested_sitemaps_are_all_read(layer, make_client, cache, state):
    seed(layer).go_live()
    site = Site(make_client())

    run(layer.dsn, cache, state, site, Alerts())

    maps = [p for p in site.calls if p.endswith(".xml")]
    assert maps[0] == "/sitemap.xml"
    assert "/sitemap-sections.xml" in maps
    assert len([m for m in maps if m.startswith("/sitemap-channels-")]) >= 3
    # Разделы из `sitemap-sections.xml` и карточки из всех файлов карточек.
    for path in ("/", "/tg", "/category/finance", "/tg/first_tg_a", "/vk/first_vk",
                 "/tg/known_tg", "/yt/wave_yt", "/vk/%D1%82%D0%B5%D1%81%D1%82_%D0%BA%D0%B0%D0%BD%D0%B0%D0%BB"):
        assert path in site.calls, path
    assert "/tg/closed_tg" not in site.calls, "закрытой карточки в карте нет"


def test_warmup_keeps_at_most_two_requests_in_flight(layer, make_client, cache, state):
    seed(layer).go_live()
    site = Site(make_client())

    run(layer.dsn, cache, state, site, Alerts())

    assert 1 <= site.max_inflight <= 2


# ── та же схема ──────────────────────────────────────────────────────────────

def test_same_schema_does_nothing(layer, make_client, cache, state):
    seed(layer).go_live()
    state.parent.mkdir()
    state.write_text(layer.schema + "\n", encoding="utf-8")
    site = Site(make_client())
    alerts = Alerts()

    assert run(layer.dsn, cache, state, site, alerts) is True

    assert len(cached_files(cache)) == 3
    assert site.calls == []
    assert alerts.texts == []


def test_force_resets_and_warms_with_the_same_schema(layer, make_client, cache, state):
    seed(layer).go_live()
    state.parent.mkdir()
    state.write_text(layer.schema + "\n", encoding="utf-8")
    site = Site(make_client())

    assert run(layer.dsn, cache, state, site, Alerts(), force=True) is True

    assert cached_files(cache) == []
    assert "/tg/first_tg_a" in site.calls
    assert state.read_text(encoding="utf-8").strip() == layer.schema


# ── живой схемы нет ──────────────────────────────────────────────────────────

def test_no_live_schema_warns_and_leaves_cache(layer, make_client, cache, state, caplog):
    seed(layer)  # схема есть, но боевой не объявлена
    site = Site(make_client())
    alerts = Alerts()

    with caplog.at_level(logging.WARNING):
        assert run(layer.dsn, cache, state, site, alerts) is False

    assert len(cached_files(cache)) == 3
    assert not state.exists()
    assert site.calls == []
    assert any(r.levelno == logging.WARNING and "живой схемы" in r.getMessage()
               for r in caplog.records)


def test_force_without_live_schema_leaves_cache(layer, make_client, cache, state):
    """Сброс при лежащей базе снёс бы и копии, которые nginx отдаёт вместо 5xx."""
    seed(layer)
    site = Site(make_client())

    assert run(layer.dsn, cache, state, site, Alerts(), force=True) is False

    assert len(cached_files(cache)) == 3
    assert site.calls == []


def test_unreachable_database_warns_and_leaves_cache(cache, state, caplog):
    site = Site(client=None)
    alerts = Alerts()
    dead = "postgresql://nobody@127.0.0.1:1/none?connect_timeout=2"

    with caplog.at_level(logging.WARNING):
        assert run(dead, cache, state, site, alerts) is False

    assert len(cached_files(cache)) == 3
    assert not state.exists()
    assert site.calls == []
    assert any(r.levelno == logging.WARNING and "недоступна" in r.getMessage()
               for r in caplog.records)


# ── неудачный прогрев ────────────────────────────────────────────────────────

def test_many_non_200_alert_but_state_is_saved(layer, make_client, cache, state, caplog):
    seed(layer).go_live()
    site = Site(make_client(), broken={"/tg/first_tg_a", "/vk/first_vk"})
    alerts = Alerts()

    with caplog.at_level(logging.INFO):
        assert run(layer.dsn, cache, state, site, alerts) is False

    assert len(alerts.texts) == 1
    assert "не-200" in alerts.texts[0] and "2 из" in alerts.texts[0]
    assert any(r.levelno == logging.WARNING and "не-200" in r.getMessage()
               for r in caplog.records)
    assert state.read_text(encoding="utf-8").strip() == layer.schema

    # Следующий запуск с той же схемой: ни сброса, ни прогрева, ни алерта.
    (cache / "a" / "1b" / "fresh").write_bytes(b"y")
    site.calls.clear()
    assert run(layer.dsn, cache, state, site, alerts) is True
    assert site.calls == []
    assert len(alerts.texts) == 1
    assert len(cached_files(cache)) == 1


def _synthetic_site(total: int, broken: int):
    """Карта на `total` адресов, первые `broken` из них отвечают 500."""
    urls = [f"/tg/c{i}" for i in range(total)]
    bad = set(urls[:broken])
    index = ('<?xml version="1.0" encoding="UTF-8"?><sitemapindex '
             'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
             '<sitemap><loc>https://fomobase.ru/sitemap-channels-1.xml</loc></sitemap>'
             '</sitemapindex>').encode()
    urlset = ('<?xml version="1.0" encoding="UTF-8"?><urlset '
              'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
              + "".join(f"<url><loc>https://fomobase.ru{u}</loc></url>" for u in urls)
              + "</urlset>").encode()

    def fetch(path):
        if path == "/sitemap.xml":
            return 200, index
        if path == "/sitemap-channels-1.xml":
            return 200, urlset
        return (500, b"") if path in bad else (200, b"<html></html>")
    return fetch


@pytest.mark.parametrize("broken, alerted", [(2, False), (3, True)])
def test_alert_threshold_is_one_percent(layer, cache, state, broken, alerted):
    layer.go_live()
    alerts = Alerts()

    ok = run(layer.dsn, cache, state, _synthetic_site(200, broken), alerts)

    assert ok is (not alerted)
    assert bool(alerts.texts) is alerted


def test_unreadable_sitemap_alerts_and_keeps_state(layer, make_client, cache, state, caplog):
    seed(layer).go_live()
    site = Site(make_client(), broken={"/sitemap.xml"})
    alerts = Alerts()

    with caplog.at_level(logging.WARNING):
        assert run(layer.dsn, cache, state, site, alerts) is False

    assert len(alerts.texts) == 1 and "карт" in alerts.texts[0]
    assert cached_files(cache) == []
    assert state.read_text(encoding="utf-8").strip() == layer.schema
    assert site.calls == ["/sitemap.xml"]


def test_one_broken_nested_sitemap_alerts_but_others_are_warmed(
        layer, make_client, cache, state):
    seed(layer).go_live()
    site = Site(make_client(), broken={"/sitemap-channels-2.xml"})
    alerts = Alerts()

    assert run(layer.dsn, cache, state, site, alerts) is False

    assert len(alerts.texts) == 1 and "sitemap-channels-2.xml" in alerts.texts[0]
    assert "/tg/first_tg_a" in site.calls
    assert "/vk/first_vk" not in site.calls


# ── сброс не удался ──────────────────────────────────────────────────────────

def test_failed_reset_alerts_and_does_not_write_state(layer, make_client, tmp_path, state, caplog):
    seed(layer).go_live()
    site = Site(make_client())
    alerts = Alerts()

    with caplog.at_level(logging.WARNING):
        assert run(layer.dsn, tmp_path / "no-such-cache", state, site, alerts) is False

    assert len(alerts.texts) == 1 and "сброс" in alerts.texts[0]
    assert not state.exists(), "следующий запуск обязан повторить сброс"
    assert site.calls == []


def test_unlink_error_is_a_failed_reset(layer, make_client, cache, state, monkeypatch):
    seed(layer).go_live()
    site = Site(make_client())
    alerts = Alerts()

    def denied(path, *a, **kw):
        raise PermissionError(13, "Permission denied", str(path))
    monkeypatch.setattr(warmup.os, "unlink", denied)

    assert run(layer.dsn, cache, state, site, alerts) is False

    assert len(alerts.texts) == 1
    assert not state.exists()
    assert site.calls == []


# ── настоящий клиент: адрес, Host, User-Agent ────────────────────────────────

class _Recorder(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen: list = []

    def do_GET(self):
        type(self).seen.append((self.client_address[0], self.headers["Host"],
                                self.headers["User-Agent"], self.path))
        body = b"ok"
        self.send_response(200 if self.path != "/missing" else 404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_fetcher_goes_to_loopback_with_site_host_and_own_user_agent():
    _Recorder.seen = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    fetch = warmup.Fetcher(f"http://fomobase.ru:{port}", address="127.0.0.1")
    try:
        assert fetch("/tg/a") == (200, b"ok")
        assert fetch("/missing")[0] == 404
        assert fetch("/vk/b?x=1")[0] == 200
    finally:
        fetch.close()
        server.shutdown()
        server.server_close()

    assert [s[3] for s in _Recorder.seen] == ["/tg/a", "/missing", "/vk/b?x=1"]
    for address, host, agent, _ in _Recorder.seen:
        assert address == "127.0.0.1"
        assert host == f"fomobase.ru:{port}"
        assert agent == "FomobaseWarmup/1.0"


def test_fetcher_reports_refused_connection_as_status_0():
    fetch = warmup.Fetcher("http://fomobase.ru:1", address="127.0.0.1", timeout=2)
    try:
        status, _ = fetch("/")
    finally:
        fetch.close()
    assert status == 0


def test_cli_force_flag(monkeypatch):
    seen = {}

    def fake_run(settings, **kw):
        seen.update(kw)
        return True

    monkeypatch.setattr(warmup, "run", fake_run)
    monkeypatch.setenv("SHOWCASE_DSN", "postgresql://x@localhost/x")
    monkeypatch.setenv("STATE_DIRECTORY", "/var/lib/wow-showcase")
    assert warmup.main(["--force"]) == 0
    assert seen["force"] is True
    assert Path(seen["state_file"]).parent == Path("/var/lib/wow-showcase")
    assert warmup.main([]) == 0
    assert seen["force"] is False


# ── новый вид основной: сброс ждёт его файл ──────────────────────────────────

def front_file(path, schema):
    import sqlite3
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS meta (schema_name TEXT)")
        conn.execute("DELETE FROM meta")
        conn.execute("INSERT INTO meta VALUES (?)", (schema,))
    conn.close()


def test_open_front_waits_for_its_file(layer, cache, state, tmp_path, dsn):
    from app.settings import Settings
    seed(layer)
    schema = layer.go_live()
    live = warmup.live_schema(dsn)
    file = tmp_path / "front.sqlite"
    calls = []

    def fetch(path):
        calls.append(path)
        return 200, b'<urlset xmlns="x"><url><loc>https://fomobase.ru/tg</loc></url></urlset>'
    settings = Settings(dsn=dsn, front_open=True, front_file=str(file))
    # Файла нет, потом он под вчерашний дамп: кэш и состояние не тронуты.
    for old in (None, "dump_yesterday"):
        if old:
            front_file(file, old)
        assert warmup.run(settings, cache_dir=cache, state_file=state, fetch=fetch, alert=pytest.fail)
        assert not calls and warmup.read_state(state) != live
    front_file(file, live)
    assert warmup.run(settings, cache_dir=cache, state_file=state, fetch=fetch, alert=pytest.fail)
    assert "/tg" in calls and warmup.read_state(state) == live


def test_warmup_stops_at_the_limit(monkeypatch):
    monkeypatch.setattr(warmup, "WARM_LIMIT", 3)
    calls = []

    def fetch(path):
        calls.append(path)
        urls = "".join(f"<url><loc>https://fomobase.ru/tg/c{i}</loc></url>" for i in range(9))
        return 200, f'<urlset xmlns="x">{urls}</urlset>'.encode()
    assert warmup.warm(fetch, pytest.fail)
    assert calls == ["/sitemap.xml", "/tg/c0", "/tg/c1", "/tg/c2"] or sorted(calls[1:]) == ["/tg/c0", "/tg/c1", "/tg/c2"]
