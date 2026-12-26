-- Каналы, которых на сайте быть не должно (решение CEO 26.12.2026).
--
-- Считает etl/fomobase_topics.py в репозитории wow-mcp, присылает deploy/passport_load.py (формат 5). Сайт отвечает
-- по ним 404 и не показывает в списках, поиске и карте. Восстанавливать из бэкапа нечего: пришлют следующей ночью.
--
-- Применять на проде вручную до раскатки кода, той же ролью, что у сайта: иначе он таблицу не прочитает.

CREATE TABLE IF NOT EXISTS public.channel_removed (
    channel_id BIGINT PRIMARY KEY
);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fomobase_passport') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.channel_removed TO fomobase_passport;
    END IF;
END $$;
