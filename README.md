# TradingStrategy

Проект содержит воспроизводимый контур Market Data и один read-only event study для
закрытых `4H` свечей:

`Bybit V5 public REST → PostgreSQL → validation → breakout study → CSV/JSON`.

Клиент не использует API key/secret. Система не имеет торгового доступа к Bybit. Breakout
study не является backtest, не моделирует сделки и никогда не обращается к сети.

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
