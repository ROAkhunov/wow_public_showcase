-- Темы каналов по их собственным постам (решение CEO 25.12.2026).
--
-- Считает etl/fomobase_topics.py в репозитории wow-mcp, присылает deploy/passport_load.py (формат 4), читает
-- сборщик дампа (showcase/builder.py): из этой таблицы он заполняет channel_category. Сайт её не читает.
-- Восстанавливать из бэкапа нечего: пришлют следующей ночью. Пустая таблица останавливает сборку дампа.
--
-- Применять на проде вручную до раскатки кода, под владельцем базы.

CREATE TABLE IF NOT EXISTS public.channel_topic (
    channel_id BIGINT PRIMARY KEY,
    slugs      TEXT[] NOT NULL
);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fomobase_passport') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.channel_topic TO fomobase_passport;
    END IF;
END $$;
