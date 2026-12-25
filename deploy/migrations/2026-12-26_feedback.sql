-- Отзывы нового фронта: пять форм итогового дизайна (план утверждён CEO 25.12.2026).
--
-- Живёт в public, как и data_report (T-67): схемы dump_* дропаются при ротации.
-- Контакт — персональные данные: наружу не уезжает, строка живёт год
-- (`purge_expired` в deploy/report_sender.py). Прежняя форма /report пишет в data_report.
--
-- Применять на проде вручную до раскатки кода, под владельцем базы:
--   psql "$SHOWCASE_DSN" -f deploy/migrations/2026-12-26_feedback.sql

CREATE TABLE IF NOT EXISTS public.feedback (
    id             BIGSERIAL PRIMARY KEY,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- wrong: данные неверны, service: отзыв о сервисе, add: добавить канал,
    -- found: нашли ли подходящий канал, passport: похоже ли описание на правду.
    kind           TEXT NOT NULL CHECK (kind IN ('wrong', 'service', 'add', 'found', 'passport')),
    platform       TEXT,
    username_lower TEXT,
    display_name   TEXT,
    page           TEXT,
    fields         TEXT[] NOT NULL DEFAULT '{}',
    vote           BOOLEAN,
    details        TEXT NOT NULL DEFAULT '',
    contact        TEXT,
    own            BOOLEAN NOT NULL DEFAULT FALSE,
    -- цифры канала, которые сайт показывал в этот момент.
    shown          JSONB,
    passport_on    DATE,
    sent_at        TIMESTAMPTZ,
    send_attempts  INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS feedback_unsent_idx ON public.feedback (created_at) WHERE sent_at IS NULL;
