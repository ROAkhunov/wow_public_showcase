#!/usr/bin/env python3
"""Приём паспортов каналов в `public.channel_passport`.

Источник раз в сутки присылает на stdin полный снимок: gzip, внутри JSON по
строкам. Первая строка — `{"format": 1, "count": N}`, дальше N массивов
`[id канала, о чём, кто читает | null, география | null, "ГГГГ-ММ-ДД"]`.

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

FORMAT = 1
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


def rows(stream):
    """Проверенные строки снимка. Недочитан или лишнее — BadSnapshot."""
    text = io.TextIOWrapper(gzip.GzipFile(fileobj=stream), encoding="utf-8")
    try:
        head = _json(text.readline(MAX_LINE), 1)
        if not isinstance(head, dict) or head.get("format") != FORMAT:
            raise BadSnapshot("неизвестный формат")
        count = head.get("count")
        if type(count) is not int or not 0 < count <= MAX_ROWS:
            raise BadSnapshot("негодное число строк")
        got = 0
        while line := text.readline(MAX_LINE):
            got += 1
            if got > count:
                raise BadSnapshot("строк больше обещанного")
            row = _json(line, got + 1)
            try:
                cid, about, readers, geo, made_on = row
                if type(cid) is not int or not 0 < cid < 2**63:
                    raise BadSnapshot("негодный id")
                yield (cid, _text(about, required=True), _text(readers), _text(geo),
                       date.fromisoformat(made_on))
            except (TypeError, ValueError) as exc:
                raise BadSnapshot(f"строка {got + 1}: {exc}") from None
        if got != count:
            raise BadSnapshot(f"строк {got} из {count}")
    except (OSError, EOFError, zlib.error, UnicodeDecodeError) as exc:
        raise BadSnapshot(f"поток повреждён ({type(exc).__name__})") from None


def _copy_line(row) -> str:
    # Управляющих символов в тексте нет (FOREIGN), экранировать остаётся слэш.
    return "\t".join("\\N" if v is None else str(v).replace("\\", "\\\\") for v in row) + "\n"


def load(conn, stream) -> dict:
    """Заменить содержимое таблицы снимком. Возвращает счётчики."""
    with conn, conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout = '10s'")
        cur.execute("CREATE TEMP TABLE incoming (channel_id BIGINT PRIMARY KEY, about TEXT, "
                    "readers TEXT, geo TEXT, made_on DATE) ON COMMIT DROP")
        total, part = 0, []

        def flush():
            cur.copy_expert("COPY incoming FROM STDIN", io.StringIO("".join(part)))
            part.clear()

        for row in rows(stream):
            part.append(_copy_line(row))
            total += 1
            if len(part) == 5000:
                flush()
        flush()
        cur.execute("SELECT count(*) FROM public.channel_passport")
        before = cur.fetchone()[0]
        if total < before * FLOOR:
            raise BadSnapshot(f"в снимке {total} паспортов против {before} в таблице")
        cur.execute("""
            INSERT INTO public.channel_passport AS p
            SELECT channel_id, about, readers, geo, made_on FROM incoming
            ON CONFLICT (channel_id) DO UPDATE
            SET about = EXCLUDED.about, readers = EXCLUDED.readers, geo = EXCLUDED.geo,
                made_on = EXCLUDED.made_on
            WHERE (p.about, p.readers, p.geo, p.made_on)
                  IS DISTINCT FROM (EXCLUDED.about, EXCLUDED.readers, EXCLUDED.geo, EXCLUDED.made_on)
        """)
        written = cur.rowcount
        cur.execute("DELETE FROM public.channel_passport p WHERE NOT EXISTS "
                    "(SELECT 1 FROM incoming i WHERE i.channel_id = p.channel_id)")
        return {"total": total, "written": written, "deleted": cur.rowcount}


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
