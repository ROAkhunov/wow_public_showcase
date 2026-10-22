-- T-163. Состояние отправителя IndexNow: схема дампа и адреса прошлой удачной
-- отправки.
--
-- Живёт в public базы showcase, как и data_report (T-67): схемы dump_*
-- дропаются при ротации, а сравнивать новый открытый состав надо с прошлым.
-- Бэкап public (deploy/backup-public-schema.sh) уносит её вместе со всем.
-- Строка одна: CHECK держит таблицу в одну строку, её перезаписывает каждая
-- удачная отправка.
--
-- Применять на проде вручную до раскатки кода:
--   psql "$SHOWCASE_DSN" -f deploy/migrations/2026-10-22_t163_indexnow_state.sql

CREATE TABLE IF NOT EXISTS public.indexnow_state (
    id          BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (id),
    schema_name TEXT NOT NULL,
    urls        TEXT[] NOT NULL,
    sent_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
