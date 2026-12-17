"""Всплеск запросов не превращается в пятисотки (решение CEO 17.12.2026).

На проде 11–16.12 было 182 ответа 500 «connection pool exhausted»: краулеры
(ClaudeBot до ~660 запросов в минуту, ChatGPT-User) приходили пачками, страниц
одновременно рисовалось больше, чем соединений в пуле, и лишний запрос падал
сразу, не дождавшись свободного соединения. Робот, получивший 500, страницу не
цитирует и не индексирует.

Правило шва 3: запрос, которому не хватило соединения, ждёт его; не дождался за
отведённое время — честный 503 с Retry-After (краулер вернётся), а не 500.
"""
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.settings import from_env

pytestmark = pytest.mark.integration

BURST = 24


def burst(client, path: str, n: int = BURST) -> list:
    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(lambda _: client.get(path), range(n)))


@pytest.fixture
def live(layer):
    layer.channel(1, "tg", "alpha", subscribers=1000)
    layer.go_live()
    return layer


def test_burst_bigger_than_pool_waits_instead_of_500(make_client, live):
    client = make_client(pool_max=2)
    codes = [r.status_code for r in burst(client, "/tg/alpha")]
    assert codes == [200] * BURST


def test_burst_on_catalog_waits_instead_of_500(make_client, live):
    client = make_client(pool_max=2)
    codes = [r.status_code for r in burst(client, "/")]
    assert codes == [200] * BURST


def test_no_wait_left_gives_503_with_retry_after_never_500(make_client, live):
    client = make_client(pool_max=1, pool_wait=0.0)
    responses = burst(client, "/tg/alpha")
    codes = {r.status_code for r in responses}
    assert 500 not in codes
    assert codes <= {200, 503}
    for r in responses:
        if r.status_code == 503:
            assert r.headers.get("retry-after", "").isdigit()


def test_pool_size_and_wait_come_from_env(monkeypatch):
    monkeypatch.setenv("SHOWCASE_DSN", "postgresql://u@localhost/db")
    monkeypatch.setenv("SHOWCASE_POOL_MAX", "12")
    monkeypatch.setenv("SHOWCASE_POOL_WAIT", "3.5")
    settings = from_env()
    assert settings.pool_max == 12
    assert settings.pool_wait == 3.5


def test_pool_defaults_without_env(monkeypatch):
    monkeypatch.setenv("SHOWCASE_DSN", "postgresql://u@localhost/db")
    monkeypatch.delenv("SHOWCASE_POOL_MAX", raising=False)
    monkeypatch.delenv("SHOWCASE_POOL_WAIT", raising=False)
    settings = from_env()
    assert settings.pool_max == 8
    assert settings.pool_wait == 10.0


@pytest.mark.parametrize("raw", ["0", "-3", "abc", ""])
def test_bad_pool_size_in_env_falls_back_to_default(monkeypatch, raw):
    monkeypatch.setenv("SHOWCASE_DSN", "postgresql://u@localhost/db")
    monkeypatch.setenv("SHOWCASE_POOL_MAX", raw)
    assert from_env().pool_max == 8
