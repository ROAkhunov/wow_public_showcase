"""Поиск каналов по отдельному файлу SQLite FTS5.

Зачем файл, а не Postgres. Схема дампа каждый день создаётся сборщиком заново,
индексов под поиск в ней нет, а перебор имён и описаний читает 350 МБ и занимает
секунду. Файл собирает `deploy/search_index.py` после смены боевой схемы и
подменяет атомарно; здесь он открывается только на чтение, на каждый запрос
заново, поэтому подмену видно сразу, а страницы файла в памяти общие у всех
процессов сервиса.

Отбор, счёт и порядок целиком считает SQLite. В Postgres за поиском уходит одна
выборка строк по первичному ключу (`Showcase.channels_by_ids`), подсказкам он не
нужен вовсе.

Нормализация текста одна на сборку и на запрос и живёт здесь: разойдись они,
поиск молча перестал бы находить часть каналов.
"""
from __future__ import annotations

import functools
import math
import re
import sqlite3
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

import snowballstemmer

from app.query import FLAGS, RANGES, SORTS, SearchQuery

#: версия устройства файла. Файл другой версии читать нельзя: сборщик его
#: пересоберёт, до этого поиск отвечает «временно недоступен».
FORMAT = 1

MIN_QUERY = 2
MAX_QUERY = 80
#: ссылка с метками бывает длиннее обычного запроса.
MAX_LINK = 300
MAX_WORDS = 6
#: с какой длины подсказывать и сколько каналов показывать.
SUGGEST_MIN = 3
SUGGEST_LIMIT = 7
#: предохранитель: процессорное время одного запроса к файлу, секунд. Считается
#: время потока, а не часы: на занятом сервере честный запрос не виноват.
CPU_LIMIT = 0.6

#: порядок выдачи: ступень совпадения плюс десятичный логарифм подписчиков. То
#: есть совпадение в названии стоит тысячекратной разницы в подписчиках, а
#: название, равное запросу, ещё стократной. `bm25` здесь не годится: он поднимает
#: каналы, где слово много раз повторено в коротком описании.
BONUS_NAME = 3.0
BONUS_NAME_EXACT_WORDS = 0.7
BONUS_SAME_NAME = 2.0
BONUS_TOPIC = 1.5
#: режим «любое из слов»: каждое найденное слово и отдельно найденное в названии.
#: `bm25` недоступен и тут: у таблицы без содержимого с `detail=column` он всегда 0.
ANY_WORD = 3.0
ANY_WORD_IN_NAME = 1.5
#: больше SQLite в целое не берёт, привязка такого числа падает.
MAX_INT = 2**63 - 1

#: служебные слова ничего не сужают, но в режиме «любое из слов» подходят всем.
STOP_WORDS = frozenset("а без в во для до за и из или к как ко на не но о об от по "
                       "под при про с со то у".split())

TABLES = """
CREATE TABLE meta (schema_name TEXT NOT NULL, built_at TEXT, channels INTEGER NOT NULL);
CREATE TABLE ch (
    id INTEGER PRIMARY KEY,
    platform TEXT NOT NULL,
    uname TEXT NOT NULL,
    ext TEXT,
    name TEXT NOT NULL,
    name_norm TEXT NOT NULL,
    subscribers INTEGER,
    views_organic INTEGER,
    ad_share_30d REAL,
    adv_total INTEGER NOT NULL,
    blogger_has_siblings INTEGER NOT NULL,
    city_slug TEXT,
    cats TEXT NOT NULL,
    weight REAL NOT NULL
);
CREATE VIRTUAL TABLE f USING fts5(
    uname, name, topics, descr, extra,
    content='', detail=column, prefix='2 3',
    tokenize="unicode61 remove_diacritics 2"
);
"""
INDEXES = """
CREATE INDEX ch_uname ON ch (uname);
CREATE INDEX ch_ext ON ch (ext) WHERE ext IS NOT NULL;
"""


_WORD = re.compile(r"[^\W_]+")
_CYRILLIC = re.compile(r"[а-я]")
_stem_lock = threading.Lock()
_stemmer = snowballstemmer.stemmer("russian")

_EN = "`qwertyuiop[]asdfghjkl;'zxcvbnm,."
_RU = "ёйцукенгшщзхъфывапролджэячсмитьбю"
_TO_RU = str.maketrans(_EN, _RU)
_TO_EN = str.maketrans(_RU, _EN)
_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
    "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch",
    "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya"})


class SearchUnavailable(RuntimeError):
    """Файла поиска нет, он битый или другой версии."""


class SearchTooBroad(RuntimeError):
    """Запрос не уложился в отведённое процессорное время."""


# ── текст ────────────────────────────────────────────────────────────────

def normalize(text: str | None) -> str:
    """Одно написание для индекса и запроса: NFKC, нижний регистр, «ё» как «е».

        NFKC заодно приводит к обычным буквам «жирные» и «рукописные» имена
        каналов из математических символов Юникода.
    """
    return unicodedata.normalize("NFKC", text or "").lower().replace("ё", "е")


def words(text: str | None) -> list[str]:
    return _WORD.findall(normalize(text))


def clean_query(raw: str | None) -> str:
    """Запрос, каким он стоит в адресе: без управляющих знаков и лишних пробелов."""
    text = "".join(ch if ch.isprintable() else " " for ch in raw or "")
    text = " ".join(text.split())
    if _LINK.match(text) and handle(text[:MAX_LINK]):
        return text[:MAX_LINK]
    return text[:MAX_QUERY].strip()


def weight(subscribers: int | None) -> float:
    """Множитель известности канала: логарифм, чтобы миллионник не забивал всех."""
    return math.log10(max(subscribers or 0, 0) + 10)


@functools.lru_cache(maxsize=4096)
def stem(word: str) -> str:
    """Основа русского слова; латиница, цифры и короткие слова как есть."""
    if len(word) < 4 or not _CYRILLIC.search(word):
        return word
    # Стеммер держит разбираемое слово в себе, а запросы идут в разных потоках.
    with _stem_lock:
        base = _stemmer.stemWord(word)
    return base if len(base) >= 3 else word


def term(word: str) -> str:
    """Условие FTS5 на одно слово: точное, по началу и по началу основы.

        Точное совпадение стоит отдельно ради порядка: у `bm25` оно редкое и весит
        больше, поэтому «кот» выше «которого». Слово до двух букв по началу не
        ищется: это четверть каталога. Внутрь кавычек попадают только буквы и цифры
        из `words()`, синтаксис FTS5 из запроса человека собрать нельзя.
    """
    if len(word) < 3:
        return f'"{word}"'
    parts = [f'"{word}"', f'"{word}"*']
    base = stem(word)
    if base != word:
        parts.append(f'"{base}"*')
    return "(" + " OR ".join(parts) + ")"


def query_words(text: str) -> list[str]:
    """Слова запроса без служебных; одни служебные остаются как есть."""
    found = words(text)
    return ([w for w in found if w not in STOP_WORDS] or found)[:MAX_WORDS]


def _every(found: list[str]) -> str:
    return " AND ".join(map(term, found))


def _order(mode: str, found: list[str], q: str) -> tuple[str, list]:
    """Порядок выдачи по релевантности и его параметры."""
    who = handle(q)
    address = who.name if who else normalize(q) if mode == "exact" else " ".join(found)
    inside = "(f.rowid IN (SELECT rowid FROM f WHERE f MATCH ?))"
    if mode == "any":
        score = " + ".join([f"{inside} * {ANY_WORD} + {inside} * {ANY_WORD_IN_NAME}"] * len(found))
        return (f"c.weight + {score} DESC",
                [m for w in found for m in (term(w), f"{{uname name}} : {term(w)}")])
    exact_words = " AND ".join(f'"{w}"' for w in found)
    return (f"(c.uname = ?) DESC, c.weight + (c.name_norm = ?) * {BONUS_SAME_NAME}"
            f" + {inside} * {BONUS_NAME} + {inside} * {BONUS_NAME_EXACT_WORDS}"
            f" + {inside} * {BONUS_TOPIC} DESC",
            [address, " ".join(words(q) if mode == "exact" and not who else found),
             f"{{uname name}} : ({_every(found)})", f"{{uname name}} : ({exact_words})",
             f"topics : ({_every(found)})"])


def swap_layout(text: str) -> str | None:
    """Тот же набор клавиш в другой раскладке или None, если менять нечего."""
    low = normalize(text)
    if _CYRILLIC.search(low):
        return low.translate(_TO_EN)
    return low.translate(_TO_RU) if re.search(r"[a-z]", low) else None


def transliterate(text: str) -> str | None:
    low = normalize(text)
    return low.translate(_TRANSLIT) if _CYRILLIC.search(low) else None


# ── ссылка на канал ──────────────────────────────────────────────────────

@dataclass(frozen=True)
class Handle:
    """Адрес канала из запроса. `platform` пуст у голого `@name`."""
    name: str
    platform: str | None = None


_HOSTS = {
    "t.me": "tg", "telegram.me": "tg", "telegram.dog": "tg",
    "vk.com": "vk", "vk.ru": "vk", "max.ru": "max",
    "youtube.com": "yt",
}
_LINK = re.compile(r"^(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}/\S+$", re.I)
_NAME = re.compile(r"[\w.\-]{2,100}")


#: служебные пути площадок: это не имена каналов.
_SERVICE = {
    "tg": {"joinchat", "addstickers", "addemoji", "share", "proxy", "socks", "c", "iv",
           "boost", "login"},
    "yt": {"watch", "shorts", "playlist", "live", "embed", "feed", "results", "hashtag"},
    "vk": {"feed", "im", "away.php", "search", "video", "clips", "login"},
}


def foreign_link(q: str) -> bool:
    """Ссылка, из которой канал не понять: приглашение, видео, чужой сайт.

    Искать её по кускам («https», «t», «me») нельзя: нашлись бы все каналы, у
    которых в описании есть любая ссылка.
    """
    if not _LINK.match(q) or handle(q):
        return False
    host = re.sub(r"^https?://", "", q.lower()).split("/")[0]
    for prefix in ("www.", "m."):
        host = host.removeprefix(prefix)
    return "://" in q or host in _HOSTS or host == "fomobase.ru"


def handle(raw: str) -> Handle | None:
    """Разобрать запрос как ссылку или `@name`; обычный текст даёт None."""
    text = raw.strip()
    if text.startswith("@"):
        name = text[1:].lower()
        return Handle(name) if _NAME.fullmatch(name) else None
    if not _LINK.match(text):
        return None
    try:
        parts = urlsplit(text if "://" in text else "https://" + text)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    for prefix in ("www.", "m."):
        host = host.removeprefix(prefix)
    path = [unquote(p).lower() for p in parts.path.split("/") if p]
    if not path:
        return None
    if host == "fomobase.ru":
        platform, path = path[0], path[1:]
        if platform not in _HOSTS.values():
            return None
    else:
        platform = _HOSTS.get(host)
        if not platform:
            return None
        # `t.me/s/name` — просмотр в браузере, `/c/` и `/user/` — старые адреса YouTube.
        if len(path) > 1 and path[0] in {"tg": ("s",), "yt": ("channel", "c", "user")}.get(
                platform, ()):
            path = path[1:]
    name = path[0].removeprefix("@") if path else ""
    if name in _SERVICE.get(platform, ()):
        return None
    return Handle(name, platform) if _NAME.fullmatch(name) else None


# ── чтение файла ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Found:
    ids: list[int]
    total: int
    #: чем нашли: exact — как спросили, layout, translit, any (любое из слов).
    mode: str = "exact"
    #: на что заменили запрос в режимах layout и translit.
    shown: str =""
    #: ничего не нашлось именно из-за фильтров: без них каналы есть.
    without_filters: int = 0


class Index:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _open(self) -> sqlite3.Connection:
        try:
            # `immutable`: файл не меняется, его подменяют целиком, замки не нужны.
            conn = sqlite3.connect(f"{self.path.absolute().as_uri()}?mode=ro&immutable=1", uri=True)
        except sqlite3.Error as exc:
            raise SearchUnavailable(str(exc)) from exc
        try:
            conn.row_factory = sqlite3.Row
            if conn.execute("PRAGMA user_version").fetchone()[0] != FORMAT:
                raise SearchUnavailable("файл поиска другой версии")
            deadline = time.thread_time() + CPU_LIMIT
            conn.set_progress_handler(lambda: time.thread_time() > deadline, 5000)
        except sqlite3.Error as exc:
            conn.close()
            raise SearchUnavailable(str(exc)) from exc
        except SearchUnavailable:
            conn.close()
            raise
        return conn

    def _run(self, work):
        conn = self._open()
        try:
            return work(conn)
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc):
                raise SearchTooBroad() from exc
            raise SearchUnavailable(str(exc)) from exc
        except sqlite3.DatabaseError as exc:
            raise SearchUnavailable(str(exc)) from exc
        finally:
            conn.close()

    def channel(self, who: Handle) -> tuple[str, str] | None:
        """Площадка и имя канала по ссылке, или None. Имя без площадки не сюда."""
        def work(conn):
            for column in ("uname", "ext"):
                row = conn.execute(f"SELECT platform, uname FROM ch WHERE {column} = ? "
                                   "AND platform = ?", (who.name, who.platform)).fetchone()
                if row:
                    return row["platform"], row["uname"]
            return None
        return self._run(work)

    @staticmethod
    def _variants(q: str):
        """Что искать по очереди: (режим, слова, условие FTS5)."""
        who = handle(q)
        q = who.name if who else q  # у ссылки ищется имя, а не «https», «t», «me»
        plain = query_words(q)
        if plain:
            yield "exact", plain, _every(plain)
        if who and who.platform:
            return  # в ссылке опечаток раскладки не бывает
        for mode, text in (("layout", swap_layout(q)), ("translit", transliterate(q))):
            other = query_words(text or "")
            if other and other != plain:
                yield mode, other, _every(other)
        if len(plain) > 1:
            yield "any", plain, " OR ".join(map(term, plain))

    def search(self, query: SearchQuery, page: int, size: int) -> Found:
        where, params = _conditions(query)
        clause = "".join(f" AND {w}" for w in where)

        def count(conn, match, clause="", params=()):
            return conn.execute(f"SELECT count(*) FROM f JOIN ch c ON c.id = f.rowid "
                                f"WHERE f MATCH ?{clause}", (match, *params)).fetchone()[0]

        def work(conn):
            for mode, found, match in self._variants(query.q):
                total = count(conn, match, clause, params)
                if not total:
                    # Сначала проверяются фильтры: каналы под запрос есть, но
                    # отсеяны — менять раскладку в этом случае нельзя.
                    hidden = count(conn, match) if where else 0
                    if hidden and mode != "any":
                        return Found([], 0, without_filters=hidden)
                    continue
                if (page - 1) * size >= total:
                    # За последней страницей строк нет; заодно сюда не доходит
                    # номер, которого SQLite не вместит.
                    return Found([], total, mode)
                if query.sort in SORTS:
                    order = f"c.{SORTS[query.sort]} DESC NULLS LAST"
                    extra = ()
                else:
                    order, extra = _order(mode, found, query.q)
                rows = conn.execute(
                    f"SELECT c.id FROM f JOIN ch c ON c.id = f.rowid WHERE f MATCH ?{clause} "
                    f"ORDER BY {order}, c.id LIMIT ? OFFSET ?",
                    (match, *params, *extra, size, (page - 1) * size))
                return Found([r["id"] for r in rows], total, mode,
                             " ".join(found) if mode in ("layout", "translit") else "")
            return Found([], 0)
        return self._run(work)

    def suggest(self, q: str) -> list[dict]:
        """Подсказки при наборе: только имя и адрес, без фильтров."""
        if foreign_link(q):
            return []

        def work(conn):
            for mode, found, match in self._variants(q):
                if mode == "any":
                    break
                order, extra = _order(mode, found, q)
                rows = conn.execute(
                    "SELECT c.platform, c.uname, c.name, c.subscribers "
                    "FROM f JOIN ch c ON c.id = f.rowid WHERE f MATCH ? "
                    f"ORDER BY {order}, c.id LIMIT ?",
                    (f"{{uname name}} : ({match})", *extra, SUGGEST_LIMIT)).fetchall()
                if rows:
                    return [dict(r) for r in rows]
            return []
        return self._run(work)


def _conditions(query: SearchQuery) -> tuple[list[str], list]:
    where, params = [], []
    for column, value in (("platform", query.platform), ("city_slug", query.city)):
        if value:
            where.append(f"c.{column} = ?")
            params.append(value)
    if query.filters.category:
        # Тематики канала лежат одной строкой `|a|b|`: их у канала единицы.
        where.append("instr(c.cats, ?) > 0")
        params.append(f"|{query.filters.category}|")
    for key, value in query.filters.ranges.items():
        column, edge, _ = RANGES[key]
        where.append(f"c.{column} {'>=' if edge == 'min' else '<='} ?")
        params.append(min(value, MAX_INT))
    where += [f"c.{FLAGS[flag]}" for flag in query.filters.flags]
    return where, params
