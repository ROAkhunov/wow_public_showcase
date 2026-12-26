#!/usr/bin/env python3
"""Сборка файла нового фронта после смены боевой схемы дампа.

Устроено как `deploy/search_index.py`: раз в 5 минут сверяет живую схему со
схемой в файле, собирает новый файл рядом и подменяет атомарно. Каналов меньше
90 % — подмены нет, в notify.sh уходит алерт.

Откуда данные:
  * база витрины (`SHOWCASE_DSN`) — каналы, темы, города, рекламодатели, паспорта;
  * база сборщика (`FRONT_COLLECTOR_DSN`, роль только на чтение трёх таблиц) —
    чей рекламный пост. В дампе этой связи нет. Базы сборщика нет или она не
    отвечает — файл собирается без подписей у постов, в лог уходит warning.

Правила сборщика (`showcase/builder.py`) повторяются: размещения с источником
`campaign_placement` не берутся, предприниматели (ИНН из 12 цифр) не попадают в
файл ни именем, ни ИНН.

Временное место этих расчётов: в плане вынос в сам сборщик.
"""
from __future__ import annotations

import argparse
import fcntl
import logging
import os
import re
import sqlite3
import subprocess
import sys
import time
from array import array
from datetime import timedelta
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg2  # noqa: E402

from app import texts as tx  # noqa: E402
from app.format import channel_name  # noqa: E402
from app.search import normalize  # noqa: E402
from app.v2.store import FORMAT, INDEXES, RANK_FROM, TABLES  # noqa: E402

NOTIFY = "/opt/scripts/notify.sh"
FLOOR = 0.9
BATCH = 2000
#: окно рекламодателей, как в сборщике.
WINDOW_DAYS = 180
#: в карточке посты за 30 дней: старше подписи не нужны.
POST_DAYS = 35
#: просмотры рекламы показываем, только когда рекламных постов хватает и среди них есть
#: маркированные: признак рекламы без рекламодателя часто ошибается.
AD_POSTS_FROM = 3
ADULT = "18"
#: точка истории собирает замеры за столько дней до своей даты (шаг сборщика).
HISTORY_STEP_DAYS = 14
#: история короче — «за 90 дней» про неё сказать нельзя.
MIN_SPAN = 70
#: доля и прирост от горстки подписчиков дают тысячи процентов и встают первыми в сортировке.
MIN_BASE = 100
#: прирост за этими пределами — смена канала под тем же адресом, а не рост.
SANE_GROWTH = (-95, 1000)
#: медиана по двум-трём каналам ничего не говорит о теме или городе.
MEDIAN_FROM = 5
#: границы разбивки по размеру: до 10 тыс., до 100 тыс., больше.
SIZES = (10_000, 100_000)
#: близких тем на странице и сколько общих каналов для этого нужно.
NEAR_TOPICS, NEAR_FROM = 4, 10
#: рядом с front.sqlite: каналы, у которых карточка WOWBLOGGER чужая. Строка «площадка/адрес», после # пояснение.
#: Кнопки заказа у них нет. В репозиторий список не класть: там настоящие каналы.
WRONG_CARDS = "wow_wrong.txt"
COMPANY_INN = re.compile(r"\d{10}")

log = logging.getLogger("front-build")

CHANNELS = """
    SELECT c.id, c.platform, c.username_lower, c.username, c.display_name,
           c.avatar_file, c.blogger_id, c.wowblogger_slug,
           CASE WHEN h.point_date - {step} > coalesce(c.stats_scraped_at, 'epoch')::date THEN h.subscribers ELSE c.subscribers END,
           c.views_organic, CASE WHEN c.ads_30d >= {ad_posts} AND c.adv_total > 0 THEN c.views_ad END, c.coverage_ratio,
           -- Прирост «за 90 дней» по истории за месяц был бы тем же приростом за месяц.
           CASE WHEN h.point_date - h.since < {span} THEN NULL ELSE c.growth_90d END, c.growth_28d, c.subs_delta_28d, c.adv_total, c.adv_returning,
           CASE WHEN c.is_local THEN c.city END, CASE WHEN c.is_local THEN c.city_slug END,
           t.slugs, pl.slug, {passport}
    FROM "{schema}".channel c
    LEFT JOIN (SELECT channel_id, array_agg(category_slug::text ORDER BY category_name) AS slugs
               FROM "{schema}".channel_category GROUP BY channel_id) t ON t.channel_id = c.id
    LEFT JOIN (SELECT channel_id, min(category_slug) AS slug FROM "{schema}".channel_place
               WHERE compare AND category_slug <> '' GROUP BY channel_id) pl ON pl.channel_id = c.id
    -- Молчащий канал сборщик переносит из прошлой сборки вместе со старым числом подписчиков,
    -- а история у него свежая: шапка карточки спорила бы с графиком.
    LEFT JOIN (SELECT DISTINCT ON (channel_id) channel_id, point_date, subscribers, min(point_date) OVER (PARTITION BY channel_id) AS since
               FROM "{schema}".channel_history ORDER BY channel_id, point_date DESC) h ON h.channel_id = c.id
    {join}
"""
POSTS = """
    SELECT p.social_account_id, p.platform_post_id, p.url,
           CASE WHEN p.source IS DISTINCT FROM 'mxstat' THEN nullif(p.views, 0) END, p.posted_at, a.inn
    FROM post_advertisers pa
    JOIN posts p ON p.id = pa.post_id
    JOIN advertisers a ON a.id = pa.advertiser_id
    WHERE p.posted_at > %s AND length(a.inn) = 10 AND coalesce(pa.source, '') <> 'campaign_placement'
"""


def notify(text: str) -> None:
    try:
        result = subprocess.run(
            [NOTIFY, "--tag", "showcase", "--cooldown", "showcase_front_build", "7", text],
            capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        log.error("Новый фронт: алерт не отправлен (%s): %s", exc, text)
        return
    if result.returncode != 0:
        log.error("Новый фронт: алерт не отправлен, код %s", result.returncode)


def built_for(path: Path) -> str | None:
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


def _columns(conn, table: str) -> set[str]:
    schema, name = table.split(".")
    with conn.cursor() as cur:
        cur.execute("SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = %s", (schema, name))
        return {r[0] for r in cur.fetchall()}


class Norms:
    """Копит показатели групп каналов и пишет их медианы."""

    FIELDS = ("views", "views_ad", "rate", "g28")

    def __init__(self):
        self.groups: dict[tuple[str, str, str], dict] = {}

    def add(self, keys, *, subs, adv, **values):
        for key in keys:
            g = self.groups.get(key)
            if g is None:
                g = self.groups[key] = dict(channels=0, ads=0, big=0, mid=0, small=0, audience=0,
                                           **{f: array("d") for f in self.FIELDS})
            g["channels"] += 1
            g["ads"] += adv > 0
            if subs is not None:
                g["audience"] += subs
                g["big" if subs >= SIZES[1] else "mid" if subs >= SIZES[0] else "small"] += 1
            if (subs or 0) >= RANK_FROM:
                for f in self.FIELDS:
                    if values[f] is not None:
                        g[f].append(values[f])

    def rows(self, companies: dict, ips: dict):
        for key, g in self.groups.items():
            growth = g["g28"]
            ip = ips.get(key, (None, None))
            yield (*key, g["channels"], *(median(g[f]) if len(g[f]) >= MEDIAN_FROM else None for f in self.FIELDS),
                   100 * sum(v > 0 for v in growth) / len(growth) if len(growth) >= MEDIAN_FROM else None,
                   100 * g["ads"] / g["channels"], companies.get(key, 0), *ip, g["big"], g["mid"], g["small"],
                   g["audience"])


def _growth(value, subs) -> float | None:
    """Прирост, которому можно верить: база не меньше сотни и без подмены канала."""
    if value is None or subs is None or not SANE_GROWTH[0] <= value <= SANE_GROWTH[1]:
        return None
    return float(value) if subs / (1 + float(value) / 100) >= MIN_BASE else None


def wrong_cards(folder: Path) -> set[tuple[str, str]]:
    try:
        lines = (folder / WRONG_CARDS).read_text("utf-8").splitlines()
    except FileNotFoundError:
        return set()
    pairs = (line.split("#")[0].strip().lower().partition("/") for line in lines)
    return {(platform, uname) for platform, _, uname in pairs if uname}


def removed_ids(conn) -> set[int]:
    """Каналы, которых на сайте быть не должно (`public.channel_removed`)."""
    if not _columns(conn, "public.channel_removed"):
        return set()
    with conn.cursor() as cur:
        cur.execute("SELECT channel_id FROM public.channel_removed")
        return {cid for cid, in cur.fetchall()}


def _tier(slug, adv: int) -> int:
    """0 — можно заказать и рекламу находили, 1 — можно заказать, 2 — заказ у владельца."""
    return 2 if not slug else 0 if adv else 1


def fill_channels(out: sqlite3.Connection, rows, topics: dict[str, str],
                  wrong: set[tuple[str, str]] = frozenset(), removed: set[int] = frozenset()) -> tuple[int, int, Norms]:
    norms, count, known = Norms(), 0, 0
    for (cid, platform, uname, username, name, avatar, blogger, slug, subs, views, views_ad,
         rate, g90, g28, d28, adv, ret, city, city_slug, slugs, main, about, readers, geo, advertised) in rows:
        if cid in removed:
            continue
        if (platform, uname) in wrong:
            slug = None
        slugs = [s for s in slugs or [] if s in topics]
        topic = main if main in topics else slugs[0] if slugs else None
        adv, subs = adv or 0, subs or None          # ноль подписчиков: площадка скрыла число
        g90, g28 = _growth(g90, subs), _growth(g28, subs)
        d28 = d28 if g28 is not None else None
        rate = rate if views is not None and (subs or 0) >= MIN_BASE else None
        out.execute(f"INSERT INTO ch VALUES ({','.join('?' * 26)})",
                    (cid, platform, uname, username, channel_name(name, username), avatar, blogger, slug or None,
                     0, subs, views, views_ad, rate, g90, g28, d28, adv, ret or 0, city, city_slug,
                     topics.get(topic), topic, int(ADULT in slugs), int(bool(about)), _tier(slug, adv), None))
        if about:
            out.execute("INSERT INTO txt VALUES (?, ?, ?, ?, ?, ?)",
                        (cid, about, readers, geo, advertised, normalize(advertised) or None))
        out.executemany("INSERT OR IGNORE INTO cc VALUES (?, ?)", [(s, cid) for s in slugs])
        places = [("all", "")] + [("topic", s) for s in dict.fromkeys(slugs)]
        if city_slug:
            places.append(("city", city_slug))
        norms.add([(kind, key, pf) for kind, key in places for pf in ("", platform)],
                  subs=subs, adv=adv, views=views, views_ad=views_ad, rate=rate, g28=g28)
        count += 1
        known += bool(slugs)
    return count, known, norms


def fill_links(out: sqlite3.Connection, conn) -> int:
    """«+ ещё» у площадки: тот же автор ведёт канал в другой соцсети. Связи наши
    (`channel_near`), профиль WOWBLOGGER не источник (решение CEO 25.12.2026)."""
    if "links" not in _columns(conn, "public.channel_near"):
        return 0
    platform = dict(out.execute("SELECT id, platform FROM ch"))
    with conn.cursor() as cur:
        cur.execute("SELECT channel_id, links FROM public.channel_near WHERE links <> '{}'")
        found = [(cid,) for cid, links in cur.fetchall() if cid in platform
                 and any(platform.get(i, platform[cid]) != platform[cid] for i in links)]
    out.executemany("UPDATE ch SET siblings = 1 WHERE id = ?", found)
    return len(found)


def fill_near_topics(out: sqlite3.Connection) -> None:
    """Близость тем: общие каналы, делённые на корень из произведения размеров.
    Без поправки у каждой темы ближайшими были бы самые большие."""
    size = {s: n for s, n in out.execute("SELECT slug, count(*) FROM cc GROUP BY slug") if n >= 20 and s != ADULT}
    near: dict[str, list] = {}
    for a, b, n in out.execute("SELECT a.slug, b.slug, count(*) FROM cc a JOIN cc b ON b.id = a.id "
                               "AND b.slug <> a.slug GROUP BY a.slug, b.slug"):
        if n >= NEAR_FROM and a in size and b in size:
            near.setdefault(a, []).append((-n / (size[a] * size[b]) ** 0.5, b))
    out.executemany("INSERT INTO topic_near VALUES (?, ?, ?)",
                    ((a, i, b) for a, found in near.items() for i, (_, b) in enumerate(sorted(found)[:NEAR_TOPICS])))


def fill_companies(out: sqlite3.Connection, conn, schema: str) -> None:
    """Компании дампа и каналы, где нашли их рекламу. Только ИНН из 10 цифр."""
    kinds = {}
    if "kind" in _columns(conn, "public.company_kind"):
        with conn.cursor() as cur:
            cur.execute("SELECT inn, kind FROM public.company_kind WHERE kind IS NOT NULL")
            kinds = dict(cur.fetchall())
    seen: dict[str, tuple] = {}
    with conn.cursor("front_advertisers") as cur:
        cur.itersize = BATCH
        cur.execute(f"""SELECT channel_id, inn, ogrn, label, placements_count, visits, last_placed_at
                        FROM "{schema}".channel_advertiser
                        WHERE inn IS NOT NULL AND entity_type IS DISTINCT FROM 'fl'""")
        for cid, inn, ogrn, label, placements, visits, last_at in cur:
            inn = inn.strip()
            if not COMPANY_INN.fullmatch(inn):
                continue
            seen.setdefault(inn, (ogrn, tx.company(label)))
            out.execute("INSERT INTO placement VALUES (?, ?, ?, ?, ?, NULL, NULL) "
                        "ON CONFLICT DO UPDATE SET placements = placements + excluded.placements, "
                        "visits = max(visits, excluded.visits), last_at = max(last_at, excluded.last_at)",
                        (inn, cid, placements, visits, last_at.isoformat() if last_at else None))
    out.execute("CREATE TEMP TABLE tot AS SELECT inn, count(*) AS c, sum(placements) AS p, max(last_at) AS l "
                "FROM placement GROUP BY inn")
    for inn, c, p, last_at in out.execute("SELECT * FROM tot").fetchall():
        ogrn, name = seen[inn]
        out.execute("INSERT INTO company VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (inn, ogrn, name, normalize(name), kinds.get(inn), c, p, last_at))


def fill_posts(out: sqlite3.Connection, dsn: str, built_at) -> int:
    """Чей рекламный пост: из базы сборщика. Канал или компания не из файла — мимо."""
    conn = psycopg2.connect(dsn, connect_timeout=10)
    try:
        conn.set_session(readonly=True)
        last: dict[tuple[str, int], tuple] = {}
        views: dict[tuple[str, int], array] = {}
        count = 0
        known = {(i, c) for i, c in out.execute("SELECT inn, id FROM placement")}
        fresh = built_at - timedelta(days=POST_DAYS)
        with conn.cursor() as cur:
            cur.execute("SET statement_timeout = '10min'")
        with conn.cursor("front_posts") as cur:
            cur.itersize = BATCH
            cur.execute(POSTS, (built_at - timedelta(days=WINDOW_DAYS),))
            for cid, post_id, url, seen, posted_at, inn in cur:
                key = (inn, cid)
                if key not in known:
                    continue
                if seen:
                    views.setdefault(key, array("q")).append(seen)
                if key not in last or posted_at > last[key][0]:
                    last[key] = (posted_at, url if (url or "").startswith("https://") else None)
                if posted_at > fresh:
                    out.execute("INSERT OR IGNORE INTO post_company VALUES (?, ?, ?)", (cid, post_id, inn))
                    count += 1
        out.executemany("UPDATE placement SET url = ?, views = ? WHERE inn = ? AND id = ?",
                        ((url, int(median(views[k])) if k in views else None, *k)
                         for k, (_, url) in last.items()))
        return count
    finally:
        conn.close()


def fill_norms(out: sqlite3.Connection, conn, schema: str, norms: Norms) -> None:
    companies = {}
    # Без индекса по каналу соединение с темами перебирало бы весь список тем на каждое размещение.
    out.execute("CREATE INDEX cc_id ON cc (id)")
    out.execute("ANALYZE")
    for kind, sql in (
            ("all", "SELECT '', ch.platform, p.inn FROM placement p JOIN ch USING (id)"),
            ("topic", "SELECT cc.slug, ch.platform, p.inn FROM placement p JOIN ch USING (id) JOIN cc USING (id)"),
            ("city", "SELECT ch.city_slug, ch.platform, p.inn FROM placement p JOIN ch USING (id) "
                     "WHERE ch.city_slug IS NOT NULL")):
        for slug, pf, n in out.execute(
                f"WITH t(a, b, c) AS ({sql}) SELECT a, b, count(DISTINCT c) FROM t GROUP BY a, b"):
            companies[(kind, slug, pf)] = n
        for slug, n in out.execute(f"WITH t(a, b, c) AS ({sql}) SELECT a, count(DISTINCT c) FROM t GROUP BY a"):
            companies[(kind, slug, "")] = n
    ips = {}
    with conn.cursor() as cur:
        cur.execute(f"""SELECT platform, category_slug, city_slug, ip_count, ip_channels
                        FROM "{schema}".landing_stats WHERE category_slug = '' OR city_slug = ''""")
        for pf, topic, city, n, channels in cur.fetchall():
            kind, slug = ("topic", topic) if topic else ("city", city) if city else ("all", "")
            ips[(kind, slug, pf)] = (n, channels)
    fill_near_topics(out)
    out.execute("DROP INDEX cc_id")
    out.executemany("INSERT INTO norm VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", norms.rows(companies, ips))


def build(conn, schema: str, built_at, path: Path, collector: str | None = None) -> int:
    path.unlink(missing_ok=True)
    schema = schema.replace('"', "")
    out = sqlite3.connect(path)
    try:
        out.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; "
                          "PRAGMA cache_size=-32000; PRAGMA temp_store=FILE;" + TABLES)
        out.execute("BEGIN")
        with conn.cursor() as cur:
            cur.execute(f"""SELECT category_slug, min(category_name) FROM "{schema}".section
                            WHERE platform = '' AND category_slug <> '' GROUP BY 1""")
            topics = {slug: name for slug, name in cur.fetchall() if name}
            cur.execute(f"""SELECT category_slug, min(category_name) FROM "{schema}".channel_category GROUP BY 1""")
            topics = dict(cur.fetchall()) | topics
            cur.execute(f'SELECT city_slug, name, name_gen FROM "{schema}".city')
            cities = cur.fetchall()
        out.executemany("INSERT INTO topic VALUES (?, ?)", topics.items())
        out.executemany("INSERT INTO city VALUES (?, ?, ?)", cities)

        have = _columns(conn, "public.channel_passport")
        passport = ", ".join(f"p.{c}" if c in have else "NULL" for c in ("about", "readers", "geo", "advertised"))
        with conn.cursor("front_channels") as cur:
            cur.itersize = BATCH
            cur.execute(CHANNELS.format(
                schema=schema, ad_posts=AD_POSTS_FROM, step=HISTORY_STEP_DAYS, span=MIN_SPAN, passport=passport,
                join="LEFT JOIN public.channel_passport p ON p.channel_id = c.id" if have else ""))
            count, known, norms = fill_channels(out, cur, topics, wrong_cards(path.parent), removed_ids(conn))
        # Порядок выдачи: сначала с заказом и рекламодателями, внутри по просмотрам.
        out.execute("CREATE TEMP TABLE o AS SELECT id, row_number() OVER (ORDER BY tier, views IS NULL, "
                    "views DESC, subs IS NULL, subs DESC, id) AS n FROM ch")
        out.execute("CREATE UNIQUE INDEX temp.o_id ON o (id)")
        out.execute("UPDATE ch SET ord = (SELECT n FROM o WHERE o.id = ch.id)")
        log.info("Новый фронт: каналов %d", count)
        log.info("Новый фронт: каналов с другими соцсетями %d", fill_links(out, conn))
        fill_companies(out, conn, schema)
        out.execute("DELETE FROM placement WHERE id NOT IN (SELECT id FROM ch)")
        if collector:
            try:
                log.info("Новый фронт: рекламных постов с компанией %d", fill_posts(out, collector, built_at))
            except psycopg2.Error as exc:
                log.warning("Новый фронт: база сборщика не прочитана (%s), посты без подписей",
                            str(exc).strip()[:200])
        else:
            log.warning("Новый фронт: FRONT_COLLECTOR_DSN не задан, посты без подписей")
        fill_norms(out, conn, schema, norms)
        out.execute("INSERT INTO meta VALUES (?, ?, ?, ?)", (schema, built_at.isoformat(), count, known))
        out.execute("COMMIT")
        out.executescript(INDEXES)
        out.execute("ANALYZE")
        out.execute(f"PRAGMA user_version={FORMAT}")
        out.commit()
    finally:
        out.close()
    return count


def run(dsn: str, path: Path, *, collector: str | None = None, force: bool = False, alert=notify) -> bool:
    """Один запуск. True — делать было нечего или файл подменён.

    Таймер ходит каждые пять минут и мог бы удалить временный файл ручной сборки, поэтому вторая сборка уступает первой."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.info("Новый фронт: другая сборка уже идёт")
            return not force
        return _run(dsn, path, collector, force, alert)


def _run(dsn: str, path: Path, collector: str | None, force: bool, alert) -> bool:
    started = time.monotonic()
    temp = path.with_name(path.name + ".tmp")
    try:
        conn = psycopg2.connect(dsn)
    except psycopg2.Error as exc:
        log.warning("Новый фронт: база витрины недоступна (%s)", str(exc).strip()[:200])
        return False
    try:
        # Один снимок на всю сборку: сборщик может сменить живую схему посередине.
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ")
        with conn.cursor() as cur:
            cur.execute("SELECT schema_name, built_at, channels_total FROM public.build_meta WHERE is_live")
            live = cur.fetchone()
        if not live:
            log.warning("Новый фронт: в build_meta нет живой схемы, файл не трогаю")
            return False
        schema, built_at, expected = live
        if not force and built_for(path) == schema:
            return True
        count = build(conn, schema, built_at, temp, collector)
        if not count or count < (expected or 0) * FLOOR:
            alert(f"Новый фронт витрины: в файл попало {count} каналов из {expected}, работает прежний")
            return False
        os.chmod(temp, 0o644)
        os.replace(temp, path)
        log.info("Новый фронт: %s, каналов %d, %.1f МБ, %.0f с", schema, count,
                 path.stat().st_size / 2**20, time.monotonic() - started)
        return True
    except (psycopg2.Error, sqlite3.Error, OSError) as exc:
        log.exception("Новый фронт: сборка не удалась")
        alert(f"Новый фронт витрины: сборка не удалась ({type(exc).__name__}), работает прежний файл")
        return False
    finally:
        temp.unlink(missing_ok=True)
        conn.close()


def main(argv: list[str] | None = None) -> int:
    from dotenv import load_dotenv

    from app.settings import from_env

    parser = argparse.ArgumentParser(description="Сборка файла нового фронта витрины")
    parser.add_argument("--force", action="store_true", help="пересобрать без сверки схемы")
    parser.add_argument("--quiet", action="store_true", help="пробная сборка: без алерта в notify.sh")
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = from_env()
    return 0 if run(settings.dsn, Path(settings.front_file), collector=os.getenv("FRONT_COLLECTOR_DSN"),
                    force=args.force, alert=log.error if args.quiet else notify) else 1


if __name__ == "__main__":
    sys.exit(main())
