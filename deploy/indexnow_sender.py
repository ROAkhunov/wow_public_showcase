#!/usr/bin/env python3
"""T-163: Яндекс узнаёт об открытых адресах fomobase.ru через IndexNow.

Раз в час (`wow-showcase-indexnow.timer`) сверяет имя живой схемы дампа с
прошлой удачной отправкой. Схема та же — ничего не шлёт. Новая — шлёт адреса,
которых не было в прошлой отправке, и те, что из открытого состава ушли.
Адреса, которые были и остались, не шлются, даже если данные карточки
поменялись: данные меняются каждую ночь у всех, и 16 тысяч адресов ежедневно
Яндекс называет злоупотреблением. Первый запуск (состояния нет) шлёт весь
открытый состав разом (PO 22.10).

Открытый состав — ровно то, что отдаёт карта сайта: адреса берутся из
`app.sitemap`, того же модуля, что у маршрутов карты. Своей копии отбора здесь нет.

Отказ любой партии — warning с кодом и телом, состояние не сохраняется:
следующий час повторит весь запуск, включая принятые партии (протокол
допускает повтор адреса не чаще раза в 10 минут). Таймер, а не вызов из
сборщика: сборка в другом репозитории и может опоздать.
"""
from __future__ import annotations

import json
import logging
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import Showcase, ShowcaseUnavailable  # noqa: E402
from app.settings import Settings  # noqa: E402
from app.sitemap import SchemaMoved, open_paths  # noqa: E402

#: приём Яндекса, а не api.indexnow.org: целевой поисковик Яндекс, участникам
#: протокола он разошлёт сам.
ENDPOINT = "https://yandex.com/indexnow"
#: предел протокола на один запрос.
BATCH = 10_000
ACCEPTED = (200, 202)
TIMEOUT = 60
#: сколько знаков тела ответа уходит в журнал при отказе.
BODY_LIMIT = 500

log = logging.getLogger("indexnow")


def send(endpoint: str, payload: dict) -> tuple[int, str]:
    """POST партии в IndexNow. Код и тело ответа; сеть упала — код 0."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        endpoint, data=data, method="POST",
        headers={"Content-Type": "application/json; charset=utf-8",
                 "User-Agent": "fomobase-indexnow/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
            return answer.status, answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        return 0, str(exc)


def run(settings: Settings, post=send, batch: int = BATCH) -> bool:
    """Один запуск. True — отправлять было нечего или всё принято."""
    key = settings.indexnow_key
    if not key:
        log.warning("IndexNow: SHOWCASE_INDEXNOW_KEY не задан или не по формату — "
                    "отправки нет")
        return False
    db = Showcase(settings.dsn, 1, 1)
    try:
        return _run(db, settings, key, post, batch)
    finally:
        db.close()


def _run(db: Showcase, settings: Settings, key: str, post, batch: int) -> bool:
    try:
        live = db.build().schema
    except ShowcaseUnavailable:
        log.warning("IndexNow: в build_meta нет живой схемы — отправки нет")
        return False
    last = db.indexnow_state()
    if last and last[0] == live:
        log.info("IndexNow: схема %s уже отправлена, слать нечего", live)
        return True

    try:
        schema, paths = open_paths(db, settings.sitemap_chunk)
    except SchemaMoved as exc:
        log.info("IndexNow: схема %s сменилась во время сборки списка, "
                 "отправит следующий запуск", exc)
        return True
    if paths is None:
        log.warning("IndexNow: в живой схеме %s нет отметки открытых карточек "
                    "(index_grp) — открытого состава нет, отправки нет, "
                    "состояние прежнее", schema)
        return False

    origin = settings.site_origin.rstrip("/")
    current = list(dict.fromkeys(origin + p for p in paths))
    previous = last[1] if last else set()
    added = [u for u in current if u not in previous]
    removed = sorted(previous - set(current))
    urls = added + removed

    codes: list[int] = []
    ok = True
    for start in range(0, len(urls), batch):
        code, body = post(ENDPOINT, {
            "host": urlparse(origin).hostname,
            "key": key,
            "keyLocation": f"{origin}/{key}.txt",
            "urlList": urls[start:start + batch],
        })
        codes.append(code)
        if code not in ACCEPTED:
            ok = False
            log.warning("IndexNow: партия %d отвергнута, код %s: %s — состояние не "
                        "сохранено, следующий запуск повторит всё",
                        len(codes), code, (body or "").strip()[:BODY_LIMIT])
            break

    log.info("IndexNow: схема %s, новых %d, убранных %d, партий %d, коды %s",
             schema, len(added), len(removed), len(codes),
             ",".join(map(str, codes)) or "—")
    if ok:
        db.save_indexnow_state(schema, current)
    return ok


def main() -> int:
    from dotenv import load_dotenv

    from app.settings import from_env

    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return 0 if run(from_env()) else 1


if __name__ == "__main__":
    sys.exit(main())
