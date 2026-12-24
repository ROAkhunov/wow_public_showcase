-- Паспорт канала: короткое описание, составленное нейросетью по публикациям.
--
-- Живёт в public базы showcase, как и data_report (T-67): схемы dump_*
-- дропаются при ротации. Таблицу целиком обновляет deploy/passport_load.py,
-- сайт только читает. Восстанавливать из бэкапа нечего: источник пришлёт всё
-- следующей ночью, поэтому данные в бэкап public не идут.
--
-- Применять на проде вручную до раскатки кода:
--   psql "$SHOWCASE_DSN" -f deploy/migrations/2026-12-24_channel_passport.sql

CREATE TABLE IF NOT EXISTS public.channel_passport (
    channel_id BIGINT PRIMARY KEY,
    about      TEXT NOT NULL,
    readers    TEXT,
    geo        TEXT,
    made_on    DATE NOT NULL
);
