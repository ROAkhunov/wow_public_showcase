"""/llms.txt: что это за сайт и куда вести человека — для ChatGPT, Perplexity и других.

Формат llmstxt.org: заголовок, цитата с сутью, разделы со списками ссылок.
Подборки берутся из карты разделов, поэтому мёртвых ссылок здесь не бывает.
"""
from __future__ import annotations

from app.format import date_ru, num, plural
from app.settings import PLATFORM_NAMES

TOP = 15


def llms_text(origin: str, entries: list[dict], build, front_open: bool) -> str:
    def link(name: str, path: str, note: str = "") -> str:
        return f"- [{name}]({origin}{path})" + (f": {note}" if note else "")

    def top(kind: str) -> list[str]:
        # Число каналов считает сборщик; самые крупные подборки сверху.
        found = sorted((e for e in entries if e["kind"] == kind), key=lambda e: (-e["channels"], e["url"]))
        return [link(e["name"], e["url"], f"каналов: {num(e['channels'])}") for e in found[:TOP]]

    platforms = [link(PLATFORM_NAMES[e["platform"]], e["url"], f"каналов: {num(e['channels'])}")
                 for e in entries if e["kind"] == "platform"]
    more = [link("Рейтинги каналов", "/rankings", "кто растёт, кого читают, у кого покупают рекламу"),
            link("Рекламодатели", "/advertisers", "какие компании размещают рекламу и в каких каналах"),
            link("Откуда цифры", "/about", "как считаются показатели")] if front_open else []
    parts = [
        "# Fomobase", "",
        "> Каталог и аналитика каналов Telegram, ВКонтакте, YouTube и MAX для подбора и анализа рекламы: "
        "аудитория, охваты, рекламные посты и рекламодатели. Бесплатно и без регистрации.", "",
        f"В базе {num(build.channels_total)} {plural(build.channels_total, 'канал', 'канала', 'каналов')}, данные обновлены {date_ru(build.built_at)}. Источники открытые. "
        "Охват поста это медиана просмотров обычных постов за 30 дней. Реклама найдена по маркировке за полгода, "
        "размещений могло быть больше. Цен на сайте нет, заказ оформляется на WOWBLOGGER.", "",
        "## Главные разделы", "", link("Подбор каналов", "/", "все каналы с условиями"), *platforms,
        link("Все подборки", "/podborki", "площадки, темы и города"), *more, "",
        "## Крупные темы", "", *top("category"), "",
        "## Крупные города", "", *(top("city") or top("city_pair")), "",
        "## Как устроены адреса", "",
        f"- `{origin}/tg/<slug>`, `/vk/<slug>`, `/yt/<slug>`, `/max/<slug>`: страница канала. `<slug>` это адрес канала "
        "на площадке строчными буквами без @",
        f"- `{origin}/category/<slug>`: каналы темы, `/category/<slug>/tg` только в Telegram (так же vk, yt, max)",
        f"- `{origin}/city/<slug>`: каналы города, `/city/<slug>/tg` только в Telegram (так же vk, max)",
        "- `?page=2`: следующая страница списка", "",
        "## Карта сайта", "", link("sitemap.xml", "/sitemap.xml", "все страницы, открытые для поиска"), ""]
    return "\n".join(parts)
