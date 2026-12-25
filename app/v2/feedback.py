"""Формы отзывов нового фронта: что пришло и что из этого берём.

Обязательных полей нет, кроме ссылки в «Не нашли свой канал?». Лишнее и мусор
отбрасываются молча: человек написал нам, а не заполнял анкету. Контакт —
персональные данные: в уведомление он не идёт (`deploy/report_sender.py`).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.report import channel_params, safe_back
from app.settings import PLATFORMS

#: что отметить в «Данные неверны?» и «Что помешало?»: код в базе → надпись.
WRONG = {"subs": "Подписчики", "views": "Просмотры", "ads": "Рекламодатели", "about": "Описание",
         "place": "Тема или город", "closed": "Канал закрыт"}
WHY = {"topic": "Каналы не по теме", "few": "Мало каналов", "filter": "Нет нужного условия",
       "trust": "Не верю цифрам"}
FIELDS = {"wrong": WRONG, "found": WHY}
KINDS = ("wrong", "service", "add", "found", "passport")
MAX_DETAILS = 3_000
MAX_CONTACT = 200
MAX_PAGE = 512
HONEYPOT = "hp_topic"


@dataclass
class Feedback:
    kind: str
    platform: str | None = None
    username_lower: str | None = None
    page: str | None = None
    fields: list[str] = field(default_factory=list)
    vote: bool | None = None
    details: str = ""
    contact: str | None = None
    own: bool = False

    @property
    def empty(self) -> bool:
        """Писать нечего: кнопку нажали в пустой форме."""
        if self.kind in ("found", "passport"):
            return self.vote is None
        return not (self.details or self.fields or self.own)


def _line(raw, limit: int) -> str:
    return "".join(ch if ch.isprintable() else " " for ch in str(raw or "")).strip()[:limit]


def parse(form, kind: str) -> Feedback:
    platform, username = channel_params(form.get("platform"), _line(form.get("channel"), 100), PLATFORMS)
    allowed = FIELDS.get(kind, {})
    asked = form.getlist("field") if hasattr(form, "getlist") else []
    details = "".join(ch for ch in str(form.get("details") or "") if ch.isprintable() or ch in "\n\t")
    vote = {"yes": True, "no": False}.get(form.get("vote"))
    if kind == "found" and vote is not False:
        asked = []          # причины отказа отметили, а потом передумали и нажали «Да»
    return Feedback(
        kind=kind, platform=platform, username_lower=username,
        page=safe_back(_line(form.get("page"), MAX_PAGE)),
        fields=[k for k in allowed if k in asked],
        vote=vote,
        details=details.strip()[:MAX_DETAILS], contact=_line(form.get("contact"), MAX_CONTACT) or None,
        own=form.get("own") == "1")
