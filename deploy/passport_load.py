#!/usr/bin/env python3
"""Приём паспортов каналов в `public.channel_passport`.

Источник раз в сутки присылает на stdin полный снимок: gzip, внутри JSON по
строкам. Первая строка — `{"format": 4, "count": N, "companies": M, "near": K, "topics": T}`, дальше N массивов
`[id канала, о чём, кто читает | null, география | null, "ГГГГ-ММ-ДД",
что уже рекламировали | null, что не подойдёт | null]` и M массивов
`[ИНН организации, род занятий]` для `public.company_kind`, K массивов
`[id канала, [он же в других соцсетях], [похожие]]` для `public.channel_near`
и T массивов `[id канала, [слаги тем]]` для `public.channel_topic`.
Формат 5 добавляет `"removed": R` и R массивов `[id канала]` для `public.channel_removed`: этих каналов на сайте
быть не должно. Здесь пустой список — тоже список: он очищает таблицу.
Прежние форматы принимаются тоже: 4 — без R, 3 — ещё и без T, 2 — ещё и без K, 1 — ещё и без двух последних полей
и компаний. Чего в снимке нет, то остаётся как было.

Всё или ничего, одной транзакцией: оборванный поток, негодная строка или
снимок меньше 90 % нынешнего — таблица остаётся прежней, код выхода 1, причина
в stderr. Пишутся только изменившиеся строки; кого в снимке нет, удаляется.

Запускается принудительной командой ssh-ключа (deploy/README.md), поэтому
аргументов нет и входу доверия нет. База — `PASSPORT_DSN`, по умолчанию
`dbname=showcase` под одноимённой ролью через сокет.
"""
from __future__ import annotations

import gzip
import io
import json
import os
import re
import sys
import zlib
from datetime import date

import psycopg2

FORMATS = (1, 2, 3, 4, 5)
#: больше — у источника сломалось правило, а не прибавилось каналов.
MAX_REMOVED = 1000
MAX_NEAR = 20
MAX_TOPICS = 5
SLUG = re.compile(r"[\w-]{1,100}")
#: снимок меньше этой доли нынешней таблицы — обрыв у источника, а не правда.
FLOOR = 0.9
MAX_ROWS = 1_000_000
MAX_LINE = 8192
MAX_TEXT = 300
#: ссылка, адрес сайта, @имя, телефон, разметка, управляющие символы: в паспорте им делать нечего.
FOREIGN = re.compile(r"https?:|www\.|t\.me/|@\w|[<>\x00-\x1f\x7f]|(?:\d[\s()-]*){10}|"
                     r"\w\.(?:ru|рф|com|net|org|me|io|site|online|shop|pro)\b", re.I)


class BadSnapshot(ValueError):
    """Снимок негодный, таблицу не трогаем."""


def _text(value, *, required: bool = False) -> str | None:
    if value is None and not required:
        return None
    if (not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT
            or FOREIGN.search(value)):
        raise BadSnapshot("негодный текст")
    return value


def _json(line: str, number: int):
    if len(line) >= MAX_LINE:
        raise BadSnapshot(f"строка {number} слишком длинная")
    try:
        return json.loads(line)
    except ValueError:
        raise BadSnapshot(f"строка {number}: не JSON") from None


def _ids(value, own: int) -> str:
    """Список id каналов → массив Postgres."""
    if (not isinstance(value, list) or len(value) > MAX_NEAR or len(set(map(str, value))) != len(value)
            or any(type(i) is not int or not 0 < i < 2**63 or i == own for i in value)):
        raise BadSnapshot("негодный список каналов")
    return "{" + ",".join(map(str, value)) + "}"


def _slugs(value) -> str:
    """Слаги тем → массив Postgres. Кавычек и запятых в слаге нет (SLUG)."""
    if (not isinstance(value, list) or not 0 < len(value) <= MAX_TOPICS
            or any(not isinstance(s, str) or not SLUG.fullmatch(s) for s in value) or len(set(value)) != len(value)):
        raise BadSnapshot("негодный список тем")
    return "{" + ",".join(f'"{s}"' for s in value) + "}"


def rows(stream, head_out: dict | None = None):
    """Проверенные строки снимка: `("p", …)` — паспорт, `("k", …)` — род занятий,
    `("n", …)` — связи и похожие, `("t", …)` — темы, `("r", …)` — убрать с сайта.

    Недочитан или лишнее — BadSnapshot."""
    text = io.TextIOWrapper(gzip.GzipFile(fileobj=stream), encoding="utf-8")
    try:
        head = _json(text.readline(MAX_LINE), 1)
        if not isinstance(head, dict) or head.get("format") not in FORMATS:
            raise BadSnapshot("неизвестный формат")
        count = head.get("count")
        if type(count) is not int or not 0 < count <= MAX_ROWS:
            raise BadSnapshot("негодное число строк")
        wide = head["format"] >= 2
        companies = head.get("companies", 0) if wide else 0
        if type(companies) is not int or not 0 <= companies <= MAX_ROWS:
            raise BadSnapshot("негодное число компаний")
        near = head.get("near", 0) if head["format"] >= 3 else 0
        if type(near) is not int or not 0 <= near <= MAX_ROWS:
            raise BadSnapshot("негодное число связей")
        topics = head.get("topics", 0) if head["format"] >= 4 else 0
        if type(topics) is not int or not 0 <= topics <= MAX_ROWS:
            raise BadSnapshot("негодное число тем")
        removed = head.get("removed") if head["format"] >= 5 else 0
        if type(removed) is not int or not 0 <= removed <= MAX_REMOVED:
            raise BadSnapshot("негодное число убранных каналов")
        if head_out is not None:
            head_out.update(wide=wide, companies=companies, removes=head["format"] >= 5)
        got, total = 0, count + companies + near + topics + removed
        while line := text.readline(MAX_LINE):
            got += 1
            if got > total:
                raise BadSnapshot("строк больше обещанного")
            row = _json(line, got + 1)
            try:
                if got > total - removed:
                    cid, = row
                    if type(cid) is not int or not 0 < cid < 2**63:
                        raise BadSnapshot("негодный id")
                    yield "r", (cid,)
                    continue
                if got > count + companies + near:
                    cid, slugs = row
                    if type(cid) is not int or not 0 < cid < 2**63:
                        raise BadSnapshot("негодный id")
                    yield "t", (cid, _slugs(slugs))
                    continue
                if got > count + companies:
                    cid, links, alike = row
                    if type(cid) is not int or not 0 < cid < 2**63:
                        raise BadSnapshot("негодный id")
                    yield "n", (cid, _ids(links, cid), _ids(alike, cid))
                    continue
                if got > count:
                    inn, kind = row
                    if not isinstance(inn, str) or not re.fullmatch(r"[0-9]{10}", inn):
                        raise BadSnapshot("негодный ИНН")
                    yield "k", (inn, _text(kind, required=True))
                    continue
                cid, about, readers, geo, made_on, *more = row
                if len(more) != (2 if wide else 0):
                    raise BadSnapshot("негодное число полей")
                if type(cid) is not int or not 0 < cid < 2**63:
                    raise BadSnapshot("негодный id")
                yield "p", (cid, _text(about, required=True), _text(readers), _text(geo),
                            date.fromisoformat(made_on), *(_text(v) for v in more))
            except (TypeError, ValueError) as exc:
                raise BadSnapshot(f"строка {got + 1}: {exc}") from None
        if got != total:
            raise BadSnapshot(f"строк {got} из {total}")
    except (OSError, EOFError, zlib.error, UnicodeDecodeError) as exc:
        raise BadSnapshot(f"поток повреждён ({type(exc).__name__})") from None


def _copy_line(row) -> str:
    # Управляющих символов в тексте нет (FOREIGN), экранировать остаётся слэш.
    return "\t".join("\\N" if v is None else str(v).replace("\\", "\\\\") for v in row) + "\n"


def load(conn, stream) -> dict:
    """Заменить содержимое таблиц снимком. Возвращает счётчики."""
    with conn, conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout = '10s'")
        head: dict = {}
        parts: dict[str, list[str]] = {"p": [], "k": [], "n": [], "t": [], "r": []}
        totals = dict.fromkeys(parts, 0)
        tables = {"p": "incoming", "k": "incoming_kind", "n": "incoming_near", "t": "incoming_topic",
                  "r": "incoming_removed"}
        cur.execute("CREATE TEMP TABLE incoming_kind (inn TEXT PRIMARY KEY, kind TEXT) ON COMMIT DROP")
        cur.execute("CREATE TEMP TABLE incoming_near (channel_id BIGINT PRIMARY KEY, links BIGINT[], "
                    "alike BIGINT[]) ON COMMIT DROP")
        cur.execute("CREATE TEMP TABLE incoming_topic (channel_id BIGINT PRIMARY KEY, slugs TEXT[]) ON COMMIT DROP")
        cur.execute("CREATE TEMP TABLE incoming_removed (channel_id BIGINT PRIMARY KEY) ON COMMIT DROP")

        def flush(key):
            if parts[key]:
                cur.copy_expert(f"COPY {tables[key]} FROM STDIN", io.StringIO("".join(parts[key])))
                parts[key].clear()

        for key, row in rows(stream, head):
            if not sum(totals.values()):
                extra = ", advertised TEXT, avoid TEXT" if head["wide"] else ""
                cur.execute("CREATE TEMP TABLE incoming (channel_id BIGINT PRIMARY KEY, about TEXT, "
                            f"readers TEXT, geo TEXT, made_on DATE{extra}) ON COMMIT DROP")
            parts[key].append(_copy_line(row))
            totals[key] += 1
            if len(parts[key]) == 5000:
                flush(key)
        for key in parts:
            flush(key)
        cur.execute("SELECT count(*) FROM public.channel_passport")
        before = cur.fetchone()[0]
        if totals["p"] < before * FLOOR:
            raise BadSnapshot(f"в снимке {totals['p']} паспортов против {before} в таблице")
        fields = ["about", "readers", "geo", "made_on"] + (["advertised", "avoid"] if head["wide"] else [])
        cur.execute(f"""
            INSERT INTO public.channel_passport AS p (channel_id, {", ".join(fields)})
            SELECT channel_id, {", ".join(fields)} FROM incoming
            ON CONFLICT (channel_id) DO UPDATE
            SET {", ".join(f"{f} = EXCLUDED.{f}" for f in fields)}
            WHERE ({", ".join(f"p.{f}" for f in fields)})
                  IS DISTINCT FROM ({", ".join(f"EXCLUDED.{f}" for f in fields)})
        """)
        written = cur.rowcount
        cur.execute("DELETE FROM public.channel_passport p WHERE NOT EXISTS "
                    "(SELECT 1 FROM incoming i WHERE i.channel_id = p.channel_id)")
        out = {"total": totals["p"], "written": written, "deleted": cur.rowcount}
        if totals["k"]:
            cur.execute("SELECT count(*) FROM public.company_kind")
            if totals["k"] < cur.fetchone()[0] * FLOOR:
                raise BadSnapshot("компаний заметно меньше, чем в таблице")
            cur.execute("""
                INSERT INTO public.company_kind AS k (inn, kind) SELECT inn, kind FROM incoming_kind
                ON CONFLICT (inn) DO UPDATE SET kind = EXCLUDED.kind, made_on = CURRENT_DATE
                WHERE k.kind <> EXCLUDED.kind
            """)
            cur.execute("DELETE FROM public.company_kind k WHERE NOT EXISTS "
                        "(SELECT 1 FROM incoming_kind i WHERE i.inn = k.inn)")
            out["companies"] = totals["k"]
        if totals["n"]:
            cur.execute("SELECT count(*) FROM public.channel_near")
            if totals["n"] < cur.fetchone()[0] * FLOOR:
                raise BadSnapshot("связей и похожих заметно меньше, чем в таблице")
            cur.execute("""
                INSERT INTO public.channel_near AS n (channel_id, links, alike)
                SELECT channel_id, links, alike FROM incoming_near
                ON CONFLICT (channel_id) DO UPDATE SET links = EXCLUDED.links, alike = EXCLUDED.alike
                WHERE (n.links, n.alike) IS DISTINCT FROM (EXCLUDED.links, EXCLUDED.alike)
            """)
            cur.execute("DELETE FROM public.channel_near n WHERE NOT EXISTS "
                        "(SELECT 1 FROM incoming_near i WHERE i.channel_id = n.channel_id)")
            out["near"] = totals["n"]
        if totals["t"]:
            cur.execute("SELECT count(*) FROM public.channel_topic")
            if totals["t"] < cur.fetchone()[0] * FLOOR:
                raise BadSnapshot("тем заметно меньше, чем в таблице")
            cur.execute("""
                INSERT INTO public.channel_topic AS t (channel_id, slugs)
                SELECT channel_id, slugs FROM incoming_topic
                ON CONFLICT (channel_id) DO UPDATE SET slugs = EXCLUDED.slugs
                WHERE t.slugs IS DISTINCT FROM EXCLUDED.slugs
            """)
            cur.execute("DELETE FROM public.channel_topic t WHERE NOT EXISTS "
                        "(SELECT 1 FROM incoming_topic i WHERE i.channel_id = t.channel_id)")
            out["topics"] = totals["t"]
        if head["removes"]:
            cur.execute("DELETE FROM public.channel_removed")
            cur.execute("INSERT INTO public.channel_removed SELECT channel_id FROM incoming_removed")
            out["removed"] = totals["r"]
        return out


def main() -> int:
    try:
        conn = psycopg2.connect(os.environ.get("PASSPORT_DSN") or "dbname=showcase")
        try:
            print(json.dumps(load(conn, sys.stdin.buffer)))
        finally:
            conn.close()
    except (BadSnapshot, psycopg2.Error) as exc:
        print(f"паспорта не загружены: {str(exc).strip()[:300]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
