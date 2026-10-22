# Как витрина стоит на проде

Раскатано 13.08 на `wow-dc-prod` (45.91.168.74), домен `fomobase.ru`. Файлы рядом — копии того, что
реально лежит на сервере; правится сначала здесь, потом на сервере, а не наоборот.

## Что где

| Что | Где на сервере |
|---|---|
| Код | `/opt/wow_public_showcase`, ветка `main`, тянется из GitHub |
| Настройки | `/opt/wow_public_showcase/.env`, права `600`, в git не едет |
| Сервис | `wow-showcase.service`, uvicorn на `127.0.0.1:8502`, 2 воркера, `Restart=always` |
| nginx | `/etc/nginx/sites-available/fomobase.ru`, зона кэша в `/etc/nginx/conf.d/fomobase-cache.conf` |
| Кэш | `/var/cache/nginx/fomobase`, до 2 ГБ, страница живёт час |
| Сертификат | `/etc/letsencrypt/live/fomobase.ru`, `fomobase.ru` и `www`, продлевает `certbot.timer` |
| Файлы подтверждения прав | `/var/www/fomobase/` — `yandex_*.html`, `google*.html` |
| Аватарки | отдаются из `/opt/datacollector/data/avatars` как есть, ACL `u:www-data:--x` на `/opt/datacollector` |

## Раскатка новой версии

```bash
ssh wow-prod
cd /opt/wow_public_showcase && git pull --ff-only
systemctl restart wow-showcase && systemctl is-active wow-showcase
curl -s -o /dev/null -w '%{http_code}\n' https://fomobase.ru/
```

Кэш nginx после выкатки держит старые страницы до часа. Сбросить, если правка касается вёрстки:

```bash
rm -rf /var/cache/nginx/fomobase/* && systemctl reload nginx
```

## Две вещи, которые легко сломать

**Индексация закрыта гейтом.** `SHOWCASE_NOINDEX=1` в `.env` — единственный переключатель, снятие
только после встречи с Максимом и его подтверждения. В конфиге nginx его нет и быть не должно.
Гейт по-прежнему один и у PO. Поштучно карточки закрываются признаком из дампа (T-160, ниже), волны
открывает агент по команде PO.

**Витрина стоит первой по алфавиту в `sites-enabled`,** то есть без явного `default_server` она
собрала бы на себя весь трафик с чужим или пустым `Host`. Поэтому в конфиге живёт отдельный блок
`listen 80 default_server` с `return 444`. Внутренняя витрина на 8501 (`list.wowblogger.com`) при
этом не затронута: у неё свой блок по имени.

## Состав индекса и файлы карты карточек (T-160)

Под открытым гейтом в индекс идут подборки и открытые карточки. Открыта карточка, у которой в дампе
есть группа `channel.index_grp`; без группы она отвечает 200 с `X-Robots-Tag: noindex, follow` и в
карту не входит. Группу ставит сборщик по таблице `public.channel_index` базы витрины: `indexed`
(уже в индексе), `first` (первые страницы подборок), `wave-<N>` (волна). Список «уже в индексе» и
волны вносит агент по команде PO инструментом сборщика, на сервере из `/opt/datacollector`:

```bash
venv/bin/python -m showcase.index_open seed --grp indexed --file <файл адресов вне git>
venv/bin/python -m showcase.index_open wave --grp wave-2 --wowblogger --dry-run   # без --dry-run открывает
venv/bin/python -m showcase.index_open stats
```

Карточки откроются со следующей сборки дампа (09:30), плюс до часа кэша nginx.

Файл карты на группу, номер закреплён за группой и не меняется от волны к волне:

| Файл | Группа |
|---|---|
| `sitemap-channels-1.xml` | `first`, Telegram |
| `sitemap-channels-2.xml` | `first`, ВКонтакте |
| `sitemap-channels-3.xml` | `first`, MAX |
| `sitemap-channels-4.xml` | `first`, YouTube |
| `sitemap-channels-5.xml` | `indexed`, все площадки |
| `sitemap-channels-<N+4>.xml` | волна `wave-<N>`: `wave-2` — 6, `wave-3` — 7 |

Пустая группа в `/sitemap.xml` не перечисляется, её номер отвечает 404. Карточки в файле по id,
больше `sitemap_chunk` (45 000) файл не берёт: остаток обрезается с warning в журнале. Старые
`sitemap-{n}.xml` отдают то же, что `sitemap-channels-{n}.xml`. У `sitemap-sections.xml` нет
`lastmod`, подборок 18+ в нём нет.

Дамп без колонки `index_grp` или без единой открытой карточки витрина отдаёт как до T-160: карточки
без запрета, карта карточек кусками по 45 000 по id, и один warning в журнал на схему.

## Обращения «Сообщить о неточности» (T-67)

Единственная запись сервиса витрины в базу — таблица `public.data_report`, живёт рядом с
`public.build_meta`, ротацию схемы `dump_*` переживает. Миграция —
`deploy/migrations/2026-08-24_t67_data_report.sql`, применяется вручную:

```bash
psql "$SHOWCASE_DSN" -f deploy/migrations/2026-08-24_t67_data_report.sql
```

**Отправка в Телеграм — не веб-процессом.** Отдельный systemd-таймер разбирает необработанные
обращения раз в 5 минут и шлёт через `/opt/scripts/notify.sh --tag showcase`:

```bash
cp deploy/wow-showcase-report-sender.service deploy/wow-showcase-report-sender.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now wow-showcase-report-sender.timer
```

**Бэкап `public` базы showcase** — отдельно от `/opt/scripts/pg_backup.sh` (тот скрипт из
репозитория датаколлектора, его ротация и disk-floor посчитаны под объёмы `datacollector`, а тут
единицы мегабайт). Строка в cron:

```cron
10 8 * * * /opt/wow_public_showcase/deploy/backup-public-schema.sh >> /var/log/showcase_backup.log 2>&1
```

## IndexNow для Яндекса (T-163)

Раз в час `deploy/indexnow_sender.py` сверяет живую схему дампа с прошлой удачной отправкой. Схема
та же — ничего не шлёт. Новая — шлёт на `https://yandex.com/indexnow` адреса, которые появились в
карте сайта, и те, что из неё ушли. Первый запуск шлёт весь открытый состав. Отказ (403, 422, 429,
сеть) — `warning` с кодом и телом, состояние не сохраняется, следующий час повторит всё. Дамп без
отметки открытых карточек (`index_grp`) — ничего не шлёт, `warning`.

1. Таблица состояния, до кода:

   ```bash
   psql "$SHOWCASE_DSN" -f deploy/migrations/2026-10-22_t163_indexnow_state.sql
   ```

2. Ключ: 8–128 знаков `[a-zA-Z0-9-]`, в git его нет. Сгенерировать и дописать в `.env`:

   ```bash
   echo "SHOWCASE_INDEXNOW_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(16))')" >> /opt/wow_public_showcase/.env
   systemctl restart wow-showcase
   curl -s https://fomobase.ru/$(grep -oP '^SHOWCASE_INDEXNOW_KEY=\K.*' /opt/wow_public_showcase/.env).txt
   ```

   Витрина отдаёт ключ по `/<ключ>.txt` (`text/plain`, тело равно ключу). Переменной нет или она не
   по формату — маршрута нет, `/<ключ>.txt` отвечает 404, отправитель молчит с `warning`.

3. Таймер:

   ```bash
   cp deploy/wow-showcase-indexnow.service deploy/wow-showcase-indexnow.timer /etc/systemd/system/
   systemctl daemon-reload
   systemctl enable --now wow-showcase-indexnow.timer
   journalctl -u wow-showcase-indexnow -n 20
   ```

   Итог каждого запуска одной строкой `info`: схема, новых, убранных, партий, коды ответов.

**Смена ключа.** Новый ключ в `.env`, `systemctl restart wow-showcase`. Старый `/<ключ>.txt` ещё до
часа отдаётся из кэша nginx (200 кэшируется на час), сбросить сразу — `rm -rf
/var/cache/nginx/fomobase/*`. Переотправлять адреса со сменой ключа не нужно; если нужно, `DELETE
FROM public.indexnow_state`, и следующий запуск пошлёт весь состав как первый.

## Файл подтверждения прав против catch-all

В приложении есть маршрут `/{platform}`, который отвечает на любой односегментный адрес. Файл
`/yandex_*.html` он перехватил бы страницей 404, поэтому в nginx стоит regexp-локация до `location /`
— она выигрывает у префиксной по правилам nginx. Проверено 13.08: файл на диске отдаётся, чужое имя
того же вида даёт 404 от приложения.
