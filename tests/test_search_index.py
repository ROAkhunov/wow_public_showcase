"""Сборщик файла поиска `deploy/search_index.py`: когда собирает и когда нет."""
import importlib.util
import sqlite3
from pathlib import Path

import pytest

from conftest import Layer

_SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "search_index.py"
_spec = importlib.util.spec_from_file_location("search_index", _SCRIPT)
builder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(builder)


@pytest.fixture
def alerts():
    return []


def seed(layer, count=3):
    for i in range(1, count + 1):
        layer.channel(i, "tg", f"channel_{i}")


def test_builds_once_per_schema(dsn, layer, tmp_path, alerts):
    seed(layer)
    layer.go_live()
    path = tmp_path / "deep" / "search.sqlite"
    assert builder.run(dsn, path, alert=alerts.append)
    assert builder.built_for(path) == layer.schema
    first = path.stat().st_ino
    assert builder.run(dsn, path, alert=alerts.append)
    assert path.stat().st_ino == first
    assert builder.run(dsn, path, force=True, alert=alerts.append)
    assert path.stat().st_ino != first
    assert not alerts and [p.name for p in path.parent.iterdir()] == ["search.sqlite"]


def test_passport_is_searchable(dsn, layer, tmp_path, alerts):
    """Канал находится по паспорту; дежурные слова читателей в индекс не идут."""
    seed(layer)
    with layer.conn.cursor() as cur:
        cur.execute("INSERT INTO public.channel_passport VALUES (2, 'Советы по аквариумам', "
                    "'Молодые взрослые 20-40 лет, интересуются рыбками', 'Тула', '2026-12-05')")
    layer.go_live()
    path = tmp_path / "search.sqlite"
    assert builder.run(dsn, path, alert=alerts.append)
    conn = sqlite3.connect(path)
    found = lambda q: [r[0] for r in conn.execute("SELECT rowid FROM f WHERE f MATCH ?", (q,))]
    assert found("аквариум*") == found("рыбками") == found("тула") == [2]
    assert found("молодые") == found("интерес*") == found("40") == []
    conn.close()


def test_builds_without_the_passport_table(dsn, layer, tmp_path, alerts):
    seed(layer)
    layer.go_live()
    with layer.conn.cursor() as cur:
        cur.execute("ALTER TABLE public.channel_passport RENAME TO channel_passport_away")
        try:
            assert builder.run(dsn, tmp_path / "search.sqlite", alert=alerts.append)
        finally:
            cur.execute("ALTER TABLE public.channel_passport_away RENAME TO channel_passport")
    assert not alerts


def test_new_schema_replaces_the_file(dsn, layer, tmp_path, alerts):
    seed(layer)
    layer.go_live()
    path = tmp_path / "search.sqlite"
    builder.run(dsn, path, alert=alerts.append)
    second = Layer(dsn, "dump_t61_next")
    try:
        seed(second, 5)
        second.go_live()
        assert builder.run(dsn, path, alert=alerts.append)
    finally:
        second.conn.close()
    assert builder.built_for(path) == "dump_t61_next"
    assert sqlite3.connect(path).execute("SELECT channels FROM meta").fetchone() == (5,)


def test_short_build_keeps_the_old_file(dsn, layer, tmp_path, alerts):
    seed(layer)
    layer.go_live(channels_total=100)
    path = tmp_path / "search.sqlite"
    path.write_bytes(b"old")
    assert not builder.run(dsn, path, alert=alerts.append)
    assert path.read_bytes() == b"old"
    assert len(alerts) == 1 and "3 каналов из 100" in alerts[0]
    assert not (tmp_path / "search.sqlite.tmp").exists()


def test_no_live_schema_is_not_an_alarm(dsn, tmp_path, alerts):
    path = tmp_path / "search.sqlite"
    assert not builder.run(dsn, path, alert=alerts.append)
    assert not alerts and not path.exists()


def test_file_of_another_version_is_rebuilt(dsn, layer, tmp_path, alerts):
    seed(layer)
    layer.go_live()
    path = tmp_path / "search.sqlite"
    builder.run(dsn, path, alert=alerts.append)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version=999")
    conn.commit()
    conn.close()
    assert builder.built_for(path) is None
    assert builder.run(dsn, path, alert=alerts.append)
    assert builder.built_for(path) == layer.schema


def test_empty_columns_do_not_break_the_build(dsn, layer, tmp_path, alerts):
    layer.channel(1, display_name=None, description=None, subscribers=None, views_organic=None,
                  ad_share_30d=None, url=None)
    layer.go_live()
    path = tmp_path / "search.sqlite"
    assert builder.run(dsn, path, alert=alerts.append)
    row = sqlite3.connect(path).execute("SELECT name, name_norm FROM ch").fetchone()
    assert row == ("example_channel", "example channel")


def test_ad_contacts_hidden_by_the_card_are_not_searchable(dsn, layer, tmp_path, alerts):
    layer.channel(1, description="Дача и огород. Реклама: @secret_manager")
    layer.go_live()
    path = tmp_path / "search.sqlite"
    assert builder.run(dsn, path, alert=alerts.append)

    def hits(word):
        return sqlite3.connect(path).execute(
            "SELECT count(*) FROM f WHERE f MATCH ?", (word,)).fetchone()[0]
    assert (hits("огород"), hits("secret"), hits("manager")) == (1, 0, 0)
