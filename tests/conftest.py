"""Общая обвязка тестов T-61, шов 3: «засеяли базу витрины — дёрнули адрес».

Тесты знают о сервисе ровно две вещи: что лежит в публичном слое и что он
ответил по HTTP. Ни устройство запросов, ни имена функций внутри приложения ни
одному тесту здесь не известны — переписать внутренности целиком, не тронув ни
одного теста, должно быть возможно (решение по тестированию из спеки).

База берётся из `SHOWCASE_TEST_DSN` и обязана быть локальной. Guard ниже стоит
не для красоты: в этом проекте 14.07.2026 интеграционные тесты уже писали в
боевую базу, потому что DSN в окружении оказался прод-овым.
"""
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlparse

import pytest

# ── шов 3: какой клиентский JS на странице разрешён ──────────────────────────
#
# До T-90 правило звучало «ни одного тега script» и проверялось шестью копиями
# `assert "<script" not in body`. Счётчик Метрики его нарушил, T-83 принесла на
# страницы JSON-LD, T-95 — плашку согласия на куки, T-100 — кнопку «Наверх».
# Правило стало белым списком: исполняемые скрипты на странице только поимённо
# разрешённые, любой посторонний роняет проверку. Микроразметка
# `application/ld+json` не в счёт — это данные, а не код. Живёт одной функцией:
# шесть расходящихся копий однажды разъедутся.
#
# Разрешённые опознаются по самому тегу, а не по порядку на странице: счётчик
# Метрики — по адресу загрузки в теле скрипта; тег Google Analytics (T-145) —
# двумя скриптами: внешний загрузчик по атрибуту `src` с номером ресурса (тело
# у него пустое), инлайн по вызову `gtag('config', '<номер>'`; плашка — по
# атрибуту `data-script="cookie-notice"`, кнопка «Наверх» — по
# `data-script="to-top"`, память выдачи для кнопки «В каталог» (T-154) — по
# `data-script="back-link"`. Метрика, оба скрипта GA и плашка обязаны быть на
# каждой странице, кнопка «Наверх» — только на длинных (каталог, карточка
# канала, политика), память выдачи — только на каталоге и карточке; на
# 404/«Спасибо»/форме их нет, и это не ошибка.

METRIKA_COUNTER = "112192205"
METRIKA_TAG_SRC = "mc.yandex.ru/metrika/tag.js"
GA_ID = "G-VJF4MZH5PE"
GA_TAG_SRC = "https://www.googletagmanager.com/gtag/js?id=" + GA_ID
GA_CONFIG = "gtag('config', '" + GA_ID
COOKIE_NOTICE_SCRIPT = 'data-script="cookie-notice"'
TO_TOP_SCRIPT = 'data-script="to-top"'
BACK_LINK_SCRIPT = 'data-script="back-link"'
SEARCH_SCRIPT = 'data-script="search"'

_SCRIPT_BLOCK = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.I | re.S)
_SCRIPT_TYPE = re.compile(r"""\btype\s*=\s*["']?([^"'\s>]+)""", re.I)
_SCRIPT_SRC = re.compile(r"""\bsrc\s*=\s*["']([^"']*)["']""", re.I)


def assert_only_allowed_scripts(body: str, where: str = "") -> None:
    """Исполняемые `<script>` на странице — только из белого списка.

    Разрешены семеро: счётчик Метрики (T-90), два скрипта тега Google Analytics
    (T-145: внешний загрузчик и инлайн с `config`) и плашка согласия на куки
    (T-95) — на каждой странице, как и подсказки поиска в шапке;
    кнопка «Наверх» (T-100) — на длинных, память выдачи для кнопки «В каталог» (T-154) — на каталоге и карточке; отсутствие
    двух последних ошибкой не считается. Исполняемым считается тег без атрибута
    `type` либо с `type` из семейства javascript. `type="application/ld+json"`
    это данные, а не код: такие теги пропускаются (микроразметка T-83).
    """
    tail = f" ({where})" if where else ""
    metrika = ga_loader = ga_config = notice = to_top = back_link = search = 0
    foreign = []
    for attrs, code in _SCRIPT_BLOCK.findall(body):
        found = _SCRIPT_TYPE.search(attrs)
        kind = (found.group(1).lower() if found else "text/javascript")
        if kind not in ("text/javascript", "application/javascript", "module"):
            continue
        src = _SCRIPT_SRC.search(attrs)
        if src and src.group(1) == GA_TAG_SRC and not code.strip():
            ga_loader += 1
        elif METRIKA_TAG_SRC in code:
            metrika += 1
        elif GA_CONFIG in code:
            ga_config += 1
        elif COOKIE_NOTICE_SCRIPT in attrs:
            notice += 1
        elif TO_TOP_SCRIPT in attrs:
            to_top += 1
        elif BACK_LINK_SCRIPT in attrs:
            back_link += 1
        elif SEARCH_SCRIPT in attrs:
            search += 1
        else:
            foreign.append(attrs.strip() or code.strip()[:120])

    assert not foreign, f"на странице посторонний исполняемый script{tail}: {foreign}"
    assert metrika == 1, (
        f"счётчиков Метрики на странице {metrika}, а должен быть один{tail}")
    assert ga_loader == 1, (
        f"загрузчиков Google Analytics на странице {ga_loader}, а должен быть один{tail}")
    assert ga_config == 1, (
        f"инлайн-скриптов Google Analytics на странице {ga_config}, а должен быть один{tail}")
    assert notice <= 1, f"плашка согласия на куки задвоилась{tail}"
    assert to_top <= 1, f"скрипт кнопки «Наверх» задвоился{tail}"
    assert search <= 1, f"скрипт подсказок поиска задвоился{tail}"
    assert back_link <= 1, f"скрипт памяти выдачи задвоился{tail}"
    assert METRIKA_COUNTER in body, f"на странице нет номера счётчика {METRIKA_COUNTER}{tail}"


class _FormParser(HTMLParser):
    """Собирает формы страницы: атрибуты, скрытые поля, кнопки и их текст."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms: list[dict] = []
        self._form: dict | None = None
        self._button: dict | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self._form = {"attrs": a, "fields": {}, "buttons": []}
            self.forms.append(self._form)
        elif self._form is None:
            return
        elif tag == "input" and a.get("name"):
            self._form["fields"][a["name"]] = a.get("value") or ""
        elif tag == "button":
            self._button = {"attrs": a, "text": ""}
            self._form["buttons"].append(self._button)

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None
        elif tag == "button" and self._button is not None:
            self._button["text"] = " ".join(self._button["text"].split())
            self._button = None

    def handle_data(self, data):
        if self._button is not None:
            self._button["text"] += data


def forms(body: str, action: str | None = None) -> list[dict]:
    """Формы страницы с раскодированными значениями полей (T-155).

    `action` сравнивается по пути, без якоря: у формы «Ещё» якорь лежит в нём.
    Каждая форма — `{"attrs", "fields", "buttons"}`, кнопка — `{"attrs", "text"}`.
    """
    p = _FormParser()
    p.feed(body)
    if action is None:
        return p.forms
    return [f for f in p.forms if (f["attrs"].get("action") or "").split("#")[0] == action]


class _ChipParser(HTMLParser):
    """Чипы колонки фильтров: ссылки `a.chip` и кнопки `button.chip` (T-158).

    Текст чипа без квадрата площадки (`span.dot`): у чипа площадки там код
    «TG», и имя стало бы «TGTelegram»."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.chips: list[dict] = []
        self._chip: dict | None = None
        self._dot = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag in ("a", "button") and "chip" in classes:
            self._chip = {"tag": tag, "on": "on" in classes, "attrs": a, "text": ""}
            self.chips.append(self._chip)
        elif self._chip is not None and tag == "span" and "dot" in classes:
            self._dot += 1

    def handle_endtag(self, tag):
        if tag == "span" and self._dot:
            self._dot -= 1
        elif tag in ("a", "button") and self._chip is not None:
            self._chip["text"] = " ".join(self._chip["text"].split())
            self._chip = None

    def handle_data(self, data):
        if self._chip is not None and not self._dot:
            self._chip["text"] += data


def chips(fragment: str) -> list[dict]:
    """Чипы куска разметки по порядку: `{"tag", "on", "attrs", "text", "target"}`.

    `target` — адрес, который откроется по клику: у ссылки это `href`, у
    кнопки его собирает браузер, как при отправке GET-формы: `formaction`,
    `?`, поле `name=value` в кодировке формы (T-158)."""
    p = _ChipParser()
    p.feed(fragment)
    for c in p.chips:
        a = c["attrs"]
        if c["tag"] == "a":
            c["target"] = a.get("href")
        else:
            c["target"] = a.get("formaction", "") + "?" + urlencode({a["name"]: a["value"]})
    return p.chips


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

_DSN = os.getenv("SHOWCASE_TEST_DSN") or ""
if not _DSN:
    pytest.skip(
        "SHOWCASE_TEST_DSN не задан — тесты шва 3 пропущены. "
        "Строка вида postgresql://<пользователь>@localhost/datacollector_showcase_test в .env",
        allow_module_level=True,
    )

_HOST = (urlparse(_DSN).hostname or "").lower()
if _HOST not in ("localhost", "127.0.0.1", "::1", ""):
    pytest.skip(
        f"SHOWCASE_TEST_DSN смотрит на '{_HOST}', а не на localhost — тесты пишут в базу "
        "и на нелокальной работать отказываются",
        allow_module_level=True,
    )

import psycopg2
import psycopg2.extras

LAYER_SQL = (Path(__file__).parent / "layer.sql").read_text(encoding="utf-8")

NOW = datetime.now(timezone.utc)


def _reset(dsn: str) -> None:
    conn = psycopg2.connect(dsn)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'dump\\_%'")
            for (name,) in cur.fetchall():
                cur.execute(f'DROP SCHEMA "{name}" CASCADE')
            cur.execute("DROP TABLE IF EXISTS build_meta")
            cur.execute("""
                CREATE TABLE build_meta (
                    schema_name      TEXT PRIMARY KEY,
                    built_at         TIMESTAMPTZ NOT NULL,
                    channels_total   INTEGER NOT NULL DEFAULT 0,
                    posts_total      INTEGER NOT NULL DEFAULT 0,
                    empty_feed_share DOUBLE PRECISION NOT NULL DEFAULT 0,
                    categories_covered INTEGER NOT NULL DEFAULT 0,
                    er_covered         INTEGER NOT NULL DEFAULT 0,
                    is_live          BOOLEAN NOT NULL DEFAULT FALSE
                )
            """)
            # T-67: таблица обращений живёт в public и схему не пересоздаёт —
            # чистим руками, чтобы прогоны тестов не копили чужие строки.
            cur.execute("SELECT to_regclass('public.data_report')")
            if cur.fetchone()[0]:
                cur.execute("DELETE FROM public.data_report")
            # Паспорта каналов — тоже в public; таблицу ставит сама миграция.
            cur.execute((Path(__file__).resolve().parent.parent / "deploy" / "migrations" /
                         "2026-12-24_channel_passport.sql").read_text(encoding="utf-8"))
            cur.execute((ROOT / "deploy" / "migrations" / "2026-12-25_front_v2.sql").read_text(encoding="utf-8"))
            cur.execute((ROOT / "deploy" / "migrations" / "2026-12-25_channel_topic.sql").read_text(encoding="utf-8"))
            cur.execute((ROOT / "deploy" / "migrations" / "2026-12-26_feedback.sql").read_text(encoding="utf-8"))
            cur.execute("DELETE FROM public.feedback")
            cur.execute("DELETE FROM public.channel_topic")
            cur.execute((ROOT / "deploy" / "migrations" / "2026-12-26_channel_removed.sql").read_text(encoding="utf-8"))
            cur.execute("DELETE FROM public.channel_removed")
            cur.execute((ROOT / "deploy" / "migrations" / "2026-12-25_channel_near.sql").read_text(encoding="utf-8"))
            cur.execute("DELETE FROM public.channel_near")
            cur.execute("DELETE FROM public.company_kind")
            cur.execute("DELETE FROM public.channel_passport")
    finally:
        conn.close()


class Layer:
    """Засев публичного слоя: сборщика тут нет, строки кладутся руками.

    Так тесты быстрые и позволяют собрать состояние, которого сборщик не
    создаёт (канал без истории, лента из одного рекламного поста).
    """

    def __init__(self, dsn: str, schema: str):
        self.dsn = dsn
        self.schema = schema
        self.conn = psycopg2.connect(dsn)
        self.conn.autocommit = True
        with self.conn.cursor() as cur:
            cur.execute(LAYER_SQL.replace("{schema}", schema))

    def _insert(self, table: str, row: dict) -> None:
        cols = ", ".join(row)
        holders = ", ".join(["%s"] * len(row))
        with self.conn.cursor() as cur:
            cur.execute(f'INSERT INTO "{self.schema}".{table} ({cols}) VALUES ({holders})',
                        list(row.values()))

    def columns(self, table: str) -> list[str]:
        """Состав колонок таблицы слоя: им проверяется, чего в слое нет."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = %s AND table_name = %s",
                        (self.schema, table))
            return [name for (name,) in cur.fetchall()]

    # ── строки слоя ──────────────────────────────────────────────────────
    def channel(self, id: int, platform: str = "tg", username: str = "example_channel", **kw):
        row = dict(
            id=id, platform=platform, username=username,
            username_lower=username.lower(),
            url=f"https://t.me/{username}",
            display_name=f"Канал {username}", description="Описание канала",
            avatar_file=None, blogger_id=None, blogger_has_siblings=False,
            wowblogger_slug=None,
            subscribers=120_000, views_avg=None, coverage_ratio=18.5, er_percent=4.2,
            posts_30d=12, ads_30d=3, ad_share_30d=25.0,
            views_organic=22_200, views_ad=15_400, views_drop=-30.6, views_spread=18.0,
            last_post_at=NOW - timedelta(days=1), growth_90d=7.5,
            adv_total=4, adv_repeat=1, adv_window_days=180,
            stats_scraped_at=NOW - timedelta(hours=6),
            changed_at=NOW - timedelta(hours=6), built_at=NOW,
        )
        row.update(kw)
        self._insert("channel", row)
        return id

    def post(self, channel_id: int, post_id: str, days_ago: int | None = None, **kw):
        if days_ago is not None:
            kw.setdefault("posted_at", NOW - timedelta(days=days_ago))
        row = dict(
            channel_id=channel_id, platform_post_id=post_id,
            text="Текст публикации", url=f"https://t.me/c/{post_id}",
            views=20_000, likes=100, reactions=120, comments=15,
            is_ad=False, posted_at=NOW - timedelta(days=1),
        )
        row.update(kw)
        self._insert("channel_post", row)

    def history(self, channel_id: int, points: list[tuple]):
        with self.conn.cursor() as cur:
            psycopg2.extras.execute_values(
                cur, f'INSERT INTO "{self.schema}".channel_history '
                     "(channel_id, point_date, subscribers) VALUES %s",
                [(channel_id, d, s) for d, s in points])

    def category(self, channel_id: int, name: str, slug: str):
        with self.conn.cursor() as cur:
            cur.execute(f'INSERT INTO "{self.schema}".channel_category '
                        "(channel_id, category_name, category_slug) VALUES (%s, %s, %s)",
                        (channel_id, name, slug))

    def alias(self, channel_id: int, username: str, platform: str = "tg"):
        """Прежний адрес канала (T-83): по нему страница отвечает переездом."""
        with self.conn.cursor() as cur:
            cur.execute(f'INSERT INTO "{self.schema}".channel_alias '
                        "(platform, username_lower, channel_id) VALUES (%s, %s, %s)",
                        (platform, username.lower(), channel_id))

    def section(self, platform: str = "", slug: str = "", *, name: str | None = None,
                channels: int = 0, subs_median: int | None = None,
                views_median: int | None = None, ads_share: float | None = None):
        """Цифры раздела, как их кладёт сборщик: пустая строка значит «все»."""
        self._insert("section", dict(
            platform=platform, category_slug=slug, category_name=name,
            channels=channels, subs_median=subs_median, views_median=views_median,
            ads_share=ads_share))

    def city(self, slug: str, name: str, name_gen: str):
        """Город из справочника сборщика (T-133)."""
        self._insert("city", dict(city_slug=slug, name=name, name_gen=name_gen))

    def city_section(self, platform: str, slug: str, *, channels: int = 0,
                     subs_median: int | None = None, views_median: int | None = None,
                     ads_share: float | None = None):
        """Цифры пары «площадка + город» (T-133): считаются по местным каналам."""
        self._insert("city_section", dict(
            platform=platform, city_slug=slug, channels=channels,
            subs_median=subs_median, views_median=views_median, ads_share=ads_share))

    def sibling(self, channel_id: int, sibling_id: int):
        with self.conn.cursor() as cur:
            cur.execute(f'INSERT INTO "{self.schema}".channel_sibling '
                        "(channel_id, sibling_channel_id) VALUES (%s, %s)",
                        (channel_id, sibling_id))

    def advertiser(self, channel_id: int, label: str, rank: int = 1, **kw):
        row = dict(channel_id=channel_id, label=label, inn=None, ogrn=None,
                   entity_type="ul", placements_count=2,
                   last_placed_at=NOW - timedelta(days=10), rank=rank)
        row.update(kw)
        self._insert("channel_advertiser", row)

    # ── T-160.1: цифры подборок и склеенные тематики ─────────────────────
    # Ключ подборки как у `section`: пустая строка значит «все». Площадка
    # ('tg', '', ''), тематика ('', slug, ''), пара ('tg', slug, ''),
    # город × площадка ('tg', '', город), общая страница города ('', '', город).
    def category_alias(self, slug: str, main_slug: str):
        self._insert("category_alias", dict(slug=slug, main_slug=main_slug))

    def landing_stats(self, platform: str = "", slug: str = "", city: str = "", **kw):
        row = dict(platform=platform, category_slug=slug, city_slug=city,
                   channels=30, ads_share=33.0, views_median=1_130, posts_median=12,
                   growth_median=1.5, growing_share=60.0, growth_n=20,
                   companies=12, ip_count=0, ip_channels=0, base="")
        row.update(kw)
        self._insert("landing_stats", row)

    def landing_slice(self, kind: str, channel_ids: list[int], platform: str = "",
                      slug: str = "", city: str = ""):
        for rank, cid in enumerate(channel_ids, start=1):
            self._insert("landing_slice", dict(platform=platform, category_slug=slug,
                                               city_slug=city, kind=kind, rank=rank,
                                               channel_id=cid))

    def landing_advertiser(self, rank: int, label: str, channels: int, *,
                           inn: str | None = None, placements: int | None = None,
                           platform: str = "", slug: str = "", city: str = ""):
        self._insert("landing_advertiser", dict(
            platform=platform, category_slug=slug, city_slug=city, rank=rank, label=label,
            inn=inn or f"{7700000000 + rank}", channels=channels,
            placements=placements if placements is not None else channels * 2))

    def landing_fact(self, rank: int, kind: str, direction: str | None = None, *,
                     platform: str = "", slug: str = "", city: str = "", **kw):
        row = dict(platform=platform, category_slug=slug, city_slug=city, rank=rank,
                   kind=kind, direction=direction, value=None, base_value=None, band=None,
                   band_n=None, variant=0, label=None, channel_id=None)
        row.update(kw)
        self._insert("landing_fact", row)

    # ── T-146: место в подборках и вывод карточки ────────────────────────
    def place(self, channel_id: int, *, platform: str = "tg", slug: str = "",
              city: str = "", rank: int = 1, total: int = 10, compare: bool = False):
        """Место канала в подборке: тематика (`slug`) или город (`city`)."""
        self._insert("channel_place", dict(
            channel_id=channel_id, platform=platform, category_slug=slug, city_slug=city,
            rank=rank, total=total, compare=compare))

    def fact(self, channel_id: int, rank: int, kind: str, tenths: int):
        """Фраза вывода карточки: kind views, posts, ads; tenths 7–10."""
        self._insert("channel_fact", dict(channel_id=channel_id, rank=rank, kind=kind,
                                          tenths=tenths))

    def drop_card(self):
        """Схема, собранная до T-146: ни мест, ни вывода, ни новых колонок."""
        self.drop("channel_fact", "channel_place")
        with self.conn.cursor() as cur:
            cur.execute(f'ALTER TABLE "{self.schema}".channel DROP COLUMN adv_returning, '
                        "DROP COLUMN posts_week, DROP COLUMN family_subscribers")
            cur.execute(f'ALTER TABLE "{self.schema}".channel_advertiser DROP COLUMN visits')

    def drop(self, *tables: str):
        """Схема, собранная до T-160.1: этих таблиц в ней нет."""
        with self.conn.cursor() as cur:
            for table in tables:
                cur.execute(f'DROP TABLE "{self.schema}".{table}')

    def drop_landing(self):
        self.drop("landing_fact", "landing_advertiser", "landing_slice", "landing_stats")

    # ── указатель ────────────────────────────────────────────────────────
    def go_live(self, channels_total: int | None = None, *,
                categories_covered: int | None = None, er_covered: int | None = None):
        """Сделать схему боевой.

        Покрытия считаются по засеянному слою, если их не задали руками: тесты
        про пороги (плитка ER, строка о тематиках) ставят свою цифру, остальным
        достаточно честного счёта.
        """
        with self.conn.cursor() as cur:
            cur.execute(f'SELECT count(*) FROM "{self.schema}".channel')
            total = channels_total if channels_total is not None else cur.fetchone()[0]
            cur.execute(f'SELECT count(*) FROM "{self.schema}".channel WHERE er_percent IS NOT NULL')
            er = er_covered if er_covered is not None else cur.fetchone()[0]
            cur.execute(f'SELECT count(DISTINCT channel_id) FROM "{self.schema}".channel_category')
            cats = categories_covered if categories_covered is not None else cur.fetchone()[0]
            cur.execute("UPDATE build_meta SET is_live = FALSE WHERE is_live")
            cur.execute("""
                INSERT INTO build_meta (schema_name, built_at, channels_total,
                                        categories_covered, er_covered, is_live)
                VALUES (%s, %s, %s, %s, %s, TRUE)
                ON CONFLICT (schema_name) DO UPDATE SET is_live = TRUE
            """, (self.schema, NOW, total, cats, er))
        return self


def seed_podborki(layer: Layer) -> Layer:
    """Слой с подборками всех типов и цифрами T-160.1 (синтетика).

    Тематики: «Авторский блог» (tg 25, vk 3, max 10), «Новости и СМИ» (tg 12,
    без строки `landing_stats`), 18+ (tg 12). Города: Казань (tg 12, vk 3 —
    общая страница и пара tg), Тбилиси (tg 10 — только пара), Лениногорск
    (tg 9, vk 2, max 2 — общая страница без пар). Карта разделов:
    `/`, `/podborki`, `/max`, `/tg`, `/vk`, две тематики, три пары, две
    городские пары и две общие страницы города.
    """
    blog, news = "авторский-блог", "новости-и-сми"
    # Колонки каналов, которые выводят срезы.
    sliced = {
        1: dict(growth_28d=Decimal("12.46"), subs_delta_28d=1_470),
        2: dict(growth_28d=Decimal("5.4"), subs_delta_28d=32_000),
        3: dict(growth_28d=Decimal("1.5"), subs_delta_28d=12),
        4: dict(views_organic=22_200, subscribers=120_000),
        5: dict(views_organic=778_000, subscribers=1_234_567),
        131: dict(subs_delta_28d=1_200, subscribers=45_000),
        132: dict(subs_delta_28d=800, subscribers=1_234_567),
        133: dict(posts_30d=16, ad_share_30d=0, views_organic=None),
    }
    for i in range(1, 26):
        layer.channel(i, "tg", f"blog_tg_{i}", **{
            "subscribers": 200_000 - i * 1000, "display_name": f"Блог {i}",
            **sliced.get(i, {})})
        layer.category(i, "Авторский блог", blog)
    for i in range(31, 34):
        layer.channel(i, "vk", f"blog_vk_{i}", subscribers=50_000 - i)
        layer.category(i, "Авторский блог", blog)
    for i in range(131, 141):
        layer.channel(i, "max", f"blog_max_{i}", **{
            "subscribers": 40_000 - i, "display_name": f"Макс {i}", **sliced.get(i, {})})
        layer.category(i, "Авторский блог", blog)
    for i in range(41, 53):
        layer.channel(i, "tg", f"news_tg_{i}", subscribers=90_000 - i)
        layer.category(i, "Новости и СМИ", news)
    for i in range(61, 73):
        layer.channel(i, "tg", f"adult_tg_{i}", subscribers=80_000 - i)
        layer.category(i, "18+", "18")

    layer.city("kazan", "Казань", "Казани")
    layer.city("tbilisi", "Тбилиси", "Тбилиси")
    layer.city("leninogorsk", "Лениногорск", "Лениногорска")
    local = dict(is_local=True)
    for i in range(81, 93):
        layer.channel(i, "tg", f"kazan_tg_{i}", subscribers=70_000 - i * 10,
                      display_name=f"Казань {i}", city="Казань", city_slug="kazan", **local)
    for i in range(93, 96):
        layer.channel(i, "vk", f"kazan_vk_{i}", subscribers=9_000 - i,
                      city="Казань", city_slug="kazan", **local)
    for i in range(101, 111):
        layer.channel(i, "tg", f"tbilisi_tg_{i}", subscribers=8_000 - i,
                      city="Тбилиси", city_slug="tbilisi", **local)
    for i, platform in [(n, "tg") for n in range(111, 120)] + [(120, "vk"), (121, "vk"),
                                                               (122, "max"), (123, "max")]:
        layer.channel(i, platform, f"lenin_{platform}_{i}", subscribers=3_000 - i,
                      city="Лениногорск", city_slug="leninogorsk", **local)

    layer.section("", "", channels=100, views_median=400, ads_share=12.0)
    layer.section("tg", "", channels=80, views_median=379, ads_share=10.0)
    layer.section("vk", "", channels=8, views_median=1_630, ads_share=38.0)
    layer.section("max", "", channels=12, views_median=None, ads_share=84.0)
    layer.section("", blog, name="Авторский блог", channels=38, views_median=1_250,
                  ads_share=33.0)
    layer.section("tg", blog, name="Авторский блог", channels=25, views_median=1_130,
                  ads_share=33.0)
    layer.section("vk", blog, name="Авторский блог", channels=3, views_median=900,
                  ads_share=10.0)
    layer.section("max", blog, name="Авторский блог", channels=10, ads_share=50.0)
    layer.section("", news, name="Новости и СМИ", channels=12, views_median=657,
                  ads_share=52.0)
    layer.section("tg", news, name="Новости и СМИ", channels=12, views_median=657,
                  ads_share=52.0)
    layer.section("", "18", name="18+", channels=12)
    layer.section("tg", "18", name="18+", channels=12)
    layer.city_section("tg", "kazan", channels=12, views_median=700, ads_share=33.0)
    layer.city_section("vk", "kazan", channels=3)
    layer.city_section("tg", "tbilisi", channels=10)
    layer.city_section("tg", "leninogorsk", channels=9)
    layer.city_section("vk", "leninogorsk", channels=2)
    layer.city_section("max", "leninogorsk", channels=2)

    # Цифры T-160.1. Площадка: вывод из одного сравнения.
    layer.landing_stats("tg", channels=80, base="")
    layer.landing_fact(1, "views", "above", platform="tg", value=379, base_value=300,
                       band="notable")
    # MAX: срез «Больше всех прибавили» вместо охвата, «Меньше всего рекламы»
    # без охвата, вывод — крупнейший канал.
    layer.landing_stats("max", channels=12, base="", companies=0, ip_count=0)
    layer.landing_slice("abs", [131, 132], platform="max")
    layer.landing_slice("clean", [133], platform="max")
    layer.landing_fact(1, "biggest", platform="max", value=45_000, base_value=12.5,
                       channel_id=131)
    layer.landing_fact(2, "adv", "none", platform="max")
    # Тематика: без срезов и без компаний, только ИП.
    layer.landing_stats("", blog, channels=38, base="", companies=0, ip_count=2,
                        ip_channels=2)
    layer.landing_fact(1, "posts", "below", slug=blog, value=Decimal("9.5"), base_value=14,
                       band="notable")
    layer.landing_fact(2, "adv", "ip_only", slug=blog)
    # Пара tg: два среза из трёх, компании и хвост ИП, вывод из трёх фраз.
    layer.landing_stats("tg", blog, channels=25, base="tg", companies=12, ip_count=3,
                        ip_channels=2)
    layer.landing_slice("growth", [1, 2, 3], platform="tg", slug=blog)
    layer.landing_slice("reach", [4, 5], platform="tg", slug=blog)
    layer.landing_advertiser(1, 'ООО "ЗЮКВАТЕСТ"', 41, platform="tg", slug=blog)
    layer.landing_advertiser(2, 'АО "СЗ "ВЫХРЯПС"', 7, platform="tg", slug=blog)
    layer.landing_fact(1, "ads", "above", platform="tg", slug=blog, value=33, base_value=10,
                       band="x2", variant=0)
    layer.landing_fact(2, "views", "above", platform="tg", slug=blog, value=1_130,
                       base_value=379, band="x3", variant=1)
    layer.landing_fact(3, "adv", "scattered", platform="tg", slug=blog, value=41,
                       label='ООО "ЗЮКВАТЕСТ"')
    # Пара MAX тоже в карте, но строки цифр у неё нет.
    # Город × площадка меньше 20 каналов: срезов нет, вывод и одна компания.
    layer.landing_stats("tg", city="kazan", channels=12, base="local:tg", companies=1)
    layer.landing_advertiser(1, 'ООО "ГРЫМБОЛЬТ"', 3, platform="tg", city="kazan")
    layer.landing_fact(1, "biggest", platform="tg", city="kazan", value=69_190,
                       base_value=9.4, channel_id=81)
    layer.landing_fact(2, "adv", "single", platform="tg", city="kazan", value=3,
                       label='ООО "ГРЫМБОЛЬТ"')
    # Общая страница города: сравнение роста с нулевой базой.
    layer.landing_stats("", city="kazan", channels=15, base="local", companies=0)
    layer.landing_fact(1, "growth", "below", city="kazan", value=Decimal("-0.5"),
                       base_value=0)
    # Строки, которых сборщик не пишет: витрина не показывает блок и по ним.
    layer.landing_stats(channels=100)
    layer.landing_stats("", "18", channels=12)
    layer.landing_stats("tg", "18", channels=12)
    return layer


@pytest.fixture
def dsn():
    try:
        psycopg2.connect(_DSN).close()
    except psycopg2.OperationalError as exc:
        name = urlparse(_DSN).path.lstrip("/")
        pytest.skip(f"нет локальной базы витрины '{name}' ({exc.args[0].strip()[:60]}). "
                    f"Создать один раз: CREATE DATABASE {name} OWNER datacollector;")
    _reset(_DSN)
    return _DSN


@pytest.fixture
def layer(dsn):
    """Пустая схема-кандидат. Боевой её делает вызов `.go_live()`.

    Соединение закрывается за тестом: без этого каждый тест оставлял своё, и
    на девятом десятке прогон упирался в `max_connections` — падал последний
    тест, а причина выглядела как поломка в нём (T-68.1).
    """
    made = Layer(dsn, "dump_t61_test")
    try:
        yield made
    finally:
        made.conn.close()


@pytest.fixture
def make_client(dsn):
    """Клиент поверх сервиса, настроенного на тестовую базу витрины."""
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.settings import Settings

    created = []

    def _make(**kw):
        # На проде выключено; блок площадок в прежнем виде проверяется включённым.
        kw.setdefault("author_links", True)
        settings = Settings(dsn=dsn, **kw)
        client = TestClient(create_app(settings), raise_server_exceptions=False)
        created.append(client)
        return client

    yield _make
    for client in created:
        # Пул соединений закрывается руками: `lifespan` у TestClient
        # отрабатывает только через `with`, а `.close()` гасит транспорт, но не
        # базу — соединения копились до `max_connections` (T-68.1).
        client.app.state.db.close()
        client.close()


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture
def make_index(dsn, tmp_path):
    """Собрать файл поиска по боевой схеме настоящим сборщиком. Возвращает путь."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("search_index", ROOT / "deploy" / "search_index.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def _make() -> str:
        path = tmp_path / "search.sqlite"
        assert module.run(dsn, path, alert=lambda text: pytest.fail(text))
        return str(path)
    return _make
