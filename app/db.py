"""Чтение публичного слоя. Единственное место в сервисе, которое знает SQL.

Слой лежит не в фиксированной схеме: сборщик (T-60) пишет каждую сборку в новую
схему `dump_<штамп>`, а боевой её делает строка `public.build_meta` с `is_live`.
Старая схема дропается сразу после переключения, поэтому имя схемы нельзя
запоминать надолго — оно резолвится на каждый запрос. Одна лишняя строка из
`build_meta` по индексу дешевле, чем страница, которая после ротации ходит в
снесённую схему.

Сервис ничего не вычисляет: каждый метод возвращает строки как есть, а деления и
проценты уже посчитаны сборщиком.
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import psycopg2
import psycopg2.errors
import psycopg2.extras
import psycopg2.pool

from app.query import FLAGS, RANGES, SORTS, Filters

log = logging.getLogger("showcase")

#: сколько секунд помнить список убранных каналов.
REMOVED_TTL = 60


#: колонки строки выдачи: одни и те же у каталога и поиска.
ROW_COLUMNS = """c.id, c.platform, c.username, c.username_lower, c.display_name,
    c.avatar_file, c.blogger_id, c.blogger_has_siblings, c.wowblogger_slug,
    c.subscribers, c.views_organic, c.views_ad, c.coverage_ratio, c.er_percent,
    c.posts_30d, c.ads_30d, c.ad_share_30d, c.growth_90d, c.last_post_at"""


class ShowcaseUnavailable(RuntimeError):
    """Боевой схемы нет: дамп ни разу не собирался или указатель пуст."""


class ShowcaseBusy(RuntimeError):
    """Все соединения с базой витрины заняты дольше, чем запрос готов ждать.

    Отвечать на это надо 503 с Retry-After, а не 500: на всплеске краулеров
    (17.12.2026: ClaudeBot до ~660 запросов в минуту) страницы одновременно
    рисуется больше, чем соединений в пуле, и робот должен вернуться позже,
    а не записать страницу в сломанные.
    """


@dataclass(frozen=True)
class IndexState:
    """Состав индекса боевой схемы (T-160): открытые карточки по группам.

    `counts` — (группа, площадка) → число карточек с этим `index_grp`. Пусто,
    если схема собрана до T-160 (колонки нет) или открытых нет вовсе: тогда
    витрина работает как раньше, без запрета на карточках.
    """
    schema: str
    counts: dict = field(default_factory=dict)

    @property
    def active(self) -> bool:
        return bool(self.counts)

    def size(self, group: str, platform: str | None = None) -> int:
        return sum(n for (g, p), n in self.counts.items()
                   if g == group and (platform is None or p == platform))


@dataclass(frozen=True)
class Build:
    schema: str
    built_at: Any
    channels_total: int = 0
    categories_covered: int = 0
    er_covered: int = 0

    #: доля заполненности, ниже которой метрика с экрана снимается.
    COVERAGE_FLOOR = 0.5

    @property
    def show_er(self) -> bool:
        """Показывать ли ER вообще.

        Метрика не вырезана из кода, а погашена порогом: сегодня она заполнена
        у 37 каналов из 140 015, и плитка с прочерком на 99,97% страниц хуже её
        отсутствия. Починят расчёт в коллекторе — метрика вернётся сама, без
        правки витрины.

        ВНИМАНИЕ (T-68.1): включение флага само по себе строку выдачи не
        починит. Блок `.m-cols` в строке рассчитан на четыре колонки шириной
        400 px; пятая метрика перенесётся на вторую строку внутри блока и
        разъедет высоту строк. Вернётся ER — сначала правится сетка строки в
        `design-system/components.css`, потом снимается порог.
        """
        return bool(self.channels_total) and (
            self.er_covered / self.channels_total > self.COVERAGE_FLOOR)


@dataclass(frozen=True)
class Page:
    rows: list[dict]
    total: int
    number: int
    size: int

    #: сколько соседей текущей страницы показывать номерами в пагинации.
    WINDOW_SPAN = 2

    @property
    def pages(self) -> int:
        return pages_in(self.total, self.size)

    @property
    def has_next(self) -> bool:
        return self.number < self.pages

    @property
    def window(self) -> list[int]:
        """Номера страниц для пагинации, `0` вместо пропущенного куска.

        Все номера в строку не помещаются: каталог это 2 700 страниц. Показываем
        первую, последнюю и соседей текущей — краулеру хватает, чтобы шагом за
        шагом дойти до конца, а человеку чтобы понять, где он.
        """
        last = self.pages
        shown = {1, last}
        shown |= {n for n in range(self.number - self.WINDOW_SPAN,
                                   self.number + self.WINDOW_SPAN + 1)
                  if 1 <= n <= last}
        out: list[int] = []
        for n in sorted(shown):
            if out and n - out[-1] > 1:
                out.append(0)
            out.append(n)
        return out


def pages_in(total: int, size: int) -> int:
    """Сколько страниц (или кусков карты сайта) выйдет из `total` строк."""
    return max(1, -(-total // size))


class Showcase:
    def __init__(self, dsn: str, pool_min: int = 1, pool_max: int = 8,
                 pool_wait: float = 10.0, author_links: bool = False):
        self._author_links = author_links
        self._pool = psycopg2.pool.ThreadedConnectionPool(pool_min, pool_max, dsn)
        # Пул psycopg2 не ждёт: соединения кончились — сразу PoolError, то есть
        # пятисотка. Страницы рисуются в пуле потоков (до 40 на процесс), а
        # соединений меньше, поэтому вход в пул сторожит семафор на pool_max:
        # лишний запрос ждёт свободное соединение до pool_wait секунд.
        self._slots = threading.BoundedSemaphore(pool_max)
        self._wait = max(0.0, pool_wait)
        # Состав индекса боевой схемы (T-160): схема после сборки не меняется,
        # поэтому считается один раз на схему, а не на каждую карточку.
        self._index: dict[str, IndexState] = {}
        self._index_lock = threading.Lock()
        # Схемы без таблиц `landing_*` (T-160.1), о которых уже предупредили:
        # warning один на схему в процессе, а не на каждую подборку.
        self._landing_missing: set[str] = set()
        self._removed: tuple[float, frozenset[int]] = (float("-inf"), frozenset())

    def close(self) -> None:
        self._pool.closeall()

    @contextmanager
    def _conn(self):
        """Соединение из пула; занято всё дольше pool_wait — ShowcaseBusy."""
        got = (self._slots.acquire(timeout=self._wait) if self._wait > 0
               else self._slots.acquire(blocking=False))
        if not got:
            raise ShowcaseBusy(f"все соединения заняты дольше {self._wait:g} с")
        try:
            conn = self._pool.getconn()
            try:
                yield conn
            finally:
                self._pool.putconn(conn)
        finally:
            self._slots.release()

    # ── соединение без привязки к боевой схеме ────────────────────────────
    @contextmanager
    def _raw_cursor(self):
        """Курсор для запросов к `public`, которым живая схема дампа не нужна.

        Обращения (T-67) обязаны переживать состояние «дамп ни разу не
        собирался» — `public.data_report` их не теряет именно потому, что не
        зависит от `build_meta`. Через `_cursor()` эта независимость сломалась
        бы: он падает `ShowcaseUnavailable`, если живой схемы нет.
        """
        with self._conn() as conn:
            conn.autocommit = True
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                yield cur

    # ── соединение с указателем на боевую схему ──────────────────────────
    @contextmanager
    def _cursor(self):
        with self._conn() as conn:
            conn.autocommit = True
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # Схема указателя пишется явно: соединение живёт в пуле, а
                # search_path на нём остаётся от прошлого запроса и увёл бы этот
                # SELECT в схему дампа, где build_meta нет.
                cur.execute("SELECT schema_name, built_at, channels_total, "
                            "categories_covered, er_covered "
                            "FROM public.build_meta WHERE is_live")
                row = cur.fetchone()
                if not row:
                    raise ShowcaseUnavailable("в build_meta нет боевой схемы")
                cur.execute('SET search_path TO "%s"' % row["schema_name"].replace('"', ""))
                yield cur, Build(row["schema_name"], row["built_at"],
                                 row["channels_total"], row["categories_covered"],
                                 row["er_covered"])

    def build(self) -> Build:
        with self._cursor() as (_, build):
            return build

    # ── каналы, которых на сайте быть не должно ──────────────────────────
    def removed(self) -> frozenset[int]:
        """`public.channel_removed`, прочитанная не чаще раза в минуту. Не прочиталась — прежний список."""
        read_at, known = self._removed
        if time.monotonic() - read_at < REMOVED_TTL:
            return known
        with self._raw_cursor() as cur:
            cur.execute("BEGIN READ ONLY; SET LOCAL lock_timeout = '200ms'; "
                        "SET LOCAL statement_timeout = '500ms'")
            try:
                cur.execute("SELECT channel_id FROM public.channel_removed")
                known = frozenset(r["channel_id"] for r in cur.fetchall())
            except (psycopg2.errors.UndefinedTable, psycopg2.errors.InsufficientPrivilege,
                    psycopg2.errors.LockNotAvailable, psycopg2.errors.QueryCanceled) as exc:
                log.warning("список убранных каналов не прочитан: %s", type(exc).__name__)
            finally:
                cur.execute("ROLLBACK")
        self._removed = (time.monotonic(), known)
        return known

    # ── страница канала ──────────────────────────────────────────────────
    def channel(self, platform: str, username: str, *, feed_page: int = 1,
                feed_size: int = 10, feed_first: int = 3) -> dict | None:
        """Канал со всем, что рисуется на его странице, или None.

        Соседние площадки автора — только вкладки (T-146, отменяет полные блоки
        решения PO 27.07): у соседа берутся поля вкладки, без метрик, ленты и
        рекламодателей. Семья — канал первым, дальше соседи по подписчикам.

        Лента (T-146): без параметра `feed_first` постов, страница N от второй
        накопительно несёт посты 1…(N−1)·`feed_size`. `feed_total` — постов в
        ленте, `feed_pages` — страниц: одна, если постов не больше `feed_first`,
        иначе ⌈посты/`feed_size`⌉ + 1.

        Место в подборках, вывод и заходы рекламодателей приехали с T-146:
        вчерашний дамп их не знает, поэтому `_maybe`, и карточка на нём
        отвечает без этих блоков, а не пятисоткой.
        """
        removed = self.removed()
        with self._cursor() as (cur, build):
            cur.execute("""
                SELECT * FROM channel
                WHERE platform = %s AND username_lower = lower(%s)
            """, (platform, username))
            channel = cur.fetchone()
            if not channel or channel["id"] in removed:
                return None
            cid = channel["id"]

            cur.execute("""
                SELECT c.id, c.platform, c.username, c.username_lower, c.display_name,
                       c.subscribers
                FROM channel_sibling s JOIN channel c ON c.id = s.sibling_channel_id
                WHERE s.channel_id = %s
                ORDER BY c.subscribers DESC NULLS LAST, c.id
            """, (cid,))
            siblings = cur.fetchall() if self._author_links else []

            cur.execute("""
                SELECT point_date, subscribers FROM channel_history
                WHERE channel_id = %s AND subscribers IS NOT NULL ORDER BY point_date
            """, (cid,))
            channel["history"] = cur.fetchall()
            cur.execute("""
                SELECT category_name, category_slug FROM channel_category
                WHERE channel_id = %s ORDER BY category_name
            """, (cid,))
            channel["categories"] = cur.fetchall()
            # Колонки перечислены явно, поэтому `visits` здесь нет: на вчерашнем
            # дампе без неё упал бы весь запрос. Заходы — отдельной выборкой ниже.
            cur.execute("""
                SELECT rank, label, inn, ogrn, entity_type, placements_count, last_placed_at
                FROM channel_advertiser WHERE channel_id = %s ORDER BY rank
            """, (cid,))
            channel["advertisers"] = cur.fetchall()
            cur.execute("SELECT count(*) AS n FROM channel_post WHERE channel_id = %s", (cid,))
            total = cur.fetchone()["n"]
            limit = feed_first if feed_page == 1 else (feed_page - 1) * feed_size
            cur.execute("""
                SELECT *, row_number() OVER (
                           ORDER BY posted_at DESC NULLS LAST, platform_post_id DESC) AS n
                FROM channel_post WHERE channel_id = %s
                ORDER BY n LIMIT %s
            """, (cid, limit))
            channel["posts"] = cur.fetchall()

        visits = {r["rank"]: r["visits"] for r in self._maybe(
            "SELECT rank, visits FROM channel_advertiser WHERE channel_id = %s", (cid,))}
        for row in channel["advertisers"]:
            row["visits"] = visits.get(row["rank"])
        channel["places"] = self._maybe("""
            SELECT p.platform, p.category_slug, p.city_slug, p.rank, p.total, p.compare,
                   ci.name AS city_name
            FROM channel_place p LEFT JOIN city ci ON ci.city_slug = p.city_slug
            WHERE p.channel_id = %s
            ORDER BY p.city_slug, p.category_slug
        """, (cid,))
        channel["facts"] = self._maybe(
            "SELECT rank, kind, tenths FROM channel_fact WHERE channel_id = %s ORDER BY rank",
            (cid,))
        # Паспорт есть не у каждого канала: нет строки — нет блока «О канале».
        channel["passport"] = self._passport(cid)
        channel["built_at"] = build.built_at
        channel["siblings"] = siblings
        channel["family"] = [channel] + siblings
        channel["feed_total"] = total
        channel["feed_pages"] = 1 if total <= feed_first else pages_in(total, feed_size) + 1
        return channel

    def _passport(self, channel_id: int) -> dict | None:
        """Паспорт канала или None. Карточка из-за него не ждёт и не падает.

        Таблицу пишет другой процесс: заперта, нет прав или самой таблицы —
        страница выходит без блока. Без своего предела ожидания запертая
        таблица заняла бы все соединения пула, и лёг бы весь сайт.
        """
        with self._raw_cursor() as cur:
            cur.execute("BEGIN READ ONLY; SET LOCAL lock_timeout = '200ms'; "
                        "SET LOCAL statement_timeout = '500ms'")
            try:
                cur.execute("SELECT about, readers, geo FROM public.channel_passport "
                            "WHERE channel_id = %s", (channel_id,))
                return cur.fetchone()
            except (psycopg2.errors.UndefinedTable, psycopg2.errors.UndefinedColumn,
                    psycopg2.errors.InsufficientPrivilege, psycopg2.errors.LockNotAvailable,
                    psycopg2.errors.QueryCanceled) as exc:
                log.warning("паспорт канала %s не прочитан: %s", channel_id, type(exc).__name__)
                return None
            finally:
                cur.execute("ROLLBACK")

    def near(self, channel_id: int) -> dict:
        """Этот же канал в других соцсетях и похожие по смыслу: `{links, alike}`, списки id.

        Считает их wow-mcp, а не дамп, поэтому правила те же, что у паспорта:
        таблицы нет или она заперта — списки пустые, страница не ждёт.
        """
        with self._raw_cursor() as cur:
            cur.execute("BEGIN READ ONLY; SET LOCAL lock_timeout = '200ms'; "
                        "SET LOCAL statement_timeout = '500ms'")
            try:
                cur.execute("SELECT links, alike FROM public.channel_near WHERE channel_id = %s", (channel_id,))
                return cur.fetchone() or dict(links=[], alike=[])
            except (psycopg2.errors.UndefinedTable, psycopg2.errors.InsufficientPrivilege,
                    psycopg2.errors.LockNotAvailable, psycopg2.errors.QueryCanceled) as exc:
                log.warning("связи канала %s не прочитаны: %s", channel_id, type(exc).__name__)
                return dict(links=[], alike=[])
            finally:
                cur.execute("ROLLBACK")

    # ── новый фронт ──────────────────────────────────────────────────────
    def passports(self, ids: list[int]) -> dict[int, dict]:
        """Паспорта каналов со всеми полями, какие есть в таблице."""
        with self._raw_cursor() as cur:
            cur.execute("BEGIN READ ONLY; SET LOCAL lock_timeout = '200ms'; "
                        "SET LOCAL statement_timeout = '500ms'")
            try:
                cur.execute("SELECT * FROM public.channel_passport WHERE channel_id = ANY(%s)", (ids,))
                return {r["channel_id"]: r for r in cur.fetchall()}
            except (psycopg2.errors.UndefinedTable, psycopg2.errors.InsufficientPrivilege,
                    psycopg2.errors.LockNotAvailable, psycopg2.errors.QueryCanceled) as exc:
                log.warning("паспорта не прочитаны: %s", type(exc).__name__)
                return {}
            finally:
                cur.execute("ROLLBACK")

    def histories(self, ids: list[int]) -> dict[int, list[dict]]:
        with self._cursor() as (cur, _):
            return self._by_channel(cur, """
                SELECT channel_id, point_date, subscribers FROM channel_history
                WHERE channel_id = ANY(%s) AND subscribers IS NOT NULL ORDER BY point_date
            """, ids)

    def post_samples(self, channel_id: int, *, ads: int = 10, plain: int = 7) -> dict[str, list[dict]]:
        """Последние рекламные и последние обычные посты канала."""
        out = {}
        with self._cursor() as (cur, _):
            for key, is_ad, limit in (("ads", True, ads), ("plain", False, plain)):
                cur.execute("""
                    SELECT platform_post_id, text, url, nullif(views, 0) AS views, posted_at FROM channel_post
                    WHERE channel_id = %s AND is_ad = %s
                    ORDER BY posted_at DESC NULLS LAST, platform_post_id DESC LIMIT %s
                """, (channel_id, is_ad, limit))
                out[key] = cur.fetchall()
        return out

    @staticmethod
    def _by_channel(cur, sql: str, ids: list[int], *extra) -> dict[int, list[dict]]:
        """Разложить пакетную выборку по каналам, сохранив порядок строк."""
        cur.execute(sql, [ids, *extra])
        out: dict[int, list[dict]] = {}
        for row in cur.fetchall():
            out.setdefault(row["channel_id"], []).append(row)
        return out

    # ── каталог ──────────────────────────────────────────────────────────
    def catalog(self, platform: str | None = None, category: str | None = None,
                page: int = 1, size: int = 50,
                filters: Filters | None = None, city: str | None = None,
                platforms: tuple[str, ...] | None = None) -> Page:
        filters = filters or Filters()
        category = category or filters.category
        where, params = [], []
        if platform:
            where.append("c.platform = %s")
            params.append(platform)
        # Город (T-134): только местные каналы. У каталогов и API VK город
        # это город автора, поэтому одного слага мало. Условие ровно такое,
        # как у частичного индекса `cat_city_local`, иначе он не подхватится.
        if city:
            where.append("c.city_slug = %s AND c.is_local")
            params.append(city)
        # Общая страница города (T-137) идёт не по всем площадкам, а по тем,
        # у которых есть городские страницы: у YT их нет.
        if platforms and not platform:
            where.append("c.platform = ANY(%s)")
            params.append(list(platforms))
        # Тематика материализуется первой, а не джойнится. С обычным JOIN после
        # появления индексов каталога планировщик идёт по индексу подписчиков и
        # пробует тематику у каждой строки: 10 292 строки ради 50 нужных, 168 мс
        # против 6. Индекс (category_slug, channel_id) плана не меняет — лечится
        # именно форма запроса (замер 20.08 на 140 015 каналах).
        head = ""
        if category:
            head = ("WITH ids AS MATERIALIZED ("
                    " SELECT channel_id FROM channel_category WHERE category_slug = %s) ")
            where.append("c.id IN (SELECT channel_id FROM ids)")
            params.insert(0, category)
        for key, value in filters.ranges.items():
            column, edge, _ = RANGES[key]
            where.append(f"c.{column} {'>=' if edge == 'min' else '<='} %s")
            params.append(value)
        for flag in filters.flags:
            where.append(f"c.{FLAGS[flag]}")
        if removed := self.removed():
            where.append("c.id <> ALL(%s)")
            params.append(list(removed))
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        order = f"c.{SORTS[filters.sort]} DESC NULLS LAST, c.id"

        with self._cursor() as (cur, _):
            cur.execute(f"{head}SELECT count(*) AS n FROM channel c {clause}", params)
            total = cur.fetchone()["n"]
            # Страницы за последней не существует, и выбирать для неё строки
            # незачем: `?page=100000` увёл бы базу в OFFSET на пять миллионов
            # строк, а ответ всё равно 404. Обход каталога краулером и без того
            # самая частая нагрузка на этот запрос.
            if page > pages_in(total, size):
                return Page([], total, page, size)
            cur.execute(f"""
                {head}SELECT {ROW_COLUMNS}
                FROM channel c {clause}
                ORDER BY {order}
                LIMIT %s OFFSET %s
            """, params + [size, (page - 1) * size])
            rows = cur.fetchall()

            self._with_siblings(cur, rows)
            return Page(rows, total, page, size)

    def _with_siblings(self, cur, rows: list[dict]) -> None:
        """Дописать строкам выдачи площадки автора (`siblings`).

        Мини-строка площадок автора — второй запрос на страницу, одним батчем
        по всем строкам сразу (T-66), а не по строке: то же правило, что у
        семьи канала на странице (`channel()` выше).
        """
        ids = [r["id"] for r in rows if self._author_links and r["blogger_has_siblings"]]
        siblings = self._by_channel(cur, """
            SELECT s.channel_id, c.platform, c.username_lower
            FROM channel_sibling s JOIN channel c ON c.id = s.sibling_channel_id
            WHERE s.channel_id = ANY(%s)
            ORDER BY s.channel_id, c.subscribers DESC NULLS LAST, c.id
        """, ids) if ids else {}
        for r in rows:
            r["siblings"] = siblings.get(r["id"], [])

    def channels_by_ids(self, ids: list[int]) -> list[dict]:
        """Строки выдачи для найденных поиском каналов, в порядке `ids`.

        Файл поиска после ротации несколько минут отстаёт от боевой схемы:
        id у каналов постоянные, а исчезнувшие просто выпадают из списка.
        """
        if not ids:
            return []
        removed = self.removed()
        ids = [i for i in ids if i not in removed]
        with self._cursor() as (cur, _):
            cur.execute(f"SELECT {ROW_COLUMNS} FROM channel c WHERE c.id = ANY(%s)", (ids,))
            by_id = {r["id"]: r for r in cur.fetchall()}
            rows = [by_id[i] for i in ids if i in by_id]
            self._with_siblings(cur, rows)
            return rows

    def categories(self) -> list[dict]:
        with self._cursor() as (cur, _):
            cur.execute("""
                SELECT category_slug, min(category_name) AS category_name, count(*) AS channels
                FROM channel_category GROUP BY category_slug
                ORDER BY count(*) DESC, min(category_name)
            """)
            return cur.fetchall()

    def category_name(self, slug: str) -> str | None:
        with self._cursor() as (cur, _):
            cur.execute("SELECT category_name FROM channel_category "
                        "WHERE category_slug = %s LIMIT 1", (slug,))
            row = cur.fetchone()
            return row["category_name"] if row else None

    def platform_counts(self) -> dict[str, int]:
        with self._cursor() as (cur, _):
            cur.execute("SELECT platform, count(*) AS n FROM channel GROUP BY platform")
            return {r["platform"]: r["n"] for r in cur.fetchall()}

    # ── обращения «Сообщить о неточности» (T-67) ───────────────────────────
    def channel_name(self, platform: str, username_lower: str) -> str | None:
        """Показываемое имя канала для формы обращения, или None, если пары
        нет в живой схеме — обращение всё равно принимается."""
        removed = self.removed()
        with self._cursor() as (cur, _):
            cur.execute("SELECT id, display_name FROM channel "
                        "WHERE platform = %s AND username_lower = %s",
                        (platform, username_lower))
            row = cur.fetchone()
            return row["display_name"] if row and row["id"] not in removed else None

    def submit_report(self, *, platform: str | None, username_lower: str | None,
                      kind: str, details: str, email: str | None,
                      referrer: str | None) -> None:
        """Записать обращение в `public.data_report` — единственная запись
        сервиса витрины в базу, всё остальное здесь чтение.

        Имя канала резолвится через живую схему дампа отдельным, необязательным
        шагом: если дампа сейчас нет (`ShowcaseUnavailable`), обращение всё
        равно должно сохраниться, просто без показываемого названия — public
        не зависит от ротации дампа и не имеет права падать вместе с ней.
        """
        display_name = None
        if platform and username_lower:
            try:
                display_name = self.channel_name(platform, username_lower)
            except ShowcaseUnavailable:
                display_name = None
        with self._raw_cursor() as cur:
            cur.execute("""
                INSERT INTO public.data_report
                    (platform, username_lower, display_name, kind, details, email, referrer)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (platform, username_lower, display_name, kind, details, email, referrer))

    def submit_feedback(self, **row) -> None:
        """Отзыв из нового фронта в `public.feedback`. От живости дампа не зависит."""
        row["shown"] = psycopg2.extras.Json(row["shown"]) if row.get("shown") else None
        with self._raw_cursor() as cur:
            cur.execute("""
                INSERT INTO public.feedback (kind, platform, username_lower, display_name, page, fields, vote,
                                             details, contact, own, shown, passport_on)
                VALUES (%(kind)s, %(platform)s, %(username_lower)s, %(display_name)s, %(page)s, %(fields)s,
                        %(vote)s, %(details)s, %(contact)s, %(own)s, %(shown)s, %(passport_on)s)
            """, row)

    # ── прежние адреса канала (T-83) ─────────────────────────────────────
    def alias_target(self, platform: str, username_lower: str) -> str | None:
        """Текущее имя канала, который раньше жил по этому адресу.

        Имя канала на площадке меняется, а адрес страницы собран из имени: без
        этого шага переименование отдавало 404 и сжигало накопленный по адресу
        индекс. Таблицу наполняет сборщик, сравнивая со вчерашним дампом.
        """
        rows = self._maybe("""
            SELECT c.username_lower FROM channel_alias a
            JOIN channel c ON c.id = a.channel_id
            WHERE a.platform = %s AND a.username_lower = %s
        """, (platform, username_lower))
        return rows[0]["username_lower"] if rows else None

    # ── похожие каналы в подвале карточки (T-83) ─────────────────────────
    def similar(self, channel: dict, *, limit: int = 8) -> list[dict]:
        """Соседи карточки: та же тематика и близкий охват, иначе — площадка.

        Карточка канала была тупиком: 143 тысячи страниц связаны только вверх,
        и вес с посадочных до них не доходил. Тематика известна у четверти
        каналов, поэтому у остальных блок добирается соседями по площадке —
        пустой блок оставил бы три четверти глубины тупиком.

        Ближайшие ищутся с двух сторон от числа подписчиков: список каталога
        и так идёт сверху вниз, а «похожий» — это соседний по размеру, а не
        следующий за самым крупным.
        """
        slugs = [c["category_slug"] for c in channel.get("categories") or []]
        subscribers = channel["subscribers"] or 0
        # Тематика проверяется EXISTS, а не отбором всех каналов тематики
        # вперёд: в самой крупной их 7 157, и материализованный список уводил
        # запрос в перебор с походом в таблицу за каждым (замер на проде 04.09:
        # 765 мс против 3). Так индекс «площадка + подписчики» читается по
        # порядку и останавливается, как только набралось восемь.
        same_topic = ("""
              AND EXISTS (SELECT 1 FROM channel_category cc
                          WHERE cc.channel_id = c.id AND cc.category_slug = ANY(%s))
        """ if slugs else "")
        columns = ("c.id, c.platform, c.username, c.username_lower, c.display_name, "
                   "c.avatar_file, c.subscribers, c.views_organic")
        # Порядок у половин не зеркальный, а такой, каким его несёт индекс:
        # обратный проход индекса даёт NULLS FIRST и id вниз. Развернёшь
        # «красивее» — планировщик добавит сортировку по всей выдаче тематики.
        sides = (("<=", "c.subscribers DESC NULLS LAST, c.id"),
                 (">", "c.subscribers ASC NULLS FIRST, c.id DESC"))
        rows: list[dict] = []
        removed = list(self.removed())
        with self._cursor() as (cur, _):
            for edge, order in sides:
                cur.execute(f"""
                    SELECT {columns} FROM channel c
                     WHERE c.platform = %s AND c.id <> ALL(%s) AND c.subscribers {edge} %s
                     {same_topic}
                     ORDER BY {order} LIMIT %s
                """, ([channel["platform"], [channel["id"], *removed], subscribers]
                      + ([slugs] if slugs else []) + [limit]))
                rows += cur.fetchall()
        # Ближайшие выбираются здесь: половины приезжают каждая со своей
        # стороны, а показать надо соседние по размеру из обеих.
        rows.sort(key=lambda r: abs((r["subscribers"] or 0) - subscribers))
        return rows[:limit]

    # ── разделы: цифры, карта сайта, порог посадочной (T-83) ─────────────
    def sections(self) -> list[dict]:
        """Все разделы дампа с их цифрами. Пустая строка в ключе значит «все»."""
        return self._maybe("SELECT * FROM section ORDER BY platform, category_slug")

    def section(self, platform: str = "", category_slug: str = "") -> dict | None:
        rows = self._maybe("SELECT * FROM section WHERE platform = %s AND category_slug = %s",
                           (platform, category_slug))
        return rows[0] if rows else None

    # ── города (T-134) ───────────────────────────────────────────────────
    def city(self, slug: str) -> dict | None:
        """Город из справочника сборщика: имя и родительный падеж для заголовка."""
        rows = self._maybe("SELECT city_slug, name, name_gen FROM city WHERE city_slug = %s",
                           (slug,))
        return rows[0] if rows else None

    def city_sections(self, city_slug: str | None = None,
                      pairs: list[tuple[str, str]] | None = None) -> list[dict]:
        """Цифры пар «площадка + город» вместе с именем города.

        Без аргументов — все пары (карта сайта), по городу — его пары
        (`/city/<slug>`), по списку пар — только они (семья на странице
        канала: один запрос на всех, а не по запросу на соседа).
        """
        where, params = "", ()
        if city_slug is not None:
            where, params = "WHERE s.city_slug = %s", (city_slug,)
        elif pairs is not None:
            if not pairs:
                return []
            where = "WHERE (s.platform, s.city_slug) IN (SELECT * FROM unnest(%s::text[], %s::text[]))"
            params = ([p for p, _ in pairs], [c for _, c in pairs])
        return self._maybe(f"""
            SELECT s.*, c.name, c.name_gen FROM city_section s
            JOIN city c ON c.city_slug = s.city_slug
            {where} ORDER BY s.city_slug, s.platform
        """, params)

    def city_local_count(self, slug: str, platforms: tuple[str, ...]) -> int:
        """Местных каналов города на этих площадках (порог общей страницы
        города, T-137). Условие то же, что у каталога, и идёт по частичному
        индексу `cat_city_local`: Москва по всем площадкам 3–8 мс на проде."""
        rows = self._maybe("""
            SELECT count(*) AS n FROM channel
            WHERE city_slug = %s AND is_local AND platform = ANY(%s)
        """, (slug, list(platforms)))
        return rows[0]["n"] if rows else 0

    def cities_named(self, name: str) -> list[str]:
        """Слаги городов с таким именем без учёта регистра (поиск, T-137)."""
        rows = self._maybe("SELECT city_slug FROM city WHERE lower(name) = lower(%s) "
                           "ORDER BY city_slug", (name,))
        return [r["city_slug"] for r in rows]

    # ── склеенные тематики (T-160.1) ─────────────────────────────────────
    def category_main(self, slug: str) -> str | None:
        """Slug основной тематики, если `slug` — склеенный дубль, иначе None.

        Таблицы нет в схеме, собранной до T-160.1: тогда дублей не бывает, и
        адреса отвечают как раньше.
        """
        rows = self._maybe("SELECT main_slug FROM category_alias WHERE slug = %s", (slug,))
        return rows[0]["main_slug"] if rows else None

    # ── цифры подборки (T-160.1) ─────────────────────────────────────────
    def landing(self, platform: str = "", category_slug: str = "",
                city_slug: str = "") -> dict | None:
        """Цифры, срезы, компании и вывод подборки, или None, если строки нет.

        Ключ как у `section`: пустая строка значит «все». Всё посчитано
        сборщиком; срезы приезжают с колонками каналов, которые в них
        выводятся, факт `biggest` — с именем и адресом канала. В схеме без
        таблиц `landing_*` (собрана до T-160.1) блока нет, и об этом один
        warning на схему в каждом процессе.
        """
        key = (platform, category_slug, city_slug)
        removed = self.removed()

        def where(alias: str = "") -> str:
            return (f"{alias}platform = %s AND {alias}category_slug = %s "
                    f"AND {alias}city_slug = %s")
        with self._cursor() as (cur, build):
            try:
                cur.execute(f"SELECT * FROM landing_stats WHERE {where()}", key)
                stats = cur.fetchone()
                if not stats:
                    return None
                cur.execute(f"""
                    SELECT s.kind, s.rank, c.id, c.platform, c.username, c.username_lower,
                           c.display_name, c.subscribers, c.views_organic, c.ad_share_30d,
                           c.posts_30d, c.growth_28d, c.subs_delta_28d
                    FROM landing_slice s JOIN channel c ON c.id = s.channel_id
                    WHERE {where('s.')}
                    ORDER BY s.kind, s.rank
                """, key)
                slices = [r for r in cur.fetchall() if r["id"] not in removed]
                cur.execute(f"SELECT rank, label, channels, placements FROM landing_advertiser "
                            f"WHERE {where()} ORDER BY rank", key)
                advertisers = cur.fetchall()
                cur.execute(f"""
                    SELECT f.*, c.platform AS ch_platform, c.username_lower AS ch_username_lower,
                           COALESCE(c.display_name, c.username) AS ch_name
                    FROM landing_fact f LEFT JOIN channel c ON c.id = f.channel_id
                    WHERE {where('f.')}
                    ORDER BY f.rank
                """, key)
                facts = [r for r in cur.fetchall() if r["channel_id"] not in removed]
            except (psycopg2.errors.UndefinedTable, psycopg2.errors.UndefinedColumn) as exc:
                with self._index_lock:
                    first = build.schema not in self._landing_missing
                    self._landing_missing.add(build.schema)
                if first:
                    log.warning("цифры подборок: в боевой схеме %s нет таблиц landing_* "
                                "(собрана до T-160.1, %s) — блока «Что в подборке» нет",
                                build.schema, type(exc).__name__)
                return None
        return dict(stats=stats, slices=slices, advertisers=advertisers, facts=facts)

    def _maybe(self, sql: str, params: tuple = ()) -> list[dict]:
        """Выборка, которой может не быть в боевой схеме.

        Схема дампа собрана вчерашним кодом: таблица, приехавшая с раскаткой,
        появится в ней только после ночной сборки. Пустой ответ здесь означает
        «сегодня этого в слое нет» — страница обходится без блока, а не падает
        пятисоткой на всех адресах сразу.
        """
        try:
            with self._cursor() as (cur, _):
                cur.execute(sql, params)
                return cur.fetchall()
        except psycopg2.errors.UndefinedTable:
            return []
        except psycopg2.errors.UndefinedColumn:
            return []

    # ── доля рекламы по неделям (T-213.6) ────────────────────────────────
    def ad_share(self) -> tuple[list[dict], list]:
        """Закрытые недели по возрастанию (доля в %) и дни смены правил поиска.
        Считает коллектор; на дампе без этих таблиц оба списка пустые."""
        weeks = self._maybe("SELECT platform, week, 100.0 * share AS share, channels, "
                            "counted, closed_on FROM ad_share_week ORDER BY platform, week")
        rules = self._maybe("SELECT seen_on FROM ad_share_rules ORDER BY seen_on")
        return weeks, [r["seen_on"] for r in rules]

    # ── состав индекса (T-160) ───────────────────────────────────────────
    def index_state(self) -> IndexState:
        """Открытые карточки боевой схемы по группам и площадкам.

        Группу каждой карточке ставит сборщик (`channel.index_grp`), здесь она
        только считается. Схема без колонки (собрана до T-160) или без единой
        открытой карточки даёт пустой состав, и витрина работает как раньше:
        закрыть всё из-за отсутствия данных хуже, чем не закрыть ничего. Об этом
        один warning на схему в каждом процессе сервиса.
        """
        with self._cursor() as (cur, build):
            with self._index_lock:
                known = self._index.get(build.schema)
            if known is not None:
                return known
            try:
                cur.execute("SELECT index_grp, platform, count(*) AS n FROM channel "
                            "WHERE index_grp IS NOT NULL GROUP BY index_grp, platform")
                counts = {(r["index_grp"], r["platform"]): r["n"] for r in cur.fetchall()}
                reason = "нет ни одной открытой карточки"
            except psycopg2.errors.UndefinedColumn:
                counts = {}
                reason = "нет колонки index_grp (собрана до T-160)"
            state = IndexState(build.schema, counts)
            with self._index_lock:
                first_look = build.schema not in self._index
                self._index = {build.schema: state}
        if first_look and not counts:
            log.warning("состав индекса: в боевой схеме %s %s — карточки открыты все, "
                        "карта карточек кусками по id, как до T-160", build.schema, reason)
        return state

    def sitemap_group(self, group: str, platform: str | None, limit: int) -> list[dict]:
        """Карточки группы для её файла карты, по id, не больше `limit`."""
        where, params = "index_grp = %s", [group]
        if platform:
            where += " AND platform = %s"
            params.append(platform)
        where += " AND id <> ALL(%s)"
        params.append(list(self.removed()))
        with self._cursor() as (cur, _):
            cur.execute(f"""
                SELECT platform, username_lower,
                       COALESCE(changed_at, built_at) AS changed_at
                FROM channel WHERE {where} ORDER BY id LIMIT %s
            """, params + [limit])
            return cur.fetchall()

    # ── состояние отправителя IndexNow (T-163) ───────────────────────────
    def indexnow_state(self) -> tuple[str, set[str]] | None:
        """Схема и адреса прошлой удачной отправки; None, если её не было.

        Живёт в `public` и от живой схемы не зависит: сравнивается новый
        открытый состав с прошлым, а прошлая схема к этому часу уже снесена.
        """
        with self._raw_cursor() as cur:
            cur.execute("SELECT schema_name, urls FROM public.indexnow_state")
            row = cur.fetchone()
        return (row["schema_name"], set(row["urls"])) if row else None

    def save_indexnow_state(self, schema: str, urls: list[str]) -> None:
        with self._raw_cursor() as cur:
            cur.execute("""
                INSERT INTO public.indexnow_state (id, schema_name, urls, sent_at)
                VALUES (TRUE, %s, %s, now())
                ON CONFLICT (id) DO UPDATE
                SET schema_name = EXCLUDED.schema_name, urls = EXCLUDED.urls,
                    sent_at = EXCLUDED.sent_at
            """, (schema, sorted(urls)))

    # ── sitemap ──────────────────────────────────────────────────────────
    def channels_total(self) -> int:
        with self._cursor() as (cur, _):
            cur.execute("SELECT count(*) AS n FROM channel")
            return cur.fetchone()["n"]

    def sitemap_chunk(self, number: int, size: int) -> list[dict]:
        # Колонка приехала с раскаткой T-83, а боевая схема собрана вчерашним
        # кодом: до первой ночной сборки её там нет, и карта сайта обязана
        # работать всё это время — со старой датой, но работать.
        removed = list(self.removed())
        rows = self._maybe("""
            SELECT platform, username_lower,
                   COALESCE(changed_at, built_at) AS changed_at
            FROM channel WHERE id <> ALL(%s) ORDER BY id LIMIT %s OFFSET %s
        """, (removed, size, (number - 1) * size))
        if rows:
            return rows
        with self._cursor() as (cur, _):
            # В карту едет только нижний регистр: адрес у страницы один.
            cur.execute("""
                SELECT platform, username_lower, built_at AS changed_at FROM channel
                WHERE id <> ALL(%s) ORDER BY id LIMIT %s OFFSET %s
            """, (removed, size, (number - 1) * size))
            return cur.fetchall()
