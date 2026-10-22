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
    pool_max: int = 8
    #: ключ IndexNow (T-163): витрина отдаёт его по `/<ключ>.txt`, отправитель
    #: шлёт с ним адреса Яндексу. Нет ключа — нет ни маршрута, ни отправки.
    indexnow_key: str | None = None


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
    )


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
