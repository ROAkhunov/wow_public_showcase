-- Контракт публичного слоя глазами витрины (копия состава из T-60,
-- `showcase/layer.sql` в WOW_claude_datacollector).
--
-- Зачем копия. Сервис живёт в своём репозитории и в тестах не может дотянуться
-- до сборщика, а шов 3 требует засеянной базы витрины. Источник правды по
-- составу — спека (`docs/showcase-spec-live-site.md`, раздел «Публичный слой»),
-- и расходиться этот файл с ней не имеет права: разъехались — правится спека,
-- потом оба репозитория.
--
-- {schema} подставляется фикстурой.

CREATE SCHEMA "{schema}";

CREATE TABLE "{schema}".channel (
    id                   BIGINT PRIMARY KEY,
    platform             TEXT NOT NULL,
    username             TEXT NOT NULL,
    username_lower       TEXT NOT NULL,
    url                  TEXT,
    display_name         TEXT,
    description          TEXT,
    avatar_file          TEXT,
    blogger_id           BIGINT,
    blogger_has_siblings BOOLEAN NOT NULL DEFAULT FALSE,
    wowblogger_slug      TEXT,

    subscribers          BIGINT,
    views_avg            INTEGER,
    coverage_ratio       DOUBLE PRECISION,
    er_percent           DOUBLE PRECISION,

    posts_30d            INTEGER NOT NULL DEFAULT 0,
    ads_30d              INTEGER NOT NULL DEFAULT 0,
    ad_share_30d         DOUBLE PRECISION,

    views_organic        BIGINT,
    views_ad             BIGINT,
    views_drop           DOUBLE PRECISION,
    views_spread         DOUBLE PRECISION,

    last_post_at         TIMESTAMPTZ,
    growth_90d           DOUBLE PRECISION,
    -- T-160.1. Прирост подписчиков за 28 дней до последней точки истории (не
    -- старше двух недель): в процентах только от базы 1 000, штуками от любой.
    -- NULL, если точки на 28 дней раньше нет или последняя старше.
    growth_28d           NUMERIC,
    subs_delta_28d       INTEGER,

    adv_total            INTEGER NOT NULL DEFAULT 0,
    adv_repeat           INTEGER NOT NULL DEFAULT 0,
    adv_window_days      INTEGER,
    -- T-146. Рекламодателей с visits от 2.
    adv_returning        INTEGER NOT NULL DEFAULT 0,

    -- T-146. Постов в неделю (posts_30d·7/30, половина вверх), NULL меньше
    -- одного; подписчики канала и его соседей, NULL без соседей.
    posts_week           INTEGER,
    family_subscribers   BIGINT,

    stats_scraped_at     TIMESTAMPTZ,
    -- T-83: когда карточка изменилась на самом деле. Едет в sitemap как
    -- lastmod вместо built_at, одинакового у всех строк дампа.
    changed_at           TIMESTAMPTZ,
    built_at             TIMESTAMPTZ NOT NULL,

    -- T-133. Город канала и признак «местный». city_slug пуст у города вне
    -- справочника сборщика: город есть, страницы у него нет.
    city                 TEXT,
    city_slug            TEXT,
    is_local             BOOLEAN NOT NULL DEFAULT FALSE,

    -- T-160. Группа карточки в индексе: indexed, first, wave-<N>. NULL —
    -- закрыта, страница отвечает с `noindex, follow` и в карту не входит.
    index_grp            TEXT,

    UNIQUE (platform, username_lower)
);

CREATE TABLE "{schema}".channel_post (
    channel_id       BIGINT NOT NULL REFERENCES "{schema}".channel(id) ON DELETE CASCADE,
    platform_post_id TEXT NOT NULL,
    text             TEXT,
    url              TEXT,
    views            BIGINT,
    likes            INTEGER,
    reactions        INTEGER,
    comments         INTEGER,
    is_ad            BOOLEAN NOT NULL DEFAULT FALSE,
    posted_at        TIMESTAMPTZ,
    PRIMARY KEY (channel_id, platform_post_id)
);

CREATE INDEX ON "{schema}".channel_post (channel_id, posted_at DESC);

CREATE TABLE "{schema}".channel_history (
    channel_id  BIGINT NOT NULL REFERENCES "{schema}".channel(id) ON DELETE CASCADE,
    point_date  DATE NOT NULL,
    subscribers BIGINT,
    PRIMARY KEY (channel_id, point_date)
);

CREATE TABLE "{schema}".channel_category (
    channel_id    BIGINT NOT NULL REFERENCES "{schema}".channel(id) ON DELETE CASCADE,
    category_name TEXT NOT NULL,
    category_slug TEXT NOT NULL,
    PRIMARY KEY (channel_id, category_slug)
);

CREATE INDEX ON "{schema}".channel_category (category_slug);

CREATE TABLE "{schema}".channel_sibling (
    channel_id         BIGINT NOT NULL REFERENCES "{schema}".channel(id) ON DELETE CASCADE,
    sibling_channel_id BIGINT NOT NULL REFERENCES "{schema}".channel(id) ON DELETE CASCADE,
    PRIMARY KEY (channel_id, sibling_channel_id)
);

CREATE TABLE "{schema}".channel_advertiser (
    channel_id       BIGINT NOT NULL REFERENCES "{schema}".channel(id) ON DELETE CASCADE,
    label            TEXT NOT NULL,
    inn              TEXT,
    ogrn             TEXT,
    entity_type      TEXT,
    placements_count INTEGER NOT NULL DEFAULT 0,
    last_placed_at   TIMESTAMPTZ,
    rank             INTEGER NOT NULL,
    -- T-146. Заходы рекламодателя в канал за окно; поток пишется 1.
    visits           INTEGER NOT NULL DEFAULT 1 CHECK (visits >= 1),
    PRIMARY KEY (channel_id, rank)
);

-- T-83. Прежние адреса канала: имя на площадке меняется, а адрес страницы
-- собран из имени. Наполняет сборщик, сравнивая со вчерашним дампом.
CREATE TABLE "{schema}".channel_alias (
    platform       TEXT NOT NULL,
    username_lower TEXT NOT NULL,
    channel_id     BIGINT NOT NULL REFERENCES "{schema}".channel(id) ON DELETE CASCADE,
    PRIMARY KEY (platform, username_lower)
);

CREATE INDEX ON "{schema}".channel_alias (channel_id);

-- T-83. Цифры разделов: корень, площадка, тематика и пара «площадка +
-- тематика». Пустая строка в ключе значит «все».
CREATE TABLE "{schema}".section (
    platform      TEXT NOT NULL DEFAULT '',
    category_slug TEXT NOT NULL DEFAULT '',
    category_name TEXT,
    channels      INTEGER NOT NULL DEFAULT 0,
    subs_median   BIGINT,
    views_median  BIGINT,
    ads_share     DOUBLE PRECISION,
    PRIMARY KEY (platform, category_slug)
);

-- T-133. Городские страницы: справочник городов, у которых есть хоть один
-- местный канал со слагом, и цифры по паре «площадка + город» по тем же
-- формулам, что section. Порог посадочной страницы проверяет витрина.
CREATE TABLE "{schema}".city (
    city_slug TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    name_gen  TEXT NOT NULL
);

CREATE TABLE "{schema}".city_section (
    platform     TEXT NOT NULL,
    city_slug    TEXT NOT NULL REFERENCES "{schema}".city(city_slug),
    channels     INTEGER NOT NULL DEFAULT 0,
    subs_median  BIGINT,
    views_median BIGINT,
    ads_share    DOUBLE PRECISION,
    PRIMARY KEY (platform, city_slug)
);

-- T-160.1. Адреса склеенных тематик-дублей: slug рубрики, которая ссылается на
-- другую, и slug основной. Витрина отвечает по ним 301 на основную.
CREATE TABLE "{schema}".category_alias (
    slug      TEXT PRIMARY KEY,
    main_slug TEXT NOT NULL
);

-- T-160.1. Цифры подборок для блока «Что в подборке». Ключ подборки как у
-- section: пустая строка значит «все». Площадка ('tg', '', ''), тематика
-- ('', '<slug>', ''), пара ('tg', '<slug>', ''), город × площадка
-- ('tg', '', '<город>'), общая страница города ('', '', '<город>'). Строки у
-- подборок карты разделов, кроме главной. Считает сборщик, витрина выводит.
CREATE TABLE "{schema}".landing_stats (
    platform      TEXT NOT NULL DEFAULT '',
    category_slug TEXT NOT NULL DEFAULT '',
    city_slug     TEXT NOT NULL DEFAULT '',
    channels      INTEGER NOT NULL DEFAULT 0,
    ads_share     DOUBLE PRECISION,
    views_median  BIGINT,
    posts_median  NUMERIC,
    growth_median DOUBLE PRECISION,
    growing_share DOUBLE PRECISION,
    growth_n      INTEGER NOT NULL DEFAULT 0,
    companies     INTEGER NOT NULL DEFAULT 0,
    ip_count      INTEGER NOT NULL DEFAULT 0,
    ip_channels   INTEGER NOT NULL DEFAULT 0,
    -- база сравнения вывода: '' вся база, 'tg' площадка, 'local:tg' местные
    -- каналы площадки, 'local' все местные каналы.
    base          TEXT NOT NULL,
    PRIMARY KEY (platform, category_slug, city_slug)
);

-- Срезы подборки: growth, reach или abs (у MAX), clean; до 5 каналов в каждом.
CREATE TABLE "{schema}".landing_slice (
    platform      TEXT NOT NULL DEFAULT '',
    category_slug TEXT NOT NULL DEFAULT '',
    city_slug     TEXT NOT NULL DEFAULT '',
    kind          TEXT NOT NULL,
    rank          INTEGER NOT NULL,
    channel_id    BIGINT NOT NULL REFERENCES "{schema}".channel(id) ON DELETE CASCADE,
    PRIMARY KEY (platform, category_slug, city_slug, kind, rank)
);

-- Компании-рекламодатели подборки за 180 дней, первые 8. Только компании с
-- 10-значным ИНН: имён и ИНН ИП здесь нет (T-139).
CREATE TABLE "{schema}".landing_advertiser (
    platform      TEXT NOT NULL DEFAULT '',
    category_slug TEXT NOT NULL DEFAULT '',
    city_slug     TEXT NOT NULL DEFAULT '',
    rank          INTEGER NOT NULL,
    label         TEXT NOT NULL,
    inn           TEXT NOT NULL,
    channels      INTEGER NOT NULL,
    placements    INTEGER NOT NULL,
    PRIMARY KEY (platform, category_slug, city_slug, rank)
);

-- Вывод подборки: факты и ключи, слова подставляет витрина. kind: ads, views,
-- growth, posts, biggest, adv; direction: above, below, у adv вид фразы
-- (leader, local_leader, scattered, few, single, ip_only, none).
CREATE TABLE "{schema}".landing_fact (
    platform      TEXT NOT NULL DEFAULT '',
    category_slug TEXT NOT NULL DEFAULT '',
    city_slug     TEXT NOT NULL DEFAULT '',
    rank          INTEGER NOT NULL,
    kind          TEXT NOT NULL,
    direction     TEXT,
    value         DOUBLE PRECISION,
    base_value    DOUBLE PRECISION,
    band          TEXT,
    band_n        INTEGER,
    variant       INTEGER NOT NULL,
    label         TEXT,
    channel_id    BIGINT REFERENCES "{schema}".channel(id) ON DELETE CASCADE,
    PRIMARY KEY (platform, category_slug, city_slug, rank)
);

-- T-146. Место канала в подборках «тематика × площадка» и «город × площадка»
-- (порядок каталога) и подборка, с которой сравнивает вывод (compare).
CREATE TABLE "{schema}".channel_place (
    channel_id    BIGINT NOT NULL REFERENCES "{schema}".channel(id) ON DELETE CASCADE,
    platform      TEXT NOT NULL,
    category_slug TEXT NOT NULL DEFAULT '',
    city_slug     TEXT NOT NULL DEFAULT '',
    rank          INTEGER NOT NULL,
    total         INTEGER NOT NULL,
    compare       BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (channel_id, platform, category_slug, city_slug)
);

-- T-146. Вывод карточки: kind views, posts, ads; tenths 7–9, 10 — «почти всех».
CREATE TABLE "{schema}".channel_fact (
    channel_id BIGINT NOT NULL REFERENCES "{schema}".channel(id) ON DELETE CASCADE,
    rank       INTEGER NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('views', 'posts', 'ads')),
    tenths     SMALLINT NOT NULL CHECK (tenths BETWEEN 7 AND 10),
    PRIMARY KEY (channel_id, rank)
);

-- T-213.6. Доля рекламы по закрытым неделям для /reklama-v-telegram.
CREATE TABLE "{schema}".ad_share_week (
    platform  TEXT NOT NULL,
    week      DATE NOT NULL,
    share     DOUBLE PRECISION,
    channels  INTEGER NOT NULL,
    counted   INTEGER NOT NULL,
    closed_on DATE NOT NULL,
    PRIMARY KEY (platform, week)
);
CREATE TABLE "{schema}".ad_share_rules (
    seen_on DATE NOT NULL
);
