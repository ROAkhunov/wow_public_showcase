#!/usr/bin/env python3
"""Цели счётчика Яндекс Метрики для нового фронта.

    python3 deploy/metrika_goals.py          # показать разницу
    python3 deploy/metrika_goals.py --apply  # создать недостающие

Токен с правами `metrika:read` и `metrika:write` (без первого Метрика отвечает 403) скрипт спрашивает при запуске (или читает из stdin).
На диск его не класть: к серверу есть доступ у других людей. После создания целей
токен отзывают. Существующие цели скрипт не меняет и не удаляет.
События отправляет design-system/v2/analytics.js и v2.js, имена сверяет тест.
"""
import getpass
import json
import sys
import urllib.error
import urllib.request

COUNTER = 112192205
API = f"https://api-metrika.yandex.net/management/v1/counter/{COUNTER}/goals"
#: событие → (название в Метрике, ключевая ли).
GOALS = {
    "order_click": ("Заказать", True),
    "channel_open_source": ("Переход в канал", True),
    "list_add": ("Добавили в «Мой список»", True),
    "compare_open": ("Открыли сравнение", True),
    "csv_download": ("Скачали CSV", True),
    "list_share": ("Скопировали ссылку на список", False),
    "list_open_shared": ("Открыли чужой список", False),
    "filter_apply": ("Применили условия", False),
    "sort_change": ("Сменили сортировку", False),
    "search_submit": ("Поиск", False),
    "suggest_click": ("Выбрали подсказку поиска", False),
    "results_empty": ("Ничего не нашлось", False),
    "channel_select": ("Отметили канал", False),
    "ad_post_open": ("Открыли рекламный пост", False),
    "advertiser_open": ("Открыли рекламодателя", False),
    "similar_click": ("Похожий канал", False),
    "report_sent": ("Сообщили о неточности", False),
    "feedback_open": ("Открыли форму отзыва", False),
    "feedback_sent": ("Отправили отзыв", False),
    "peek_open": ("Карточка канала при наведении", False),
    "passport_vote": ("Оценили описание канала", False),
    "ui_old": ("Вернули прежний вид", False),
}
FUNNEL = "Новый вид: условия, карточка, заказ"


def _event(name: str) -> dict:
    return {"type": "exact", "url": name}


def wanted() -> list[dict]:
    goals = [{"name": f"Новый вид: {title}", "type": "action", "is_favorite": int(key), "conditions": [_event(event)]}
             for event, (title, key) in GOALS.items()]
    steps = [("Условия", "action", [_event("filter_apply")]),
             ("Карточка канала", "url", [{"type": "regexp", "url": r"fomobase\.ru/(tg|vk|max|yt)/[^/?]+"}]),
             ("Заказать", "action", [_event("order_click")])]
    goals.append({"name": FUNNEL, "type": "step", "is_favorite": 1,
                  "steps": [{"name": n, "type": t, "conditions": c} for n, t, c in steps]})
    return goals


def missing(have: list[dict]) -> list[dict]:
    """Чего нет. Цель-событие узнаётся по идентификатору, составная — по названию."""
    events = {c.get("url") for g in have if g.get("type") == "action" for c in g.get("conditions") or []}
    names = {g.get("name") for g in have}
    return [g for g in wanted()
            if (g["name"] not in names if g["type"] == "step" else g["conditions"][0]["url"] not in events)]


def call(token: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(API, data=json.dumps(body).encode() if body else None, headers={
        "Authorization": f"OAuth {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        sys.exit(f"Метрика ответила {exc.code}: {exc.read().decode(errors='replace')[:400]}")


def main() -> int:
    token = (getpass.getpass("Токен: ") if sys.stdin.isatty() else sys.stdin.readline()).strip()
    if not token:
        sys.exit("нет токена")
    need = missing(call(token)["goals"])
    print(f"Не хватает целей: {len(need)}" if need else "Все цели на месте")
    for goal in need:
        if "--apply" in sys.argv:
            made = call(token, {"goal": goal})["goal"]
            print("создана", made["id"], goal["name"])
        else:
            print("  ", goal["name"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
