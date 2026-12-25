"""Условия подбора нового фронта: разбор адреса и сборка обратно.

Правило то же, что у старого каталога: у списка один адрес, лишнее и мусор
отбрасываются, порядок ключей постоянный. Но переезд на канонический адрес тут
302, а не 301: постоянный редирект браузер запомнил бы и для прежнего вида, где
этот же адрес значит другое.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from urllib.parse import urlencode

from app.search import stem, words
from app.settings import PLATFORMS

#: сортировка в адресе → колонка файла.
SORT_COLUMNS = {"views": "views", "rate": "rate", "subs": "subs", "grow": "g90", "adv": "adv"}

#: диапазоны: имя в адресе → (колонка, может ли быть отрицательным, подпись).
RANGES = {
    "subs": ("subs", False, "Подписчики"),
    "views": ("views", False, "Просмотров у поста"),
    "rate": ("rate", False, "Видят пост, % подписчиков"),
    "grow": ("g90", True, "Прирост за 90 дней, %"),
    "adv": ("adv", False, "Рекламодателей за полгода"),
}
#: у этих цифры на экране с десятыми, поэтому и граница может быть «7,5».
TENTHS = {"rate", "grow"}
FLAGS = ("order", "ret", "adviews")
MAX_VALUE = 10**12
MAX_PRODUCT = 60


@dataclass(frozen=True)
class Query:
    platform: str | None = None
    city: str | None = None
    topic: str | None = None
    ranges: dict[str, float] = field(default_factory=dict)   # subs_min, grow_max…
    order: bool = False
    returned: bool = False
    ad_views: bool = False
    product: str = ""
    sort: str | None = None
    ascending: bool = False
    page: int = 1

    def bounds(self):
        for key, (column, _, _) in RANGES.items():
            low, high = self.ranges.get(f"{key}_min"), self.ranges.get(f"{key}_max")
            if low is not None or high is not None:
                yield column, low, high

    def products(self) -> list[list[str]]:
        """«Корма, банки» — подойдёт любой товар из списка, слова внутри товара нужны все.

        Берутся основы слов: по «корма» находится и «корм для собак»."""
        found = [[stem(w) for w in words(part)][:4] for part in re.split(r"[,;]", self.product)]
        return [f for f in found if f][:5]

    # ── адрес ────────────────────────────────────────────────────────────
    def pairs(self, *, fixed: frozenset = frozenset()) -> list[tuple[str, str]]:
        """Параметры в постоянном порядке. `fixed` — что уже задано путём."""
        out = []
        if self.city and "city" not in fixed:
            out.append(("city", self.city))
        if self.topic and "cat" not in fixed:
            out.append(("cat", self.topic))
        for key in RANGES:
            for edge in ("min", "max"):
                value = self.ranges.get(f"{key}_{edge}")
                if value is not None:
                    out.append((f"{key}_{edge}", str(value)))
        for key, on in zip(FLAGS, (self.order, self.returned, self.ad_views)):
            if on:
                out.append((key, "1"))
        if self.product:
            out.append(("product", self.product))
        if self.sort:
            out.append(("sort", self.sort))
            if self.ascending:
                out.append(("dir", "asc"))
        if self.page > 1:
            out.append(("page", str(self.page)))
        return out

    @property
    def more(self) -> int:
        """Сколько условий задано в панели «Ещё условия»."""
        groups = {k.rsplit("_", 1)[0] for k in self.ranges} - {"subs"}
        return len(groups) + sum((self.returned, self.ad_views, bool(self.product)))

    @property
    def conditions(self) -> int:
        subs = any(k.startswith("subs_") for k in self.ranges)
        return self.more + sum((bool(self.city), bool(self.topic), subs, self.order))

    def but(self, **changes) -> "Query":
        changes.setdefault("page", 1)
        return replace(self, **changes)

    def without_range(self, key: str) -> "Query":
        rest = {k: v for k, v in self.ranges.items() if k.rsplit("_", 1)[0] != key}
        return self.but(ranges=rest)

    def sorted_by(self, key: str) -> "Query":
        """Клик по заголовку: сначала по убыванию, второй раз по возрастанию."""
        return self.but(sort=key, ascending=self.sort == key and not self.ascending)


def query_string(pairs) -> str:
    return urlencode(pairs)


def _number(raw: str | None, negative: bool, tenths: bool = False) -> int | float | None:
    raw = (raw or "").replace(" ", "").replace("\u00a0", "").replace("−", "-")
    sign, digits = (-1, raw[1:]) if raw.startswith("-") else (1, raw)
    if tenths and (m := re.fullmatch(r"([0-9]{1,6})[.,]([0-9])[0-9]{0,6}", digits)):
        value = sign * float(f"{m[1]}.{m[2]}")
        value = int(value) if value == int(value) else value
        return value if negative or value >= 0 else None
    if not (digits.isascii() and digits.isdigit()) or len(digits) > 12:
        return None
    value = sign * int(digits)
    return value if negative or value >= 0 else None


def parse(params, *, platform: str | None = None, city: str | None = None,
          topic: str | None = None) -> Query | None:
    """Условия из адреса. None — номер страницы негодный, такой страницы нет."""
    page = params.get("page", "1")
    if not (page.isascii() and page.isdigit()) or not 1 <= int(page) <= 100_000:
        return None
    ranges = {}
    for key, (_, negative, _) in RANGES.items():
        for edge in ("min", "max"):
            value = _number(params.get(f"{key}_{edge}"), negative, key in TENTHS)
            # «От нуля» ничего не сужает, если меньше нуля не бывает.
            if value is None or (edge == "min" and value == 0 and not negative):
                continue
            ranges[f"{key}_{edge}"] = min(value, MAX_VALUE)
    for key in RANGES:                      # «от 5 000 до 1 000»: границы перепутаны местами
        low, high = ranges.get(f"{key}_min"), ranges.get(f"{key}_max")
        if low is not None and high is not None and low > high:
            ranges[f"{key}_min"], ranges[f"{key}_max"] = high, low
    sort = params.get("sort")
    sort = sort if sort in SORT_COLUMNS else None
    asked = params.get("platform")
    return Query(
        platform=platform or (asked if asked in PLATFORMS else None),
        city=city or (params.get("city") or "").strip()[:80] or None,
        topic=topic or (params.get("cat") or "").strip()[:200] or None,
        ranges=ranges,
        order=params.get("order") == "1", returned=params.get("ret") == "1",
        ad_views=params.get("adviews") == "1",
        product=" ".join((params.get("product") or "").split())[:MAX_PRODUCT],
        sort=sort, ascending=bool(sort) and params.get("dir") == "asc", page=int(page))


def parse_ids(raw: str | None, limit: int) -> list[int]:
    """Номера каналов из `ids=1,2,3`: без повторов, без мусора, не больше `limit`."""
    out: list[int] = []
    for part in (raw or "")[:limit * 21].split(","):
        if part.isascii() and part.isdigit() and len(part) <= 18 and int(part) not in out:
            out.append(int(part))
        if len(out) == limit:
            break
    return out
