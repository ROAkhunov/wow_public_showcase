#!/usr/bin/env python3
"""Сборка файла поиска после смены боевой схемы дампа.

Раз в 5 минут (`wow-showcase-search.timer`) сверяет живую схему из
`public.build_meta` со схемой, записанной в самом файле. Та же — ничего не
делает. Новая, файла нет или он другой версии — читает каналы серверным
курсором, собирает файл рядом и подменяет атомарно: поиск ни на миг не видит
половину индекса.

Собралось меньше 90 % каналов от `build_meta.channels_total` — подмены нет,
работает прежний файл, а в notify.sh уходит алерт (не чаще раза в неделю).

`--force` — пересобрать без сверки схемы: после правки нормализации или весов.
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg2  # noqa: E402

from app.format import strip_ad_contacts  # noqa: E402
from app.search import FORMAT, INDEXES, TABLES, normalize, weight, words  # noqa: E402

NOTIFY = "/opt/scripts/notify.sh"
#: доля каналов дампа, меньше которой файл считается недособранным.
FLOOR = 0.9
BATCH = 2000
#: длиннее описание не индексируется: дальше идут списки ссылок и хэштегов.
MAX_DESCRIPTION = 1000

log = logging.getLogger("search-index")

SELECT = """
    SELECT c.id, c.platform, c.username_lower, c.url, c.display_name,
           left(c.description, {limit}) AS description,
           c.subscribers, c.views_organic, c.ad_share_30d, c.adv_total,
           c.blogger_has_siblings,
           CASE WHEN c.is_local THEN c.city END AS city,
           CASE WHEN c.is_local THEN c.city_slug END AS city_slug,
           t.names, t.slugs, {passport}
    FROM "{schema}".channel c
    LEFT JOIN (SELECT channel_id, string_agg(category_name, ' ') AS names,
                      '|' || string_agg(category_slug, '|') || '|' AS slugs
               FROM "{schema}".channel_category GROUP BY channel_id) t ON t.channel_id = c.id
    {join}
"""
#: паспорт канала (`public.channel_passport`) — пятое поле индекса.
PASSPORT = "p.about, p.readers, p.geo"
PASSPORT_JOIN = "LEFT JOIN public.channel_passport p ON p.channel_id = c.id"


def notify(text: str) -> None:
    try:
        result = subprocess.run(
            [NOTIFY, "--tag", "showcase", "--cooldown", "showcase_search_index", "7", text],
            capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        log.error("Поиск: алерт не отправлен (%s): %s", exc, text)
        return
    if result.returncode != 0:
        log.error("Поиск: алерт не отправлен, notify.sh код %s: %s",
                  result.returncode, (result.stderr or "").strip())


def built_for(path: Path) -> str | None:
    """Схема, по которой собран файл; None, если файла нет или он негодный."""
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro&immutable=1", uri=True)
        try:
            if conn.execute("PRAGMA user_version").fetchone()[0] != FORMAT:
                return None
            row = conn.execute("SELECT schema_name FROM meta").fetchone()
            return row[0] if row else None
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def _youtube_id(platform: str, url: str | None) -> str | None:
    """Идентификатор `UC…` из ссылки: по нему канал ищут, скопировав адрес."""
    if platform != "yt" or not url or "/channel/" not in url:
        return None
    return url.rsplit("/channel/", 1)[1].split("/")[0].split("?")[0].lower() or None


#: дежурные слова строки «Кто читает»: они есть почти у всех, и по «для молодых
#: мам» находился бы любой канал о мамах с молодыми читателями.
_COMMON = re.compile(r"^(?:интерес|взросл|молод|мужчин|женщин|люб(?:ител|ящ)|пользовател|аудитор|"
                     r"возраст|преимуществен|русскоязычн|жител|оба|пола?|лет|год|все|\d+$)")


def _readers(text: str | None) -> str:
    return " ".join(w for w in words(text) if not _COMMON.match(w))


def fill(out: sqlite3.Connection, rows, removed: set[int] = frozenset()) -> int:
    # Рекламные контакты карточка из описания убирает, поэтому и найти по ним нельзя.
    count = 0
    for (cid, platform, uname, url, name, description, subs, views, ads, adv_total,
         siblings, city, city_slug, names, slugs, about, readers, geo) in rows:
        if cid in removed:
            continue
        shown = name or uname
        out.execute(
            "INSERT INTO ch VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, platform, uname, _youtube_id(platform, url), shown,
             " ".join(words(shown)), subs, views, ads, adv_total, int(siblings),
             city_slug, slugs or "", weight(subs)))
        out.execute(
            "INSERT INTO f (rowid, uname, name, topics, descr, extra) VALUES (?, ?, ?, ?, ?, ?)",
            (cid, normalize(uname), normalize(name),
             normalize(" ".join(filter(None, (names, city)))), normalize(strip_ad_contacts(description or "")),
             normalize(" ".join(filter(None, (about, _readers(readers), geo))))))
        count += 1
    return count


def build(conn, schema: str, built_at, path: Path) -> int:
    """Собрать файл `path` по схеме. Возвращает число каналов."""
    path.unlink(missing_ok=True)
    out = sqlite3.connect(path)
    try:
        # Файл временный: оборвалась сборка — он выбрасывается, журнал не нужен.
        out.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; "
                          "PRAGMA cache_size=-32000;" + TABLES)
        out.execute("BEGIN")
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.channel_passport') IS NOT NULL")
            has = cur.fetchone()[0]
            cur.execute("SELECT to_regclass('public.channel_removed') IS NOT NULL")
            removed = set()
            if cur.fetchone()[0]:
                cur.execute("SELECT channel_id FROM public.channel_removed")
                removed = {cid for cid, in cur.fetchall()}
        with conn.cursor("search_index") as cur:
            cur.itersize = BATCH
            cur.execute(SELECT.format(
                schema=schema.replace('"', ""), limit=MAX_DESCRIPTION,
                passport=PASSPORT if has else "NULL, NULL, NULL", join=PASSPORT_JOIN if has else ""))
            count = fill(out, cur, removed)
        out.execute("INSERT INTO meta VALUES (?, ?, ?)", (schema, str(built_at), count))
        out.execute("COMMIT")
        out.executescript(INDEXES)
        out.execute("INSERT INTO f (f) VALUES ('optimize')")
        out.commit()
        out.execute("ANALYZE")
        out.execute(f"PRAGMA user_version={FORMAT}")
        out.commit()
    finally:
        out.close()
    return count


def run(dsn: str, path: Path, *, force: bool = False, alert=notify) -> bool:
    """Один запуск. True — делать было нечего или файл подменён."""
    started = time.monotonic()
    temp = path.with_name(path.name + ".tmp")
    try:
        conn = psycopg2.connect(dsn)
    except psycopg2.Error as exc:
        log.warning("Поиск: база витрины недоступна (%s)", str(exc).strip()[:200])
        return False
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            cur.execute("SELECT schema_name, built_at, channels_total "
                        "FROM public.build_meta WHERE is_live")
            live = cur.fetchone()
        if not live:
            log.warning("Поиск: в build_meta нет живой схемы, файл не трогаю")
            return False
        schema, built_at, expected = live
        if not force and built_for(path) == schema:
            return True
        path.parent.mkdir(parents=True, exist_ok=True)
        count = build(conn, schema, built_at, temp)
        if not count or count < (expected or 0) * FLOOR:
            alert(f"Поиск витрины: в индекс попало {count} каналов из {expected}, "
                  "файл не подменён, работает прежний")
            return False
        os.chmod(temp, 0o644)
        os.replace(temp, path)
        log.info("Поиск: %s, каналов %d, %.1f МБ, %.0f с", schema, count,
                 path.stat().st_size / 2**20, time.monotonic() - started)
        return True
    except (psycopg2.Error, sqlite3.Error, OSError) as exc:
        log.exception("Поиск: сборка не удалась")
        alert(f"Поиск витрины: сборка индекса не удалась ({type(exc).__name__}), "
              "работает прежний файл")
        return False
    finally:
        temp.unlink(missing_ok=True)
        conn.close()


def main(argv: list[str] | None = None) -> int:
    from dotenv import load_dotenv

    from app.settings import from_env

    parser = argparse.ArgumentParser(description="Сборка файла поиска витрины")
    parser.add_argument("--force", action="store_true", help="пересобрать без сверки схемы")
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = from_env()
    return 0 if run(settings.dsn, Path(settings.search_index), force=args.force) else 1


if __name__ == "__main__":
    sys.exit(main())
