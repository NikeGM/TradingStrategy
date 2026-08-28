# TradingStrategy

Проект содержит локальный PostgreSQL, начальную схему Market Data и синхронный публичный
клиент Bybit V5 для получения закрытых `4H` свечей. Клиент не использует API key/secret,
не записывает данные в БД и не содержит торговой логики.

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
в локальном `.env`.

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
задан, интеграционный тест будет пропущен с явным сообщением.

## Публичный клиент Bybit

Системный timeframe `4H` отправляется в Bybit как interval `240`. Метод диапазона принимает
timezone-aware UTC границы `[start, end)`, запрашивает страницы последовательно в обратном
направлении и после каждой страницы устанавливает следующий `end` в
`oldest_start_ms - 1`. Результат дедуплицируется и возвращается по возрастанию `open_time`.

REST kline не содержит признака `confirm`, поэтому свеча возвращается только при условии
`open_time + 4 hours <= response.time`. Если server time отсутствует, используется локальный
UTC clock. Текущая незакрытая свеча всегда исключается. Клиент сам не начинает загрузку
трёхлетней истории: вызывающий код должен явно передать требуемый диапазон.

После unit-тестов выполнить один ручной read-only smoke request к mainnet:

```shell
.venv/bin/python scripts/smoke_bybit.py
```

Smoke получает `Instruments Info` и одну страницу `4H` candles для `BTCUSDT`, проверяет UTC,
`Decimal` и отсутствие незакрытой свечи. Он ничего не записывает в PostgreSQL и не входит в
стандартный test suite.

## Начальная схема

- `instruments` хранит идентификатор инструмента на бирже и признак его активности;
- `candles` хранит точные OHLCV-значения. Свеча определяется составным первичным ключом
  `(instrument_id, timeframe, open_time)`.

Составной ключ одновременно поддерживает выборку диапазона времени для одного инструмента и
timeframe, поэтому отдельный дублирующий индекс не создаётся. Внешний ключ использует
`ON DELETE RESTRICT`, чтобы инструмент нельзя было случайно удалить вместе с историей свечей.
