# Результат разработческого чата: завершение Этапа 0

Дата: 2026-08-29

## Выполненная цель

Реализованы все оставшиеся требования шага 0.3 и выполнен общий критерий выхода
`Этапа 0 — фундамент проекта и Market Data`: одна CLI-команда последовательно обновляет
configured universe из 12 Bybit USDT perpetual-инструментов, другая независимо валидирует
сохранённые закрытые `4H` свечи. Сохранение идемпотентно, реально изменившаяся историческая
свеча обновляется, а ошибка одного symbol изолируется его DB transaction и делает общий
результат неуспешным без остановки остальных symbols.

В рабочую PostgreSQL-базу выполнена первоначальная загрузка примерно трёх лет данных:
`78 828` свечей. Первая и повторная валидации успешны. Повторная реальная sync запросила по
одной overlap-свече на symbol и завершилась с `written=0`, `unchanged=12`; дубликатов нет.

Части 0.1/0.2, существующая схема и миграция не переделывались. Setup, индикаторы, backtest,
торговый API, WebSocket, scheduler, funding/OI и другая функциональность следующих этапов не
добавлялись. Отметки `plan.md` не изменялись.

## Реализованный контур

- Engine и session factory создаются явно из `DatabaseSettings`; import не открывает
  соединение, engine принадлежит вызывающему коду, session закрывается, commit/rollback
  выполняется на transaction boundary.
- `InstrumentRepository` реализует identity `(bybit, linear, symbol)`, find/get id/latest
  candle и условный metadata upsert без изменения `created_at` и без лишнего `updated_at`.
- `CandleRepository` выполняет PostgreSQL batch upsert по
  `(instrument_id, timeframe, open_time)`, использует null-safe `IS DISTINCT FROM`, меняет
  `ingested_at` только при фактическом изменении и возвращает
  `received/written/unchanged`.
- Sync service последовательно обрабатывает universe, отделяет HTTP от DB transaction,
  рассчитывает initial range с launch-time boundary и incremental range с overlap последней
  свечи, повторно проверяет instrument/candles и формирует структурированный отчёт.
- Read-only validator проверяет identity/metadata/enabled, наличие `4H`, чужие timeframe,
  UTC-grid, закрытость, уникальность, OHLCV, сортировку и ровный четырёхчасовой ряд; ошибки
  ограничиваются пятью безопасными примерами на symbol.
- CLI доступен как `trading-strategy` и `python -m trading_strategy`, поддерживает
  `market-data sync|validate`, `--symbol`, `--config`, exit codes `0/1/2`, безопасные ошибки
  без обычного traceback и без вывода пароля.
- INFO-логирование оставлено на уровне symbol/range/counts; transport request/page logs
  понижены до WARNING/DEBUG, чтобы итог по 12 инструментам оставался читаемым.

## Изменённые файлы

- `pyproject.toml` — добавлен console entry point `trading-strategy`.
- `src/trading_strategy/__main__.py` — добавлен запуск через `python -m trading_strategy`.
- `src/trading_strategy/cli.py` — argparse CLI, orchestration runtime dependencies,
  форматирование отчётов и стабильные exit codes.
- `src/trading_strategy/db/session.py`, `src/trading_strategy/db/__init__.py` — явное создание
  engine/session factory и exports.
- `src/trading_strategy/exceptions.py` — безопасная application-ошибка DB operation.
- `src/trading_strategy/market_data/repositories.py` — instrument/candle repositories и
  статистика условного batch upsert.
- `src/trading_strategy/market_data/service.py` — последовательный sync service,
  initial/incremental ranges, защитные проверки и transaction-per-symbol.
- `src/trading_strategy/market_data/validator.py` — структурированный read-only validator и
  компактное CLI-форматирование.
- `src/trading_strategy/market_data/bybit.py` — только уровень page-log изменён с INFO на
  DEBUG; поведение принятого клиента 0.2 не менялось.
- `tests/test_market_data_service.py` — unit-тесты ranges, последовательности,
  partial failure, transaction boundary и защитных проверок.
- `tests/test_market_data_postgres.py` — PostgreSQL integration-тесты upsert/replay/update,
  nullable turnover, latest, rollback, repeated service sync и validator.
- `tests/test_cli.py` — выбор universe/symbol, форматирование и exit codes CLI.
- `README.md` — путь данных, sync/validate, ranges, transaction/upsert, exit codes, порт
  `5433`, named volume и явные границы отсутствующей торговой функциональности.
- `summary.md` — полностью перезаписан этим отчётом.

Существовавшие до разработки незакоммиченные изменения `AGENTS.md`,
`docs/decisions.md`, `instructions.md` и `plan.md` сохранены без изменений со стороны этого
разработческого чата. `docs/architecture.md` в исходном и итоговом `git status` не изменён.

## Выполненные проверки

### Автоматические и статические

- Исходный baseline до изменений: `.venv/bin/pytest -q` — `73 passed, 1 skipped`;
  `.venv/bin/ruff check .` — успешно.
- Целевые unit-тесты service/CLI после реализации — `21 passed`.
- Целевые PostgreSQL integration-тесты — `7 passed`; создавалась и удалялась только отдельная
  база `trading_strategy_stage0_test`.
- Финальный полный прогон с PostgreSQL:
  `DATABASE_URL=postgresql+psycopg://test:test@localhost:5433/trading_strategy
  .venv/bin/pytest -q` — `102 passed` без skipped.
- Миграционный integration-тест внутри полного suite выполнил
  `upgrade → downgrade → upgrade` только в отдельной базе `trading_strategy_test`.
- `.venv/bin/ruff check .` — `All checks passed!`.
- `.venv/bin/python -m compileall -q src tests scripts migrations` — успешно.
- `.venv/bin/python -m pip check` — `No broken requirements found`.
- `docker compose config -q` — успешно.
- `git diff --check` — ошибок нет.
- Editable install `.venv/bin/python -m pip install -e '.[dev]'` — успешно; console entry
  point создан.
- `trading-strategy market-data sync --help` и
  `python -m trading_strategy market-data validate --help` — exit `0`.

### PostgreSQL и миграции

- `POSTGRES_PORT=5433 docker compose ps` — контейнер PostgreSQL `healthy`.
- `alembic upgrade head` на рабочей базе — успешно.
- `alembic current` — `20260829_0001 (head)`.
- `alembic check` — `No new upgrade operations detected`.
- Прямая read-only SQL-проверка после двух sync:
  `instruments=12`, `candles=78828`, `duplicate_groups=0`.
- Рабочий named volume и база после проверки оставлены на месте.

### CLI и реальные read-only Bybit-проверки

- До initial sync рабочая CLI validation ожидаемо вернула exit `1`:
  `12` отсутствующих instruments, `rows=0`. Это подтвердило пустое исходное состояние, а не
  сбой реализации.
- `scripts/smoke_bybit.py` — exit `0`: `BTCUSDT`, public Instruments Info, две закрытые
  свечи, newest `2026-08-28T16:00:00+00:00`, тип `Decimal`.
- Первоначальный `market-data sync` всего universe — exit `0`:
  `symbols=12`, `fetched=78828`, `written=78828`, `unchanged=0`.
- Первая `market-data validate` — exit `0`:
  `symbols=12`, `rows=78828`, `gaps=0`, `errors=0`.
- Повторный инкрементальный `market-data sync` — exit `0`: каждый range начался с
  `2026-08-28T16:00:00+00:00`, итог `fetched=12`, `written=0`, `unchanged=12`.
- Повторная `market-data validate` — exit `0`:
  `symbols=12`, `rows=78828`, `gaps=0`, `errors=0`.
- Все обращения к Bybit были публичными read-only GET без API key/secret; торговых операций
  не выполнялось.

Первый непривилегированный запуск PostgreSQL integration-тестов и одна прямая Docker-проверка
были заблокированы sandbox (`Operation not permitted`). Разрешённые повторные запуски прошли;
это ограничение среды чата, а не продукта.

## Компактная статистика сохранённых данных

| Symbol | Rows | Min open time UTC | Max open time UTC | Gaps | Errors |
|---|---:|---|---|---:|---:|
| BTCUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| ETHUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| SOLUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| BNBUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| XRPUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| DOGEUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| ADAUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| AVAXUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| LINKUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| LTCUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| BCHUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| DOTUSDT | 6569 | 2023-08-30 00:00 | 2026-08-28 16:00 | 0 | 0 |
| **Итого** | **78828** | **2023-08-30 00:00** | **2026-08-28 16:00** | **0** | **0** |

## Пункты Этапа 0 — кандидаты на завершение

Разработческий чат не меняет `plan.md`. Кандидатами на отметку `[x]` после архитектурной
приёмки считаются все шесть оставшихся непроверенных пунктов шага 0.3:

- реализовать идемпотентное сохранение и дозагрузку свечей в PostgreSQL;
- проверять уникальность, сортировку, OHLC-инварианты и пропуски;
- добавить CLI-команды обновления и проверки данных;
- добавить unit-тесты orchestration и persistence без обязательного доступа к сети;
- добавить интеграционные тесты PostgreSQL для upsert и повторной дозагрузки;
- документировать установку, конфигурацию, команды и схему данных.

Общий критерий выхода Этапа 0 также является кандидатом на приёмку: sync/validate работают
для полного universe, replay не создаёт дубликаты, а полный suite проходит. Уже принятые
пункты 0.1/0.2 и две ранее отмеченные проверки UTC/closedness не переоткрывались.

## Известные ограничения и долг

- Host port `5432` занят другой службой, поэтому локальный PostgreSQL остаётся healthy на
  `5433`; project default `5432` не менялся, альтернативный порт документирован.
- Глубина `history_years=3` означает ровно `365 × 3` дней от времени запуска. Так как начало
  range не обязано лежать на `4H` grid, первая сохранённая свеча — следующий доступный grid
  point (`2023-08-30 00:00 UTC`); это ожидаемое поведение.
- Максимум данных соответствует последней закрытой свече на момент приёмки
  (`2026-08-28 16:00 UTC`). Дальнейшая актуализация требует явного повторного sync; scheduler
  намеренно не входит в Этап 0.
- Standard pytest не обращается к интернету. Реальные smoke/sync отделены и требуют доступа
  к public Bybit API.
- Рабочая база и named volume локальны и не версионируются Git; они намеренно не удалены.
- Незавершённой функциональной работы внутри границ текущей stage-инструкции не известно.

## Отклонения от instructions.md

Функциональных отклонений и расширения scope нет. Новых миграций/таблиц и destructive
операций над рабочими данными не было. Единственное изменение в принятой части 0.2 — уровень
page-log Bybit с INFO на DEBUG для выполнения требования читаемого CLI; HTTP-поведение и
нормализация не менялись.

## Вопросы и решения для архитектурного рассмотрения

Новых продуктовых, архитектурных или risk-решений не требуется. Реализация следует
`D-026`–`D-029`.

## Итоговый git status

Сохранены pre-existing modified-файлы:

- `AGENTS.md`;
- `docs/decisions.md`;
- `instructions.md`;
- `plan.md`.

Изменены разработческим чатом:

- `README.md`;
- `pyproject.toml`;
- `src/trading_strategy/db/__init__.py`;
- `src/trading_strategy/exceptions.py`;
- `src/trading_strategy/market_data/bybit.py`;
- `summary.md`.

Добавлены разработческим чатом:

- `src/trading_strategy/__main__.py`;
- `src/trading_strategy/cli.py`;
- `src/trading_strategy/db/session.py`;
- `src/trading_strategy/market_data/repositories.py`;
- `src/trading_strategy/market_data/service.py`;
- `src/trading_strategy/market_data/validator.py`;
- `tests/test_cli.py`;
- `tests/test_market_data_postgres.py`;
- `tests/test_market_data_service.py`.

Commit, push, staging, reset, checkout, clean и удаление данных/volume не выполнялись.

## Рекомендуемый следующий шаг

Архитектурному чату проверить реализацию, тесты, README и рабочую статистику, затем отметить
кандидаты шага 0.3 и общий критерий выхода Этапа 0 в `plan.md`. К Этапу 1 переходить только
после этой приёмки.
