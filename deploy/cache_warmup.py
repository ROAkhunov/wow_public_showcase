#!/usr/bin/env python3
"""T-147: кэш nginx живёт до следующей сборки дампа, после ротации сбрасывается и
прогревается по карте сайта.

Раз в 5 минут (`wow-showcase-cache.timer`) сверяет имя живой схемы дампа из
`public.build_meta` с файлом состояния `cache_schema` в каталоге юнита
(`StateDirectory=wow-showcase`, то есть `/var/lib/wow-showcase/`). Схема та же —
ничего не делает. Новая или файла нет — удаляет файлы кэша, пишет схему в
состояние и обходит все адреса из вложенных карт `sitemap.xml` через nginx на
127.0.0.1 с `Host: fomobase.ru` и своим User-Agent, не больше двух потоков.

`--force` (`wow-showcase-cache-force.service`) — сброс и прогрев без сверки
схемы, руками после выкатки вёрстки или смены `.env`. Плановый и ручной запуск
берут один замок (`flock` в юнитах), два прогрева разом не идут.

Живой схемы нет или база недоступна — warning, кэш не трогается, и с `--force`
тоже: копии в кэше nginx отдаёт вместо 5xx (`proxy_cache_use_stale`), а
приложение без базы новых не построит.

Состояние пишется сразу после удачного сброса, до прогрева: неудачный прогрев
(карта не прочиталась, не-200 больше 1 %) даёт алерт в notify.sh, но не сброс
и не алерт заново через 5 минут. Упал сам сброс — состояние прежнее, следующий
запуск повторит.

Сбросу не нужен `systemctl reload nginx`: на удалённый файл nginx отвечает MISS
и кладёт новый ответ на то же место (проверено на nginx 1.24; через `inactive`
менеджер кэша пишет `[crit] unlink() failed (2: No such file or directory)` на
ключи, которые никто не запросил заново, это безвредно). Каталоги уровней (`levels=1:2`) не
удаляются, только файлы: каталоги принадлежат `www-data` с правами 700, а
смена владельца кэша 12.10 роняла сайт в 500 (T-157).
"""
from __future__ import annotations

import argparse
import http.client
import logging
import os
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg2  # noqa: E402

from app.db import Showcase, ShowcaseUnavailable  # noqa: E402
from app.settings import Settings  # noqa: E402

CACHE_DIR = Path("/var/cache/nginx/fomobase")
#: каталог состояния, если запуск не из юнита (systemd ставит `STATE_DIRECTORY`).
STATE_DIR = Path("/var/lib/wow-showcase")
STATE_NAME = "cache_schema"
NOTIFY = "/opt/scripts/notify.sh"
SITEMAP = "/sitemap.xml"
#: по нему прогрев отделяется от людей и роботов в `fomobase.access.log`.
USER_AGENT = "FomobaseWarmup/1.0"
THREADS = 2
#: доля не-200 среди адресов прогрева, выше которой алерт.
ALERT_SHARE = 0.01
TIMEOUT = 60
#: сколько адресов греется: подборки и первые карточки карты (сильные группы идут первыми).
#: Остальные строятся по запросу за десятую секунды, обходить каждую ночь 150 тысяч незачем.
WARM_LIMIT = 40_000
#: сколько примеров не-200 уходит в журнал и алерт.
EXAMPLES = 5

log = logging.getLogger("cache-warmup")


# ── nginx на 127.0.0.1 ───────────────────────────────────────────────────────

class Fetcher:
    """GET к сайту мимо DNS: соединение на `address`, имя (Host и SNI) из `origin`.

    То же, что `curl --resolve fomobase.ru:443:127.0.0.1`, но соединение на
    поток одно и держится живым: 17 тысяч TLS-рукопожатий подряд незачем.
    Сетевая ошибка — повтор на свежем соединении, вторая — статус 0.
    """

    def __init__(self, origin: str, address: str = "127.0.0.1", timeout: float = TIMEOUT,
                 context: ssl.SSLContext | None = None):
        parts = urlsplit(origin)
        self.host = parts.hostname
        self.tls = parts.scheme == "https"
        self.port = parts.port or (443 if self.tls else 80)
        self.address = address
        self.timeout = timeout
        self.context = context or (ssl.create_default_context() if self.tls else None)
        self._local = threading.local()
        self._opened: list[http.client.HTTPConnection] = []
        self._lock = threading.Lock()

    def _connection(self) -> http.client.HTTPConnection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            if self.tls:
                conn = http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout,
                                                   context=self.context)
            else:
                conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
            address = self.address
            # Сокет к `address`, а имя хоста остаётся своим: из него http.client
            # берёт Host, а ssl — SNI и проверку сертификата.
            conn._create_connection = (lambda addr, timeout, source=None:
                                       socket.create_connection((address, addr[1]),
                                                                timeout, source))
            self._local.conn = conn
            with self._lock:
                self._opened.append(conn)
        return conn

    def __call__(self, path: str) -> tuple[int, bytes]:
        for attempt in (1, 2):
            conn = self._connection()
            try:
                conn.request("GET", path, headers={"User-Agent": USER_AGENT})
                answer = conn.getresponse()
                return answer.status, answer.read()
            except (http.client.HTTPException, OSError) as exc:
                conn.close()
                self._local.conn = None
                if attempt == 2:
                    return 0, str(exc).encode("utf-8", "replace")
        raise AssertionError("недостижимо")

    def close(self) -> None:
        with self._lock:
            for conn in self._opened:
                conn.close()
            self._opened.clear()


def notify(text: str) -> None:
    """Алерт ботом витрины, как у `report_sender.py`. Сбой отправки — error в журнал."""
    try:
        result = subprocess.run([NOTIFY, "--tag", "showcase", text],
                                capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        log.error("Кэш: алерт не отправлен (%s): %s", exc, text)
        return
    if result.returncode != 0:
        log.error("Кэш: алерт не отправлен, notify.sh код %s: %s",
                  result.returncode, (result.stderr or "").strip())


def _alarm(alert, text: str) -> None:
    log.warning(text)
    alert(text)


# ── схема и состояние ────────────────────────────────────────────────────────

def live_schema(dsn: str) -> str | None:
    """Имя живой схемы дампа или None с warning."""
    try:
        db = Showcase(dsn, 1, 1)
    except psycopg2.Error as exc:
        log.warning("Кэш: база витрины недоступна (%s) — кэш не трогаю",
                    str(exc).strip()[:200])
        return None
    try:
        return db.build().schema
    except ShowcaseUnavailable:
        log.warning("Кэш: в build_meta нет живой схемы — кэш не трогаю")
        return None
    except psycopg2.Error as exc:
        log.warning("Кэш: база витрины недоступна (%s) — кэш не трогаю",
                    str(exc).strip()[:200])
        return None
    finally:
        db.close()


def front_schema(path: str) -> str | None:
    """Схема дампа, по которой собран файл нового вида, или None."""
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)) as conn:
            row = conn.execute("SELECT schema_name FROM meta").fetchone()
            return row[0] if row else None
    except sqlite3.Error:
        return None


def read_state(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except FileNotFoundError:
        return None


def write_state(path: Path, schema: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(schema + "\n", encoding="utf-8")
    os.replace(temp, path)


# ── сброс ────────────────────────────────────────────────────────────────────

def reset(cache_dir: Path) -> tuple[int, int]:
    """Удалить файлы кэша, каталоги оставить. Файлов и байт удалено.

    Каталога нет или файл не удаляется — OSError наверх: это неудачный сброс.
    Файл, который успел убрать сам nginx (менеджер кэша), не ошибка.
    """
    if not cache_dir.is_dir():
        raise FileNotFoundError(2, "нет каталога кэша", str(cache_dir))

    def fail(exc: OSError) -> None:
        raise exc

    files = size = 0
    for folder, _, names in os.walk(cache_dir, onerror=fail):
        for name in names:
            target = os.path.join(folder, name)
            try:
                weight = os.stat(target).st_size
                os.unlink(target)
            except FileNotFoundError:
                continue
            files += 1
            size += weight
    return files, size


# ── карта сайта и прогрев ────────────────────────────────────────────────────

def _path(url: str) -> str:
    parts = urlsplit(url.strip())
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def sitemap_paths(fetch) -> tuple[list[str], list[str]]:
    """Адреса страниц из `sitemap.xml` и его вложенных карт.

    Второе — карты, которые не прочитались: путь и причина. Битая вложенная
    карта не мешает обойти остальные.
    """
    pages: list[str] = []
    broken: list[str] = []
    queue, seen = [SITEMAP], set()
    while queue:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        status, body = fetch(path)
        if status != 200:
            broken.append(f"{path} (код {status})")
            continue
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            broken.append(f"{path} (не XML)")
            continue
        locs = [el.text for el in root.iter() if _local(el.tag) == "loc" and el.text]
        kind = _local(root.tag)
        if kind == "sitemapindex":
            queue.extend(_path(u) for u in locs)
        elif kind == "urlset":
            pages.extend(_path(u) for u in locs)
        else:
            broken.append(f"{path} (не карта сайта: {kind})")
    return list(dict.fromkeys(pages)), broken


def warm(fetch, alert) -> bool:
    """Обойти карту сайта. True — карта прочиталась и не-200 не больше 1 %."""
    started = time.monotonic()
    pages, broken = sitemap_paths(fetch)
    ok = True
    if broken:
        ok = False
        _alarm(alert, "Кэш витрины: не прочиталась карта сайта: " + ", ".join(broken))

    pages = pages[:WARM_LIMIT]
    with ThreadPoolExecutor(max_workers=THREADS) as pool:
        statuses = list(pool.map(lambda p: fetch(p)[0], pages))
    bad = [(p, s) for p, s in zip(pages, statuses) if s != 200]
    minutes = (time.monotonic() - started) / 60
    log.info("Кэш: прогрев, адресов %d, не-200 %d, %.1f мин", len(pages), len(bad), minutes)

    if pages and len(bad) > len(pages) * ALERT_SHARE:
        ok = False
        examples = ", ".join(f"{p} ({s})" for p, s in bad[:EXAMPLES])
        _alarm(alert, f"Кэш витрины: прогрев, не-200 у {len(bad)} из {len(pages)} адресов "
                      f"(порог 1%), например: {examples}")
    return ok


# ── запуск ───────────────────────────────────────────────────────────────────

def run(settings: Settings, *, force: bool = False, cache_dir: Path = CACHE_DIR,
        state_file: Path | None = None, fetch=None, alert=notify) -> bool:
    """Один запуск. True — делать было нечего или сброс и прогрев прошли чисто."""
    state_file = state_file or STATE_DIR / STATE_NAME
    schema = live_schema(settings.dsn)
    if schema is None:
        return False
    last = read_state(state_file)
    if not force and last == schema:
        log.info("Кэш: схема %s, кэш под неё уже сброшен, делать нечего", schema)
        return True

    if settings.front_open and not force and front_schema(settings.front_file) != schema:
        # Файл нового вида собирается пару минут после ротации. Сбросить раньше — значит
        # прогреть и оставить до завтра страницы с вчерашними цифрами.
        log.info("Кэш: файл нового вида ещё не под схему %s, жду", schema)
        return True

    why = ("принудительно" if force
           else f"схема {last} → {schema}" if last else f"схема {schema}, состояния нет")
    try:
        files, size = reset(cache_dir)
    except OSError as exc:
        _alarm(alert, f"Кэш витрины: сброс не удался ({why}): {exc}. "
                      "Состояние прежнее, следующий запуск повторит")
        return False
    log.info("Кэш: сброшен (%s), файлов %d, %.1f МБ", why, files, size / 2**20)

    ok = True
    try:
        write_state(state_file, schema)
    except OSError as exc:
        ok = False
        _alarm(alert, f"Кэш витрины: состояние {state_file} не записано ({exc}), "
                      "следующий запуск сбросит кэш снова")

    own = fetch is None
    fetch = fetch or Fetcher(settings.site_origin)
    try:
        return warm(fetch, alert) and ok
    finally:
        if own:
            fetch.close()


def main(argv: list[str] | None = None) -> int:
    from dotenv import load_dotenv

    from app.settings import from_env

    parser = argparse.ArgumentParser(description="Сброс и прогрев кэша nginx витрины (T-147)")
    parser.add_argument("--force", action="store_true",
                        help="сбросить и прогреть без сверки схемы (после выкатки)")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    state_dir = Path(os.environ.get("STATE_DIRECTORY") or STATE_DIR)
    ok = run(from_env(), force=args.force, state_file=state_dir / STATE_NAME)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
