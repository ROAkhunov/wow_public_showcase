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
| Кэш | `/var/cache/nginx/fomobase`, до 10 ГБ, страница живёт 26 часов, сбрасывает и прогревает `wow-showcase-cache.timer` (T-147) |
| Сертификат | `/etc/letsencrypt/live/fomobase.ru`, `fomobase.ru` и `www`, продлевает `certbot.timer` |
| Файлы подтверждения прав | `/var/www/fomobase/` — `yandex_*.html`, `google*.html` |
| Аватарки | отдаются из `/opt/datacollector/data/avatars` как есть, ACL `u:www-data:--x` на `/opt/datacollector` |

## Раскатка новой версии

**Пока идёт прогрев кэша, не выкатывать.** Прогрев длится 8–10 минут, запускается сам после новой сборки
дампа и руками через `wow-showcase-cache-force`. Перезапуск роняет сайт на несколько секунд, прогрев
получает тысячи 502 и шлёт алерт (24.12, 3079 адресов из 18653). Проверка до `git pull`:

```bash
ssh wow-prod "pgrep -af '[c]ache_warmup.py'"
```

Есть вывод: прогрев идёт или ждёт очереди, не делать ни `git pull`, ни перезапуск. Пусто: можно
выкатывать, перезапуск сразу после `git pull`. Несколько правок подряд: сначала все перезапуски, потом
один `wow-showcase-cache-force`. Откат сломанного сайта прогрева не ждёт.

```bash
ssh wow-prod
cd /opt/wow_public_showcase && git pull --ff-only
venv/bin/pip install -q -r requirements.txt   # до рестарта: без зависимости сайт не поднимется
systemctl restart wow-showcase && systemctl is-active wow-showcase
curl -s -o /dev/null -w '%{http_code}\n' https://fomobase.ru/
```

Кэш nginx после выкатки держит старые страницы до 26 часов. Правка вёрстки или смена `.env` —
сбросить и прогреть руками, без сверки схемы:

```bash
systemctl start wow-showcase-cache-force && journalctl -u wow-showcase-cache-force -n 5
```

Команда ждёт конца прогрева (~17 тыс. адресов). Идёт плановый прогрев — сначала дождётся его.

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

Карточки откроются со следующей сборки дампа (09:30), плюс до 5 минут до сброса кэша nginx (T-147).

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
26 часов отдаётся из кэша nginx, сбросить сразу — `systemctl start wow-showcase-cache-force`.
Переотправлять адреса со сменой ключа не нужно; если нужно, `DELETE FROM public.indexnow_state`, и
следующий запуск пошлёт весь состав как первый.

## Кэш до следующей сборки и прогрев (T-147)

Страница со статусом 200 живёт в кэше 26 часов (`proxy_cache_valid 200 26h`, `inactive=26h`,
`max_size=10g`): сутки до следующей сборки плюс запас. Кэшируются все нефильтрованные страницы, и
открытые для индекса, и закрытые `noindex`. Фильтры и `back=` кэш обходят, как раньше.

Сбрасывает кэш не срок, а `deploy/cache_warmup.py`. Таймер раз в 5 минут сверяет живую схему
`public.build_meta` с файлом `/var/lib/wow-showcase/cache_schema`. Схема та же — ничего. Новая или
файла нет — удаляет файлы в `/var/cache/nginx/fomobase` (каталоги уровней, владелец `www-data` и
права 700 остаются, T-157), пишет схему в файл и обходит все адреса из вложенных карт `sitemap.xml`:
nginx на `127.0.0.1:443`, `Host: fomobase.ru`, User-Agent `FomobaseWarmup/1.0`, два потока. Без
`reload nginx`: на удалённый файл nginx отвечает MISS (проверено на nginx 1.24). Итог одной строкой в
журнале: адресов, не-200, минут.

Ключи удалённых файлов остаются в памяти зоны до `inactive`. Через 26 часов после сброса менеджер
кэша убирает те, что никто не запросил заново, и на каждый пишет в `/var/log/nginx/error.log`
строку `[crit] unlink() ... failed (2: No such file or directory)`. Это ожидаемо и безвредно.

Живой схемы нет или база недоступна — `warning`, кэш не трогается, в том числе с `--force`.
Алерт в `/opt/scripts/notify.sh --tag showcase` и `warning`: не удался сброс (схема не записана,
через 5 минут повтор), не прочиталась карта сайта или не-200 больше 1 % адресов (схема уже
записана, повторного сброса не будет).

Плановый (`wow-showcase-cache`) и ручной (`wow-showcase-cache-force`, `--force`) запуск берут один
замок `/var/lib/wow-showcase/cache.lock`, два прогрева разом не идут.

Установка, после правки nginx (`nginx -t`, `systemctl reload nginx`):

```bash
cp deploy/wow-showcase-cache.service deploy/wow-showcase-cache.timer \
   deploy/wow-showcase-cache-force.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now wow-showcase-cache.timer
journalctl -u wow-showcase-cache -n 20
```

На проде в `/etc/nginx/sites-available/fomobase.ru` и `/etc/nginx/conf.d/fomobase-cache.conf` стоит
T-42 (классы клиентов, лимиты `fb_*`, свой лог), которого здесь нет. Файлы отсюда на прод не
копируются, правятся строки `proxy_cache_path ... max_size= inactive=` и `proxy_cache_valid 200`.

## Файл подтверждения прав против catch-all

В приложении есть маршрут `/{platform}`, который отвечает на любой односегментный адрес. Файл
`/yandex_*.html` он перехватил бы страницей 404, поэтому в nginx стоит regexp-локация до `location /`
— она выигрывает у префиксной по правилам nginx. Проверено 13.08: файл на диске отдаётся, чужое имя
того же вида даёт 404 от приложения.

## Пул соединений с базой (17.12.2026)

Соединений на процесс uvicorn — `SHOWCASE_POOL_MAX` (по умолчанию 8), сколько секунд запрос ждёт
свободное — `SHOWCASE_POOL_WAIT` (10). Не дождался — 503 с `Retry-After: 30`, nginx отдаёт копию
из кэша. Всего соединений = процессы × `SHOWCASE_POOL_MAX`, держать с запасом до `max_connections`
PostgreSQL (100). В журнале `перегрузка на …` — повод поднять пул или число процессов.

## Поиск (24.12.2026)

Поиск читает файл `/var/lib/wow-showcase/search.sqlite` (около 80 МБ), а не Postgres. Собирает его
`wow-showcase-search.timer` раз в 5 минут, но только если боевая схема дампа сменилась. Место файла
меняется в `.env` ключом `SHOWCASE_SEARCH_INDEX`.

Первая установка юнитов:

```bash
cp deploy/wow-showcase-search.{service,timer} /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now wow-showcase-search.timer
```

```bash
systemctl start wow-showcase-search                    # сверить схему и собрать, если нужно
venv/bin/python3 deploy/search_index.py --force       # пересобрать после правки app/search.py
journalctl -u wow-showcase-search -n 5
```

- Поменялось устройство файла или нормализация текста — поднять `FORMAT` в `app/search.py`: старый файл
  станет негодным, таймер соберёт новый. До этого `/search` отвечает 503, остальной сайт работает.
- Собралось меньше 90 % каналов — остаётся прежний файл, в notify.sh уходит алерт.
- В nginx у поиска своя зона кэша `/var/cache/nginx/fomobase-search` (100 МБ, 10 минут) и свои лимиты:
  выдача 30 в минуту с адреса, подсказки 120.

## Паспорта каналов (24.12.2026)

Блок «О канале» на карточке — короткое описание от нейросети: о чём канал, кто читает, география.
Нет строки в `public.channel_passport` — нет и блока. Сайт таблицу только читает и ни к какому
другому серверу за паспортом не ходит.

Источник раз в сутки, до утренней смены дампа, присылает полный снимок по ssh; принимает
`deploy/passport_load.py` (формат — в его описании). Всё или ничего: снимок оборван, строка
негодная или паспортов меньше 90 % нынешних — остаётся прежняя таблица, об ошибке сообщает
источник. На карточках новое появляется после смены дампа, вместе со сбросом кэша.

Вход — отдельный системный пользователь и одноимённая роль базы с правами на одну таблицу; ключ
источника умеет только запустить приём:

```bash
psql "$SHOWCASE_DSN" -f deploy/migrations/2026-12-24_channel_passport.sql
psql "$SHOWCASE_DSN" -f deploy/migrations/2026-12-25_channel_near.sql      # связи каналов и похожие
psql "$SHOWCASE_DSN" -f deploy/migrations/2026-12-25_channel_topic.sql     # темы каналов, их читает сборщик дампа
psql "$SHOWCASE_DSN" -f deploy/migrations/2026-12-26_channel_removed.sql   # каналы, которых на сайте быть не должно; ролью сайта
useradd --system --create-home --shell /bin/sh fomobase_passport
sudo -u postgres psql -d showcase -c 'CREATE ROLE fomobase_passport LOGIN' \
  -c 'GRANT SELECT, INSERT, UPDATE, DELETE ON public.channel_passport TO fomobase_passport'
# Домашняя папка, .ssh (755) и authorized_keys (644) — владелец root:root: sshd читает файл от имени
# пользователя, а менять его тот не должен. В authorized_keys одна строка:
# restrict,command="timeout 900 nice -n 15 /opt/wow_public_showcase/venv/bin/python3 /opt/wow_public_showcase/deploy/passport_load.py" ssh-ed25519 …
```

Убрать блок у одного канала — на стороне источника, списком скрытых id: строку, удалённую только здесь,
вернёт следующий снимок. Источник законно прислал меньше 90 % (ужесточили отбор) — удалить лишнее
руками (`DELETE FROM public.channel_passport`) и повторить отправку, иначе старые тексты останутся.

Убрать блок со всех карточек: остановить отправку у источника, `DELETE FROM public.channel_passport` и сброс кэша
(`wow-showcase-cache-force`). В бэкап `public` данные этой таблицы не идут: источник пришлёт их заново.

## Проверка вида (26.12.2026)

Перед каждой выкладкой, где тронуты `app/templates/v2`, `design-system/v2`, шрифты или `app/v2/view.py`. Без неё `.githooks/pre-push` не отправит правку.

```bash
python3 deploy/look.py http://127.0.0.1:8611      # около минуты; нужен playwright с chromium
```

Открывает 47 страниц (по 3 карточки каналов из каждого списка, больше: `--cards 12`) на 34 ширинах и нажимает все переключатели. Правила перечислены в `RULES`, действия в `act`; их
проверяли порчей: 95 поломок вида и действий, все ловятся. Новая граница `@media` добавляется в `DESK` или `PHONE`. Новый вид
страницы или новый переключатель: сразу добавить адрес в `PAGES` или шаг в `act`. Строке, которая не должна
ломаться, в шаблоне ставится `data-oneline`. Замечание исправляют или, если правило ошиблось, уточняют правило; пропускать нельзя.

Данные нужны живые, на выдуманных всё короче. Сайт у себя: туннель `ssh -f -N -L 15433:localhost:5432 <прод>`, копии
`/var/lib/wow-showcase/front.sqlite` и `search.sqlite`, в окружении `SHOWCASE_DSN` на порт 15433, `SHOWCASE_FRONT_FILE`,
`SHOWCASE_SEARCH_INDEX` и `SHOWCASE_FRONT_OPEN=1`. База боевая: только смотреть, **формы не отправлять**.

После выкладки то же по живому сайту: `python3 deploy/look.py https://fomobase.ru`.

## Новый фронт (25.12.2026)

Включить себе: `https://fomobase.ru/?ui=new`, вернуть прежний: `https://fomobase.ru/?ui=old`.
**Выключить у всех сразу:** в `/etc/nginx/conf.d/fomobase-v2.conf` закомментировать `"2" "2";`, `nginx -t`, `systemctl reload nginx`.

Первая установка, по порядку:

```bash
psql "$SHOWCASE_DSN" -f deploy/migrations/2026-12-25_front_v2.sql   # той же ролью, что у сайта: иначе он не увидит company_kind
# роль, которой сборщик файла читает базу коллектора: три таблицы, только чтение
sudo -u postgres psql -d datacollector -c "CREATE ROLE fomobase_front LOGIN" -c "\\password fomobase_front" \
  -c "ALTER ROLE fomobase_front SET default_transaction_read_only = on" \
  -c "GRANT SELECT ON posts, post_advertisers, advertisers TO fomobase_front"
# в .env сайта: FRONT_COLLECTOR_DSN — как SHOWCASE_DSN, но роль fomobase_front и база datacollector
cp deploy/wow-showcase-front.{service,timer} /etc/systemd/system/ && systemctl daemon-reload
systemctl start wow-showcase-front.service && systemctl enable --now wow-showcase-front.timer
cp deploy/nginx-fomobase-v2.conf /etc/nginx/conf.d/fomobase-v2.conf              # и правки ниже
```

Боевые файлы nginx новее репозитория: правятся на месте, с копией. Нужно:

- `fomobase-cache.conf`: `map $fomobase_filtered $fomobase_limit_key` → `map "$fb_ui$fomobase_filtered" $fomobase_limit_key`;
  в `$fomobase_cache_control` строка `"~^200:/assets/v2/v2\.(css|js)$" "";` и такая же для `analytics.js` (срок ставит приложение);
- сайт, `location /feedback` из `nginx-fomobase.ru.conf` (таблица отзывов: миграция `2026-12-26_feedback.sql`, применить до кода);
- сайт, все пять `location` с `proxy_pass`: `proxy_set_header X-Fomobase-UI $fb_ui;`
- `/search`, `/search/suggest`, `/`: `proxy_cache_key "$fb_key$host$request_uri";`
- `/`: `proxy_cache $fb_zone;`, `proxy_no_cache $fb_skip;`, `proxy_cache_bypass $fb_skip;`, `limit_req zone=fomobase_v2_filters burst=30 nodelay;`

`/var/lib/wow-showcase/front.sqlite` пересобирает таймер `wow-showcase-front.timer` после смены схемы дампа, меньше 90%
каналов — остаётся прежний файл и уходит алерт. Лог — `journalctl -u wow-showcase-front`, руками —
`deploy/front_build.py --force`. Когда новый вид основной,
страницы живут до следующей сборки и греются вместе с картой сайта (первые 40 000 адресов); сброс ждёт, пока `front.sqlite`
пересоберётся под новую схему. С условиями — 10 минут. Прежний вид по `?ui=old` не греется.

Поменялся `FORMAT` в `app/v2/store.py` — после выкладки сразу `systemctl start wow-showcase-front.service`: до пересборки новый
вид отвечает 503. Отзывы (`public.feedback`, миграция `2026-12-26_feedback.sql`) шлёт в чат тот же `report_sender.py`.

Включить новый вид для всех: в `.env` `SHOWCASE_FRONT_OPEN=1`, в `fomobase-v2.conf` в map `$fb_ui` строки `default "2";` и
`"1" "";`, `nginx -t`, перезапуск сервиса, reload nginx и сразу очистить
кэш: зону `fomobase-v2` целиком (в ней ответы с `noindex`) и `/robots.txt`, `/sitemap*.xml`, `/llms.txt` в основной. Откат — те же две правки обратно.

Цели Метрики создаёт `deploy/metrika_goals.py` по временному токену с правами `metrika:read` и `metrika:write` (спрашивает при запуске, на диск не класть); повторный запуск дублей не делает. Созданы 25 и 26.12.2026: 22 события и составная, автоцели Метрики удалены. В Google Analytics уходит одно событие `order_click`, оно ключевое; из автоматических сборов оставлены просмотры, прокрутка и внешние ссылки.
Паспорта приходят в формате 2: ещё `advertised`, `avoid` и `public.company_kind`; формат 1 тоже принимается.
