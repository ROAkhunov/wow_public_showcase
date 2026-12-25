"""Настройки сервиса. Всё, что отличает прод от локального запуска, — здесь.

Переключатель индексации живёт одним понятным местом (спека, «Индексация закрыта
гейтом»): переменная окружения, а не строки в пяти шаблонах. По умолчанию он
**включён**, то есть сайт закрыт. Забыть выставить переменную и открыть витрину
поисковику до согласования с заказчиком таким образом нельзя.
"""
import logging
import os
import re
from dataclasses import dataclass

log = logging.getLogger("showcase")

#: формат ключа IndexNow по протоколу: 8–128 знаков из латиницы, цифр и `-`.
INDEXNOW_KEY = re.compile(r"[a-zA-Z0-9-]{8,128}")

PLATFORMS = ("tg", "vk", "max", "yt")

PLATFORM_NAMES = {
    "tg": "Telegram",
    "vk": "ВКонтакте",
    "max": "MAX",
    "yt": "YouTube",
}

#: подпись на цветном квадрате площадки. Полное имя в него не влезает: квадрат
#: 18 px, а рядом с ним и так стоит название площадки словом.
PLATFORM_CODES = {
    "tg": "TG",
    "vk": "VK",
    "max": "MAX",
    "yt": "YT",
}


@dataclass(frozen=True)
class Settings:
    dsn: str
    #: закрыт ли сайт от индексации. Снимается только после подтверждения PO.
    noindex: bool = True
    #: откуда nginx отдаёт аватарки коллектора (в дамп они не копируются).
    avatar_base: str = "/avatars"
    site_origin: str = "https://fomobase.ru"
    page_size: int = 50
    #: на сколько постов прирастает лента со второй страницы (`?posts=N` несёт
    #: посты 1…(N−1)·feed_size, T-146). Дальше кнопка «Ещё» GET-формой (T-155).
    feed_size: int = 10
    #: постов на карточке без параметра (T-146): дальше «Все публикации за месяц».
    feed_first: int = 3
    #: адресов в одном файле sitemap; предел протокола — 50 000.
    sitemap_chunk: int = 45_000
    pool_min: int = 1
    #: соединений с базой витрины на процесс uvicorn (`SHOWCASE_POOL_MAX`).
    pool_max: int = 8
    #: сколько секунд запрос ждёт свободное соединение, дальше 503 с
    #: Retry-After (`SHOWCASE_POOL_WAIT`). 0 — не ждать.
    pool_wait: float = 10.0
    #: ключ IndexNow (T-163): витрина отдаёт его по `/<ключ>.txt`, отправитель
    #: шлёт с ним адреса Яндексу. Нет ключа — нет ни маршрута, ни отправки.
    indexnow_key: str | None = None
    #: показывать ли «площадки одного автора». Выключено (решение CEO 25.12.2026):
    #: в дампе это каналы одного профиля WOWBLOGGER, а в профиле бывают каналы
    #: разных людей. Включать, только когда связку станет давать другой источник.
    author_links: bool = False
    #: файл поиска; собирает его `deploy/search_index.py` (`SHOWCASE_SEARCH_INDEX`).
    search_index: str = "/var/lib/wow-showcase/search.sqlite"
    #: файл нового фронта; собирает его `deploy/front_build.py` (`SHOWCASE_FRONT_FILE`).
    front_file: str = "/var/lib/wow-showcase/front.sqlite"
    #: новый вид — основной (`SHOWCASE_FRONT_OPEN=1`): поисковик видит его, а прежний
    #: закрыт. Менять вместе с `map $cookie_fb_ui` в nginx и только по слову CEO.
    front_open: bool = False


def from_env() -> Settings:
    dsn = os.getenv("SHOWCASE_DSN")
    if not dsn:
        raise RuntimeError(
            "SHOWCASE_DSN не задан: сервису нечего читать. Строка вида "
            "postgresql://<пользователь>@<хост>/showcase")
    return Settings(
        dsn=dsn,
        noindex=os.getenv("SHOWCASE_NOINDEX", "1") not in ("0", "false", "False", ""),
        avatar_base=os.getenv("SHOWCASE_AVATAR_BASE", "/avatars"),
        site_origin=os.getenv("SHOWCASE_ORIGIN", "https://fomobase.ru"),
        indexnow_key=indexnow_key(os.getenv("SHOWCASE_INDEXNOW_KEY")),
        search_index=os.getenv("SHOWCASE_SEARCH_INDEX") or Settings.search_index,
        front_file=os.getenv("SHOWCASE_FRONT_FILE") or Settings.front_file,
        front_open=os.getenv("SHOWCASE_FRONT_OPEN", "0") in ("1", "true", "True"),
        pool_max=env_number("SHOWCASE_POOL_MAX", Settings.pool_max, int, minimum=1),
        pool_wait=env_number("SHOWCASE_POOL_WAIT", Settings.pool_wait, float, minimum=0),
    )


def env_number(name: str, default, kind, *, minimum):
    """Число из окружения; пусто, не число или меньше minimum — default.

    Опечатка в `.env` не роняет сайт и не делает пул нулевым, но об этом warning.
    """
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = kind(raw)
    except ValueError:
        value = None
    if value is None or value < minimum:
        log.warning("%s=%r не подходит (нужно число не меньше %s) — беру %s",
                    name, raw, minimum, default)
        return default
    return value


def indexnow_key(raw: str | None) -> str | None:
    """Ключ IndexNow из окружения или None.

    Ключ не по формату протокола Яндекс всё равно отвергнет, поэтому он
    считается отсутствующим: маршрута `/<ключ>.txt` нет, отправитель молчит.
    Сайт из-за опечатки в `.env` не падает, но об этом warning.
    """
    if not raw:
        return None
    raw = raw.strip()
    if not INDEXNOW_KEY.fullmatch(raw):
        log.warning("SHOWCASE_INDEXNOW_KEY не по формату IndexNow (8–128 знаков "
                    "[a-zA-Z0-9-]) — ключа нет, IndexNow выключен")
        return None
    return raw
