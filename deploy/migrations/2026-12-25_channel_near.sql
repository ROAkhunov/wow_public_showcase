-- Свои связи каналов и похожие каналы (решение CEO 25.12.2026).
--
-- links — этот же канал в других соцсетях, alike — ближайшие по смыслу каналы той же площадки. Считает
-- etl/fomobase_links.py в репозитории wow-mcp по открытым данным, присылает deploy/passport_load.py (формат 3).
-- Профили WOWBLOGGER для связей не используются. Восстанавливать из бэкапа нечего: пришлют следующей ночью.
--
-- Применять на проде вручную до раскатки кода, под владельцем базы.

CREATE TABLE IF NOT EXISTS public.channel_near (
    channel_id BIGINT PRIMARY KEY,
    links      BIGINT[] NOT NULL,
    alike      BIGINT[] NOT NULL
);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fomobase_passport') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.channel_near TO fomobase_passport;
    END IF;
END $$;
