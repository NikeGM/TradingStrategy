# TradingStrategy

Проект содержит воспроизводимый контур Market Data для закрытых `4H` свечей:

`Bybit V5 public REST → domain models → sync service → repositories → PostgreSQL`.

Клиент не использует API key/secret. Система не имеет торгового доступа к Bybit и пока не
содержит setup, индикаторы, backtest или другую торговую логику.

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
статический universe из 12 USDT perpetual-инструментов. Точные денежные значения и доли
записаны как TOML-строки и загружаются в `Decimal`, без промежуточного binary float.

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
