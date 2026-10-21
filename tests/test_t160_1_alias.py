"""T-160.1, п. 1.7: старые адреса склеенных тематик отвечают 301 на основную.

Дубль тематики после склейки в дампе не живёт: связи его каналов сборщик
пишет на основную, а пару «дубль → основная» кладёт в `category_alias`. Адреса
дубля могли запомнить робот и закладки, поэтому они переезжают, а не дают 404.
Схема без таблицы (собрана до T-160.1) работает как раньше.
"""
from urllib.parse import quote

import pytest

DUP, MAIN = "сфера-it", "сфера-ит"


def q(slug: str) -> str:
    return quote(slug, safe="")


@pytest.fixture
def merged(layer):
    """Основная «Сфера ИТ»: 12 каналов в tg, пара на пороге. Казань с парой tg."""
    layer.city("kazan", "Казань", "Казани")
    for i in range(1, 13):
        layer.channel(i, "tg", f"it_{i}", city="Казань", city_slug="kazan", is_local=True)
        layer.category(i, "Сфера ИТ", MAIN)
    layer.section("", "", channels=12)
    layer.section("tg", "", channels=12)
    layer.section("", MAIN, name="Сфера ИТ", channels=12)
    layer.section("tg", MAIN, name="Сфера ИТ", channels=12)
    layer.city_section("tg", "kazan", channels=12)
    layer.category_alias(DUP, MAIN)
    return layer


def moved(client, path):
    answer = client.get(path, follow_redirects=False)
    assert answer.status_code == 301, (path, answer.status_code)
    return answer.headers["location"]


def test_category_of_the_duplicate_moves_to_the_main(merged, client):
    merged.go_live()
    assert moved(client, f"/category/{q(DUP)}") == f"/category/{q(MAIN)}"
    assert client.get(f"/category/{q(MAIN)}").status_code == 200


def test_pair_of_the_duplicate_moves_to_the_pair_of_the_main(merged, client):
    merged.go_live()
    assert moved(client, f"/category/{q(DUP)}/tg") == f"/category/{q(MAIN)}/tg"
    assert client.get(f"/category/{q(MAIN)}/tg").status_code == 200


def test_the_rest_of_the_address_moves_along(merged, client):
    merged.go_live()
    assert moved(client, f"/category/{q(DUP)}/tg?page=2") == f"/category/{q(MAIN)}/tg?page=2"
    assert moved(client, f"/category/{q(DUP)}?platform=tg") == \
        f"/category/{q(MAIN)}?platform=tg"


@pytest.mark.parametrize("path, target", [
    (f"/?cat={q(DUP)}", f"/?cat={q(MAIN)}"),
    (f"/tg?cat={q(DUP)}", f"/tg?cat={q(MAIN)}"),
    (f"/tg?cat={q(DUP)}&sort=views", f"/tg?cat={q(MAIN)}&sort=views"),
    (f"/tg?cat={q(DUP)}&page=2", f"/tg?cat={q(MAIN)}&page=2"),
    (f"/city/kazan/tg?cat={q(DUP)}", f"/city/kazan/tg?cat={q(MAIN)}"),
    (f"/city/kazan?cat={q(DUP)}", f"/city/kazan?cat={q(MAIN)}"),
])
def test_cat_parameter_of_the_duplicate_moves_to_the_main(merged, client, path, target):
    merged.go_live()
    assert moved(client, path) == target


def test_city_search_hands_over_the_main_topic(merged, client):
    merged.go_live()
    assert moved(client, f"/city?q=Казань&platform=tg&cat={q(DUP)}") == \
        f"/city/kazan/tg?cat={q(MAIN)}"


def test_main_address_answers_as_before(merged, client):
    merged.go_live()
    assert client.get(f"/tg?cat={q(MAIN)}").status_code == 200
    # Пара ниже порога у основной как раньше: 404.
    assert client.get(f"/category/{q(MAIN)}/vk").status_code == 404


def test_without_the_alias_table_everything_is_as_before(merged, client):
    merged.drop("category_alias")
    merged.go_live()
    assert client.get(f"/category/{q(DUP)}", follow_redirects=False).status_code == 404
    assert client.get(f"/category/{q(DUP)}/tg", follow_redirects=False).status_code == 404
    answer = client.get(f"/tg?cat={q(DUP)}", follow_redirects=False)
    assert answer.status_code == 200
    assert '/tg/it_1"' not in answer.text


def test_unknown_topic_is_still_a_404(merged, client):
    merged.go_live()
    assert client.get("/category/nothing").status_code == 404
    assert client.get("/category/nothing/tg").status_code == 404
