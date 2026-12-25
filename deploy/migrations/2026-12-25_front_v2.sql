-- Новый фронт: два поля паспорта и род занятий рекламодателей (решение CEO 25.12.2026).
--
-- Обе вещи составлены нейросетью, присылает их deploy/passport_load.py (формат 2).
-- Восстанавливать из бэкапа нечего: источник пришлёт всё следующей ночью.
--
-- Применять на проде вручную до раскатки кода, под владельцем базы.

ALTER TABLE public.channel_passport ADD COLUMN IF NOT EXISTS advertised TEXT;
ALTER TABLE public.channel_passport ADD COLUMN IF NOT EXISTS avoid TEXT;

-- Только организации: ИНН из 10 цифр. Предпринимателей здесь нет и быть не может.
CREATE TABLE IF NOT EXISTS public.company_kind (
    inn     TEXT PRIMARY KEY CHECK (inn ~ '^[0-9]{10}$'),
    kind    TEXT NOT NULL,
    made_on DATE NOT NULL DEFAULT CURRENT_DATE
);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fomobase_passport') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.company_kind TO fomobase_passport;
    END IF;
END $$;
