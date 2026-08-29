# TradingStrategy

Проект содержит воспроизводимый контур Market Data, read-only event study и IS-симулятор
для закрытых `4H` свечей:

`Bybit V5 public REST → PostgreSQL → validation → breakout study → IS simulation → CSV/JSON`.

Клиент не использует API key/secret. Система не имеет торгового доступа к Bybit. Breakout
study и simulator никогда не обращаются к сети и не изменяют PostgreSQL. Simulator остаётся
исследовательской моделью независимых событий, а не разрешением на реальную торговлю.

## Требования

- Python 3.12–3.14;
- Docker Desktop или Docker Engine с Docker Compose v2.

## Установка и конфигурация

Создайте виртуальное окружение, установите проект с dev-зависимостями и подготовьте
локальный файл окружения:

```shell
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
cp .env.example .env
set -a
source .env
set +a
```

Приложение и Alembic читают `DATABASE_URL` только из окружения. Если открыть новый shell,
нужно повторить последние три команды. Значения `test/test` из примера разрешены только
для локальной разработки; их нельзя использовать во внешнем или production-окружении.

Если порт `5432` занят, измените одновременно `POSTGRES_PORT` и порт в `DATABASE_URL`
в локальном `.env`, например на `5433`:

```shell
POSTGRES_PORT=5433
DATABASE_URL=postgresql+psycopg://test:test@localhost:5433/trading_strategy
```

### Конфигурация стратегии

Версионируемая конфигурация находится в `config/strategy.toml`. Она содержит расчётный
капитал, фиксированные risk-параметры, максимум открытых позиций, `4H`, глубину истории и
статический universe из 12 USDT perpetual-инструментов. Секция `[research.breakout]`
фиксирует единственный baseline Этапа 1: окна breakout/EMA/ATR/swing, ATR-буфер и границы SL,
overextension, expected-room proxy, горизонты event study и календарный OOS cutoff. Точные
денежные значения, доли и дробные параметры записаны как TOML-строки и загружаются в
`Decimal`, без промежуточного binary float.

Отдельная секция `[research.simulation]` фиксирует Phase A Этапа 2: taker fee `0.055%` на
каждый fill, неблагоприятный slippage `0.05%`, активацию trailing на `+1.5R`, варианты
fixed-distance trailing `2/2.5/3 × ATR[t]` и `POSITION REVIEW` после 84 полностью прошедших
bars. Эти значения являются версионируемыми гипотезами и не подбираются по результатам.

Loader строго поддерживает только `exchange = "bybit"`, `category = "linear"` и
`timeframe = "4H"`. Конфигурация стратегии не читается из environment и не меняет universe
автоматически.

### Runtime-настройки Bybit

- `BYBIT_BASE_URL` — origin публичного API, по умолчанию `https://api.bybit.com`;
- `BYBIT_TIMEOUT_SECONDS` — timeout одного HTTP-запроса, по умолчанию `10`;
- `BYBIT_MAX_RETRIES` — число повторов после первой попытки, по умолчанию `3`.

Эти настройки не требуют `DATABASE_URL`. API credentials клиенту не передаются и в
`.env.example` отсутствуют.

## PostgreSQL

Проверить итоговую Compose-конфигурацию и запустить базу:

```shell
docker compose config
docker compose up -d
docker compose ps
```

Состояние PostgreSQL также можно проверить напрямую:

```shell
docker compose exec postgres pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"
```

Остановить контейнер без удаления данных:

```shell
docker compose stop
```

Повторный `docker compose up -d` использует named volume `postgres_data`. Команда
`docker compose down` также сохраняет named volume, пока явно не передан флаг `--volumes`.
Не используйте `docker compose down --volumes` для обычной остановки: он удаляет локальную
историю Market Data.

## Миграции

Применить текущую схему, посмотреть версию, откатить все миграции и применить их повторно:

```shell
alembic upgrade head
alembic current
alembic downgrade base
alembic upgrade head
```

Alembic создаёт объекты внутри уже существующей базы; саму базу создаёт PostgreSQL-контейнер.

## Тесты и проверка качества

Стандартные unit-тесты Bybit используют `httpx.MockTransport` и не обращаются в интернет.
Выполните:

```shell
.venv/bin/pytest -q
ruff check .
```

Интеграционный тест миграций временно создаёт чистую базу `trading_strategy_test`, проверяет
`upgrade → downgrade → upgrade` и удаляет только эту тестовую базу. Если `DATABASE_URL` не
задан, PostgreSQL integration-тесты будут пропущены с явным сообщением. Repository/validator
integration-тесты аналогично используют отдельную временную базу
`trading_strategy_stage0_test`; рабочие таблицы они не очищают.
В этой же отдельной базе integration-тест research service проверяет полный read-only путь
и сравнивает все строки `instruments`/`candles` до и после команды.

## Команды Market Data

После запуска PostgreSQL и `alembic upgrade head` первоначально синхронизировать весь
configured universe и проверить сохранённые данные можно так:

```shell
trading-strategy market-data sync
trading-strategy market-data validate
```

Эквивалентный запуск без console script:

```shell
python -m trading_strategy market-data sync
python -m trading_strategy market-data validate
```

Обе команды принимают `--config PATH` и `--symbol SYMBOL`. Один symbol разрешён только если
он входит в `market_data.universe`; без `--symbol` 12 инструментов обрабатываются
последовательно в порядке TOML-конфигурации.

При пустой истории sync запрашивает диапазон от максимума launch time инструмента и
`now - 365 × history_years days` до текущего UTC-времени. При существующей истории range
начинается с последней сохранённой свечи: overlap в одну свечу позволяет принять исправление
источника. Незакрытые свечи повторно отклоняются service перед записью.

HTTP-загрузка не входит в DB transaction. Для каждого symbol после успешной загрузки
открывается отдельная transaction, в которой upsert выполняется батчами. Ошибка откатывает
только этот symbol, остальные продолжают обрабатываться, а общий результат остаётся
неуспешным. Идентичный replay не создаёт дубликаты и не меняет `updated_at`/`ingested_at`;
реально изменившаяся историческая свеча обновляется.

`market-data validate` ничего не исправляет. Он проверяет metadata configured universe,
UTC `4H` grid, закрытость, уникальность, OHLCV-инварианты и непрерывность временного ряда,
а также печатает row count, min/max, gaps и ограниченный набор примеров ошибок для каждого
symbol.

Exit codes обеих команд:

- `0` — все выбранные symbols успешно синхронизированы или валидны;
- `1` — operational/data error либо частичный сбой;
- `2` — ошибка синтаксиса аргументов `argparse`.

Ожидаемые ошибки выводятся без traceback, `DATABASE_URL`, пароля и полного ответа API.

## Breakout event study — Этап 1

После успешного `market-data validate` запустить исследование всего configured universe:

```shell
trading-strategy research breakout-study --output-dir artifacts/stage1
```

Команда также принимает общий `--config PATH` и опциональный `--symbol SYMBOL`. Она читает
только локальную PostgreSQL, сначала повторяет Market Data validation и при любой ошибке
завершается с exit code `1` до замены отчётов. Bybit client и сеть в research-контуре не
используются.

### Зафиксированный baseline

На закрытии свечи `t` Long breakout означает, что `close[t]` строго выше максимального high
только предыдущих 20 свечей. Для Short правило зеркально. Текущая свеча не входит в окно.
Trend filter требует для Long `EMA50[t] > EMA200[t]` и `close[t] > EMA200[t]`; Short использует
обратные сравнения. EMA начинается с SMA, `ATR(14)` считается по формуле Wilder.

Последний swing low/high ищется в пределах 40 свечей и может использоваться только после
двух правых подтверждающих свечей. SL ставится за swing с буфером `0.25 ATR`; допустимо
включительно `1.5–3 ATR` от entry. Overextension свыше `2.5 ATR` от EMA50 отклоняется.
Expected-room proxy — противоположный экстремум предыдущих 540 свечей: известный запас
должен быть строго больше `1R`; если entry уже пробил экстремум всего окна, veto пропускается
с явным `OPEN_BEYOND_LOOKBACK`.

`R` — абсолютное расстояние от `entry = close[t]` до structural SL. Planned theoretical
quantity равен `25.3125 USDT / R`, notional — `quantity × entry`; lot size, плечо, margin и
liquidation не моделируются. Если применимы несколько отказов, они сохраняются вместе в
стабильном порядке. Обычная свеча без breakout не превращается в `NO TRADE`. Cooldown и
подавление пересекающихся events отсутствуют: исследуются setup events, а не портфель.

### Event study и sealed OOS

Будущий путь принятого события всегда начинается со свечи `t+1` и содержит ровно 84 закрытые
`4H` свечи. Отчёт считает MFE (максимальное благоприятное движение), MAE (максимальное
неблагоприятное движение), результат первого касания `+1R/-1R` и `+2R/-1R`, а также
R-return по close через 6/18/42/84 bars (1/3/7/14 дней). Если target и stop впервые
затронуты одной OHLC-свечой, outcome равен `AMBIGUOUS`: внутрисвечной порядок не угадывается.

Единый период с `2025-12-01T00:00:00Z` полностью зарезервирован как out-of-sample. В Этапе 1
manifest раскрывает только его диапазон и row count, а отдельное предупреждение подтверждает,
что OOS performance sealed и не рассчитывалась.
Сигнал включается в IS performance, только если весь 84-bar horizon непрерывен и завершается
до cutoff. OOS-свечи не участвуют ни в сигналах, ни в агрегатах.

Команда детерминированно и безопасно заменяет пять файлов только после успешного расчёта:

- `long_events.csv` — принятые Long events и индивидуальные метрики;
- `short_events.csv` — принятые Short events;
- `rejections.csv` — только реальные breakout-кандидаты с reason codes;
- `summary.json` — отдельные Long/Short агрегаты в целом и по symbol;
- `manifest.json` — schema/config snapshot, IS/OOS ranges/counts и технические счётчики.

Повторный запуск на неизменных БД и TOML создаёт byte-identical файлы. В них нет времени
запуска или абсолютных путей. Нулевое число accepted events остаётся успешным результатом и
не является поводом менять параметры.

Baseline-параметры — заранее зафиксированная непроверенная гипотеза, а не оптимальные
значения и не торговая рекомендация. Stage 1 не учитывает комиссии, funding, slippage,
фактическое исполнение, trailing, одновременные позиции, portfolio limits, equity curve или
drawdown; всё это относится к следующим этапам после отдельного решения.

Exit codes research-команды: `0` — корректный отчёт (независимо от качества результата),
`1` — configuration/data/database/calculation error, `2` — синтаксис `argparse`.

## IS trade simulation — Этап 2, Phase A

После принятого Stage 1 запустить сравнение трёх trailing-вариантов для полного universe:

```shell
trading-strategy research simulate-breakout \
  --partition in-sample \
  --output-dir artifacts/stage2/is
```

Команда также поддерживает `--config PATH` и диагностический `--symbol SYMBOL`. Единственное
допустимое значение `--partition` сейчас — `in-sample`: `out-of-sample` отклоняется
`argparse` с exit code `2` до загрузки или расчёта performance. Simulator повторно вызывает
Market Data validation, читает локальные свечи и использует только уже принятые causal
Stage 1 events. Structural SL, `ATR[t]` и правила baseline не пересчитываются другим
алгоритмом и не меняются.

### Entry, fixed risk и расходы

Сигнал известен на close свечи `t`; виртуальный вход происходит на open непрерывной свечи
`t+1`. Для Long `entry_fill = open[t+1] × (1 + slippage)`, для Short —
`open[t+1] × (1 - slippage)`. Если open или adverse fill уже находится за structural SL,
событие получает `SKIPPED_GAP_THROUGH_STOP`, а позиция не открывается.

Для открытой сделки исходный gross risk всегда равен `3375 × 0.0075 = 25.3125 USDT`:

```text
initial_risk_per_unit = abs(entry_fill - structural_stop)
quantity = 25.3125 / initial_risk_per_unit
entry_fee = quantity × entry_fill × taker_fee_rate
```

Quantity не округляется по lot size; leverage, margin и liquidation не моделируются. Stop,
действовавший до начала свечи, проверяется первым. При gap Long получает base fill на худшем
из open и stop, Short — симметрично; затем выход дополнительно ухудшается на slippage.
Каждый выход платит отдельную taker fee:

```text
Long gross PnL  = quantity × (exit_fill - entry_fill)
Short gross PnL = quantity × (entry_fill - exit_fill)
net PnL         = gross PnL - entry_fee - exit_fee
realized R      = net PnL / 25.3125
```

Baseline `0.055%` соответствует опубликованной базовой taker fee Bybit для non-VIP
perpetual/futures на дату фиксации решения, но тариф зависит от account, региона и VIP.
Перед paper/live необходимо проверить `My Fee Rate` в аккаунте; источник:
[Bybit Trading Fee Structure](https://www.bybit.com/en/help-center/article/Trading-Fee-Structure).
Slippage `0.05%` — консервативная исследовательская оценка, а не измеренное исполнение.

### Conservative fixed-ATR trailing

Каждая сделка независимо прогоняется для `2`, `2.5` и `3 × ATR[t]`; значение `ATR[t]`
фиксируется на весь lifecycle. На каждой OHLC-свече порядок строго такой:

1. проверить stop, существовавший до начала свечи;
2. если он сработал, закрыть сделку и не использовать high/low этой свечи дальше;
3. иначе после close обновить favorable extreme;
4. при первом достижении `+1.5R` активировать trailing только для следующей свечи;
5. ratchet, рассчитанный по завершённой свече, также применить только со следующей;
6. никогда не ослаблять stop.

Новый stop защищает не хуже расчётного breakeven после normal non-gap exit, обеих fees и
exit slippage. Trigger вычисляется отдельно для направлений:

```text
Long BE  = entry_fill × (1 + fee) / ((1 - fee) × (1 - slippage))
Short BE = entry_fill × (1 - fee) / ((1 + fee) × (1 + slippage))
```

Если позиция пережила 84 полных bars от entry, журнал получает `POSITION_REVIEW_DUE`, но
time-exit не создаётся. Открытая до IS cutoff позиция получает
`OPEN_AT_PARTITION_BOUNDARY`: её последний IS close переоценивается с предполагаемыми
adverse slippage и exit fee. `marked_net_pnl_usdt/marked_r` остаются отделены от
`net_pnl_usdt/realized_r`; ни одна свеча с временем `>= 2025-12-01T00:00:00Z` не может
закрыть, активировать trailing или переоценить IS-сделку.

### Артефакты и ограничения curve

Атомарно публикуются шесть trade CSV (`trades_long_2.csv` … `trades_short_3.csv`),
`curves.csv`, `comparison.json` и `manifest.json`. Каждая trade row содержит entry/risk,
fees/slippage, stop, activation/review, стабильный JSON всех state transitions, exit либо
boundary mark и итоговые `R`/USDT. Повтор на неизменных БД/config создаёт byte-identical
файлы без wall-clock timestamps и абсолютных путей.

`curves.csv` — только `independent-event cohort curve`: closed event добавляет net PnL во
время exit, а все boundary marks — отдельным финальным snapshot. Overlapping events не
подавляются, доступный капитал и margin не проверяются, fixed risk не compounding. Поэтому
realized/marked equity и drawdown нужны для сравнения вариантов и не являются исполнимой
portfolio equity. Long и Short сравниваются отдельно; combined view только дополнительный.
Команда не выбирает победителя и не создаёт frozen selection.

Funding исключён из каждого Phase A отчёта; также отсутствуют OI, dynamic ATR, lot-size,
leverage, margin, liquidation и Portfolio Selector. После просмотра IS пользователь отдельно
выбирает допустимые направления и один multiplier для каждого. До такого решения OOS
остаётся sealed; Phase A console и manifest явно сообщают `OOS SEALED — NOT RUN`.

## Публичный клиент Bybit

Системный timeframe `4H` отправляется в Bybit как interval `240`. Метод диапазона принимает
timezone-aware UTC границы `[start, end)`, запрашивает страницы последовательно в обратном
направлении и после каждой страницы устанавливает следующий `end` в
`oldest_start_ms - 1`. Результат дедуплицируется и возвращается по возрастанию `open_time`.

REST kline не содержит признака `confirm`, поэтому свеча возвращается только при условии
`open_time + 4 hours <= response.time`. Если server time отсутствует, используется локальный
UTC clock. Текущая незакрытая свеча всегда исключается. Диапазон initial/incremental загрузки
задаёт sync service, а transport получает только явные UTC-границы.

После unit-тестов выполнить один ручной read-only smoke request к mainnet:

```shell
.venv/bin/python scripts/smoke_bybit.py
```

Smoke получает `Instruments Info` и одну страницу `4H` candles для `BTCUSDT`, проверяет UTC,
`Decimal` и отсутствие незакрытой свечи. Он ничего не записывает в PostgreSQL и не входит в
стандартный test suite. Полная реальная синхронизация выполняется только явной CLI-командой.

## Начальная схема

- `instruments` хранит идентификатор инструмента на бирже и признак его активности;
- `candles` хранит точные OHLCV-значения. Свеча определяется составным первичным ключом
  `(instrument_id, timeframe, open_time)`.

Составной ключ одновременно поддерживает выборку диапазона времени для одного инструмента и
timeframe, поэтому отдельный дублирующий индекс не создаётся. Внешний ключ использует
`ON DELETE RESTRICT`, чтобы инструмент нельзя было случайно удалить вместе с историей свечей.
