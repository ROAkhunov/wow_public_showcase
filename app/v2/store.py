"""Файл `front.sqlite`: всё, что показывают списки нового фронта.

Собирает его `deploy/front_build.py` после каждой новой сборки дампа, здесь
только чтение. Postgres у нового фронта остаётся одной карточке канала: подбор,
рейтинги, темы, города и рекламодатели соединений с базой не занимают.

Правило сервиса прежнее: страница ничего не вычисляет. Медианы, порядок выдачи
и сводки по компаниям посчитаны при сборке файла.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

from app.settings import PLATFORMS
from app.v2.query import SORT_COLUMNS, Query

#: версия устройства файла. Поменялись таблицы — поднять, сборщик пересоберёт.
FORMAT = 4

TABLES = """
CREATE TABLE meta (schema_name TEXT NOT NULL, built_at TEXT NOT NULL, channels INTEGER NOT NULL,
                   topics_known INTEGER NOT NULL);
CREATE TABLE ch (
    id INTEGER PRIMARY KEY, platform TEXT NOT NULL, uname TEXT NOT NULL, username TEXT NOT NULL,
    name TEXT NOT NULL, avatar TEXT, blogger_id INTEGER, slug TEXT, siblings INTEGER NOT NULL,
    subs INTEGER, views INTEGER, views_ad INTEGER, rate REAL, g90 REAL, g28 REAL, d28 INTEGER,
    adv INTEGER NOT NULL, ret INTEGER NOT NULL, city TEXT, city_slug TEXT, topic TEXT, topic_slug TEXT,
    adult INTEGER NOT NULL, passport INTEGER NOT NULL, tier INTEGER NOT NULL, ord INTEGER
);
-- Тексты паспорта отдельно: подбор перебирает ch целиком, и длинные строки замедляли бы его в разы.
CREATE TABLE txt (id INTEGER PRIMARY KEY, about TEXT, readers TEXT, geo TEXT, advertised TEXT,
                  advertised_norm TEXT);
CREATE TABLE cc (slug TEXT NOT NULL, id INTEGER NOT NULL, PRIMARY KEY (slug, id)) WITHOUT ROWID;
CREATE TABLE topic (slug TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE city (slug TEXT PRIMARY KEY, name TEXT NOT NULL, name_gen TEXT NOT NULL);
-- Обычные показатели группы каналов. kind: all, topic, city; platform '' — все площадки.
-- Медианы просмотров, доли и прироста только по каналам от 1 000 подписчиков.
CREATE TABLE norm (
    kind TEXT NOT NULL, slug TEXT NOT NULL, platform TEXT NOT NULL, channels INTEGER NOT NULL,
    views REAL, views_ad REAL, rate REAL, g28 REAL, growing REAL, with_ads REAL,
    companies INTEGER NOT NULL, ip_count INTEGER, ip_channels INTEGER,
    big INTEGER NOT NULL, mid INTEGER NOT NULL, small INTEGER NOT NULL,
    audience INTEGER NOT NULL,
    PRIMARY KEY (kind, slug, platform)) WITHOUT ROWID;
-- Близкие темы: у каких тем больше всего общих каналов с этой, с поправкой на размер.
CREATE TABLE topic_near (slug TEXT NOT NULL, pos INTEGER NOT NULL, other TEXT NOT NULL,
                         PRIMARY KEY (slug, pos)) WITHOUT ROWID;
CREATE TABLE company (inn TEXT PRIMARY KEY, ogrn TEXT, name TEXT NOT NULL, name_norm TEXT NOT NULL,
                      kind TEXT, channels INTEGER NOT NULL, placements INTEGER NOT NULL,
                      last_at TEXT) WITHOUT ROWID;
CREATE TABLE placement (inn TEXT NOT NULL, id INTEGER NOT NULL, placements INTEGER NOT NULL,
                        visits INTEGER, last_at TEXT, views INTEGER, url TEXT,
                        PRIMARY KEY (inn, id)) WITHOUT ROWID;
-- Чей это рекламный пост. Только компании: имён и ИНН предпринимателей в файле нет.
CREATE TABLE post_company (id INTEGER NOT NULL, post_id TEXT NOT NULL, inn TEXT NOT NULL,
                           PRIMARY KEY (id, post_id, inn)) WITHOUT ROWID;
"""

INDEXES = """
CREATE UNIQUE INDEX ch_ord ON ch (ord);
CREATE UNIQUE INDEX ch_pf_ord ON ch (platform, ord);
CREATE UNIQUE INDEX ch_addr ON ch (platform, uname);
CREATE INDEX ch_city ON ch (city_slug, platform, ord) WHERE city_slug IS NOT NULL;
CREATE INDEX placement_ch ON placement (id);
CREATE INDEX company_top ON company (channels DESC, placements DESC);
"""

#: рейтинги и медианы считаются по каналам от стольких подписчиков.
RANK_FROM = 1_000
#: изменение за 28 дней за этими пределами — смена канала под тем же адресом или
#: сбой истории, а не рост: в рейтинги такие не идут.
RANK_GROWTH = (-80, 300)


class FrontUnavailable(RuntimeError):
    """Файла нет, он другой версии или негодный: страницы отвечают 503."""


@dataclass(frozen=True)
class Meta:
    schema: str
    built_at: str
    channels: int
    topics_known: int


@dataclass(frozen=True)
class Listing:
    rows: list[dict]
    total: int
    counts: dict[str, int]      # площадка → каналов при тех же условиях, '' — все
    page: int
    pages: int


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class Store:
    """Чтение файла. Соединение своё у каждого потока и переоткрывается после подмены."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._local = threading.local()

    def _conn(self) -> sqlite3.Connection:
        try:
            stat = self.path.stat()
        except OSError as exc:
            raise FrontUnavailable(f"нет файла {self.path}") from exc
        mark = (stat.st_ino, stat.st_mtime_ns)
        if getattr(self._local, "mark", None) != mark:
            old = getattr(self._local, "conn", None)
            if old is not None:
                old.close()
            self._local.conn = self._local.mark = None
            conn = None
            try:
                conn = sqlite3.connect(f"{self.path.absolute().as_uri()}?mode=ro&immutable=1", uri=True)
                if conn.execute("PRAGMA user_version").fetchone()[0] != FORMAT:
                    conn.close()
                    raise FrontUnavailable("файл другой версии, нужна пересборка")
            except sqlite3.Error as exc:
                if conn is not None:
                    conn.close()
                raise FrontUnavailable(str(exc)) from exc
            conn.row_factory = sqlite3.Row
            self._local.conn, self._local.mark = conn, mark
        return self._local.conn

    def _all(self, sql: str, args=()) -> list[dict]:
        try:
            return [dict(r) for r in self._conn().execute(sql, args)]
        except sqlite3.Error as exc:
            raise FrontUnavailable(str(exc)) from exc

    def _one(self, sql: str, args=()) -> dict | None:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    # ── общее ────────────────────────────────────────────────────────────
    def meta(self) -> Meta:
        row = self._one("SELECT * FROM meta")
        if not row:
            raise FrontUnavailable("в файле нет meta")
        return Meta(row["schema_name"], row["built_at"], row["channels"], row["topics_known"])

    def version(self) -> str:
        """Метка файла для ETag: пересборка тем же дампом тоже меняет страницы."""
        self._conn()
        return f"{self._local.mark[1]:x}"

    def topics(self) -> list[dict]:
        """Темы для выбора: без 18+ и без тем в два-три канала."""
        return self._all("SELECT t.slug, t.name, n.channels FROM topic t JOIN norm n "
                         "ON n.kind = 'topic' AND n.slug = t.slug AND n.platform = '' "
                         "WHERE n.channels >= 20 AND t.slug <> '18' ORDER BY n.channels DESC, t.name")

    def topic(self, slug: str) -> dict | None:
        return self._one("SELECT slug, name FROM topic WHERE slug = ?", (slug,))

    def near_topics(self, slug: str) -> list[dict]:
        return self._all("SELECT t.slug, t.name, n.channels FROM topic_near x JOIN topic t ON t.slug = x.other "
                         "JOIN norm n ON n.kind = 'topic' AND n.slug = t.slug AND n.platform = '' "
                         "WHERE x.slug = ? ORDER BY x.pos", (slug,))

    def largest(self, q: Query, limit: int = 3) -> list[dict]:
        where, args = self._where(q)
        return self._full(f"SELECT ch.id FROM ch WHERE {where} AND ch.adult = 0 AND ch.subs IS NOT NULL "
                          "ORDER BY ch.subs DESC LIMIT ?", [*args, limit])

    def cities(self) -> list[dict]:
        return self._all("SELECT c.slug, c.name, c.name_gen, n.channels FROM city c JOIN norm n "
                         "ON n.kind = 'city' AND n.slug = c.slug AND n.platform = '' "
                         "ORDER BY n.channels DESC, c.name")

    def city(self, slug: str) -> dict | None:
        return self._one("SELECT slug, name, name_gen FROM city WHERE slug = ?", (slug,))

    def norms(self, kind: str, slug: str = "") -> dict[str, dict]:
        """Обычные показатели группы по площадкам, '' — все вместе."""
        return {r["platform"]: r for r in self._all(
            "SELECT * FROM norm WHERE kind = ? AND slug = ?", (kind, slug))}

    def norm_table(self, kind: str) -> dict[str, dict[str, dict]]:
        out: dict[str, dict[str, dict]] = {}
        for r in self._all("SELECT * FROM norm WHERE kind = ?", (kind,)):
            out.setdefault(r["slug"], {})[r["platform"]] = r
        return out

    def has_products(self) -> bool:
        """Есть ли паспорта с полем «Что уже рекламировали»: без них условие лишнее."""
        return self._one("SELECT 1 AS n FROM txt WHERE advertised_norm IS NOT NULL LIMIT 1") is not None

    # ── подбор ───────────────────────────────────────────────────────────
    @staticmethod
    def _where(q: Query, *, platform: bool = True) -> tuple[str, list]:
        parts, args = [], []
        if platform and q.platform:
            parts.append("ch.platform = ?")
            args.append(q.platform)
        if q.city:
            parts.append("ch.city_slug = ?")
            args.append(q.city)
        if q.topic:
            parts.append("ch.id IN (SELECT id FROM cc WHERE slug = ?)")
            args.append(q.topic)
        for column, low, high in q.bounds():
            if low is not None:
                parts.append(f"ch.{column} >= ?")
                args.append(low)
            if high is not None:
                parts.append(f"ch.{column} <= ?")
                args.append(high)
        if q.order:
            parts.append("ch.slug IS NOT NULL")
        if q.returned:
            parts.append("ch.ret > 0")
        if q.ad_views:
            parts.append("ch.views_ad IS NOT NULL")
        if groups := q.products():
            like = "advertised_norm LIKE ? ESCAPE '\\'"
            words = " OR ".join("(" + " AND ".join([like] * len(g)) + ")" for g in groups)
            parts.append(f"ch.id IN (SELECT id FROM txt WHERE {words})")
            args += [_like(w) for g in groups for w in g]
        return " AND ".join(parts) or "1", args

    def counts(self, q: Query) -> dict[str, int]:
        where, args = self._where(q, platform=False)
        found = {r["platform"]: r["n"] for r in self._all(
            f"SELECT platform, count(*) AS n FROM ch WHERE {where} GROUP BY platform", args)}
        out = {p: found.get(p, 0) for p in PLATFORMS}
        out[""] = sum(out.values())
        return out

    def listing(self, q: Query, size: int) -> Listing:
        counts = self.counts(q)
        total = counts[q.platform or ""]
        pages = max(1, -(-total // size))
        where, args = self._where(q)
        rows = self._full(f"SELECT ch.id FROM ch WHERE {where} ORDER BY {self._order(q)} LIMIT ? OFFSET ?",
                          [*args, size, (q.page - 1) * size]) if q.page <= pages else []
        return Listing(rows, total, counts, q.page, pages)

    @staticmethod
    def _order(q: Query) -> str:
        if not q.sort:
            return "ch.ord"
        column = SORT_COLUMNS[q.sort]
        way = "ASC" if q.ascending else "DESC"
        # Канал без показателя всегда в конце: прочерк это не ноль.
        return f"ch.{column} IS NULL, ch.{column} {way}, ch.ord"

    def by_ids(self, ids: list[int]) -> list[dict]:
        """Каналы с текстами паспорта в том порядке, в каком их перечислили."""
        if not ids:
            return []
        rows = {r["id"]: r for r in self._all(
            "SELECT ch.*, t.about, t.readers, t.geo, t.advertised FROM ch LEFT JOIN txt t ON t.id = ch.id "
            f"WHERE ch.id IN ({','.join('?' * len(ids))})", ids)}
        return [rows[i] for i in ids if i in rows]

    def _full(self, sql: str, args=()) -> list[dict]:
        return self.by_ids([r["id"] for r in self._all(sql, args)])

    def by_address(self, platform: str, uname: str) -> dict | None:
        rows = self._full("SELECT id FROM ch WHERE platform = ? AND uname = ?", (platform, uname.lower()))
        return rows[0] if rows else None

    # ── рейтинги ─────────────────────────────────────────────────────────
    def ranking(self, kind: str, q: Query, limit: int = 10) -> list[dict]:
        where, args = self._where(q)
        extra, order = {
            "growth": (f"ch.g28 > 0 AND ch.g28 <= {RANK_GROWTH[1]}", "ch.g28 DESC, ch.subs DESC"),
            "decline": (f"ch.g28 < 0 AND ch.g28 >= {RANK_GROWTH[0]}", "ch.g28, ch.subs DESC"),
            "views": ("ch.views IS NOT NULL", "ch.views DESC"),
            "returns": ("ch.ret > 0", "ch.ret DESC, ch.adv, ch.ord"),
        }[kind]
        # Тема или реклама по маркировке: без этого условия сверху стоят иностранные
        # каналы, где рекламу в России не покупают.
        return self._full(f"SELECT ch.id FROM ch WHERE {where} AND ch.subs >= {RANK_FROM} AND ch.adult = 0 "
                          f"AND (ch.topic_slug IS NOT NULL OR ch.adv > 0) AND {extra} "
                          f"ORDER BY {order} LIMIT ?", [*args, limit])

    # ── рекламодатели ────────────────────────────────────────────────────
    def companies(self, *, name: str = "", topic: str | None = None, city: str | None = None,
                  kind: str | None = None, limit: int = 50, offset: int = 0) -> tuple[list[dict], int]:
        """Компании и число каналов, где нашли их рекламу, при заданных условиях."""
        parts, args = [], []
        if name:
            if name.isdigit() and len(name) == 10:
                parts.append("k.inn = ?")
                args.append(name)
            else:
                for word in re.sub("[\"'«»“”„]", " ", name).split():
                    parts.append("k.name_norm LIKE ? ESCAPE '\\'")
                    args.append(_like(word))
        if kind:
            parts.append("k.kind = ?")
            args.append(kind)
        if not topic and not city:
            where = " AND ".join(parts) or "1"
            total = self._one(f"SELECT count(*) AS n FROM company k WHERE {where}", args)["n"]
            return self._all(f"SELECT k.* FROM company k WHERE {where} "
                             "ORDER BY k.channels DESC, k.placements DESC, k.inn LIMIT ? OFFSET ?",
                             [*args, limit, offset]), total
        if topic:
            parts.append("p.id IN (SELECT id FROM cc WHERE slug = ?)")
            args.append(topic)
        if city:
            parts.append("p.id IN (SELECT id FROM ch WHERE city_slug = ?)")
            args.append(city)
        where = " AND ".join(parts)
        grouped = ("SELECT k.inn, k.ogrn, k.name, k.kind, count(*) AS channels, "
                   "sum(p.placements) AS placements, max(p.last_at) AS last_at "
                   f"FROM placement p JOIN company k ON k.inn = p.inn WHERE {where} GROUP BY k.inn")
        total = self._one(f"SELECT count(*) AS n FROM ({grouped})", args)["n"]
        return self._all(f"{grouped} ORDER BY channels DESC, placements DESC, k.inn LIMIT ? OFFSET ?",
                         [*args, limit, offset]), total

    def company_kinds(self) -> list[dict]:
        return self._all("SELECT kind, count(*) AS n FROM company WHERE kind IS NOT NULL "
                         "GROUP BY kind ORDER BY n DESC, kind")

    def company(self, inn: str) -> dict | None:
        return self._one("SELECT * FROM company WHERE inn = ?", (inn,))

    def company_pages(self, floor: int) -> list[str]:
        """Компании для карты сайта: реклама нашлась не меньше чем в `floor` каналах."""
        return [r["inn"] for r in self._all("SELECT inn FROM company WHERE channels >= ? ORDER BY inn", (floor,))]

    def company_channels(self, inn: str, limit: int = 100, offset: int = 0) -> list[dict]:
        return self._all("SELECT ch.*, NULL AS about, NULL AS readers, p.placements, p.visits, p.last_at, p.views AS company_views, "
                         "p.url AS last_url FROM placement p JOIN ch ON ch.id = p.id WHERE p.inn = ? "
                         "ORDER BY p.last_at DESC, ch.ord LIMIT ? OFFSET ?", (inn, limit, offset))

    def company_info(self, inns: list[str]) -> dict[str, dict]:
        if not inns:
            return {}
        return {r["inn"]: r for r in self._all(
            f"SELECT inn, name, kind FROM company WHERE inn IN ({','.join('?' * len(inns))})", inns)}

    def post_companies(self, channel_id: int) -> dict[str, dict]:
        """Рекламный пост канала → компания. Постов предпринимателей здесь нет."""
        return {r["post_id"]: r for r in self._all(
            "SELECT pc.post_id, k.inn, k.name FROM post_company pc JOIN company k ON k.inn = pc.inn "
            "WHERE pc.id = ? ORDER BY k.placements", (channel_id,))}
