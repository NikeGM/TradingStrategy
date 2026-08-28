# Результат разработческого чата: коррекция 0.1 и шаг 0.2

Дата: 2026-08-29

## Выполненная цель

Сначала выполнена обязательная коррекция приёмки шага 0.1: в 11 перечисленных в
`instructions.md` новых файлах удалена лишняя пустая строка в конце, оставлен ровно один
завершающий newline. Поведение шага 0.1 не менялось.

Затем реализован только шаг 0.2: добавлены версионируемая TOML-конфигурация стратегии,
независимые immutable доменные модели Market Data и синхронный публичный Bybit V5 REST
client без API credentials. Клиент получает и строго нормализует один linear USDT perpetual
instrument и закрытые `4H` свечи заданного диапазона, выполняет последовательную обратную
пагинацию, дедупликацию и ограниченные retries.

Запись данных в PostgreSQL, repositories/upsert, CLI обновления, автоматическая загрузка
трёхлетней истории, WebSocket, scheduler и торговая логика не добавлялись. Схема БД и
миграция шага 0.1 не изменялись.

## Изменённые файлы

- `.env.example` — исправлен EOF шага 0.1 и добавлены публичные runtime-настройки
  `BYBIT_BASE_URL`, `BYBIT_TIMEOUT_SECONDS`, `BYBIT_MAX_RETRIES`; API key/secret не добавлены.
- `.gitignore`, `compose.yaml`, `migrations/script.py.mako`,
  `src/trading_strategy/__init__.py`, `src/trading_strategy/db/__init__.py`,
  `src/trading_strategy/db/base.py`, `src/trading_strategy/db/models.py` — удалена только
  лишняя пустая строка EOF по коррекции 0.1.
- `README.md` — исправлен EOF шага 0.1 и документированы strategy TOML, runtime-переменные,
  публичность клиента, соответствие `4H` → `240`, reverse pagination, правило закрытой
  свечи, офлайн-тесты и ручной smoke request.
- `pyproject.toml` — исправлен EOF шага 0.1 и добавлена закреплённая runtime-зависимость
  `httpx==0.28.1`.
- `config/strategy.toml` — добавлены принятые capital/risk-параметры, `max_positions = 3`,
  `4H`, три года истории и статический universe из 12 инструментов; точные значения
  записаны строками для загрузки в `Decimal`.
- `src/trading_strategy/exceptions.py` — вынесена общая `ConfigurationError` без зависимости
  от инфраструктурных слоёв.
- `src/trading_strategy/strategy_config.py` — добавлены типизированные конфигурационные
  dataclasses и строгий loader на `tomllib` с точным Decimal parsing и валидацией всех
  обязательных полей.
- `src/trading_strategy/market_data/domain.py`,
  `src/trading_strategy/market_data/__init__.py` — добавлены frozen/slots `InstrumentInfo` и
  `MarketCandle` с UTC, Decimal и OHLCV-инвариантами без SQLAlchemy/DB.
- `src/trading_strategy/market_data/settings.py` — добавлена независимая environment-
  конфигурация публичного Bybit transport с проверкой URL, timeout и bounded retries.
- `src/trading_strategy/market_data/bybit.py` — реализованы публичные Instruments Info и
  Kline endpoint, строгая схема ответа, отдельные transport/HTTP/API/payload ошибки,
  injectable client/transport/clock/sleeper, context manager, retry/backoff, reverse
  pagination, deduplication, сортировка и фильтрация незакрытых свечей.
- `scripts/smoke_bybit.py` — добавлена ручная read-only mainnet-проверка одного инструмента и
  одной страницы последних свечей без обращения к PostgreSQL.
- `tests/test_config.py` — исправлен EOF шага 0.1, сохранены DB-тесты и добавлена проверка
  независимых runtime-настроек Bybit.
- `tests/test_strategy_config.py` — покрыты загрузка repository TOML, точность Decimal,
  обязательные поля и все требуемые конфигурационные ограничения.
- `tests/test_domain.py` — покрыты immutable/slots, UTC, Decimal, finite и OHLCV-инварианты.
- `tests/test_bybit_client.py` — через `httpx.MockTransport` покрыты точные endpoint/query,
  Instruments Info, UTC/Decimal parsing, закрытая свеча, несколько reverse pages,
  deduplication, пустая страница, неподвижная граница, malformed JSON/schema/row, retCode,
  transport/429/5xx retry, exhaustion, non-retriable ошибки и закрытие owned client.
- `summary.md` — полностью перезаписан текущим отчётом.

Существовавшие до разработки изменения в `docs/architecture.md`, `docs/decisions.md`,
`instructions.md` и `plan.md` сохранены. Разработческий чат не изменял `plan.md` и не менял
отметки выполнения.

## Выполненные проверки

- Байтовая проверка обязательной коррекции 0.1 сразу после патча — `checked=11 bad=[]`:
  каждый из 11 файлов завершался одним newline и не завершался двумя.
- Первый `.venv/bin/python -m pip show httpx` сообщил, что `httpx` отсутствует; связанный
  через `&&` тестовый запуск не начался. После этого `.venv/bin/python -m pip install -e
  '.[dev]'` успешно обновил editable-установку и поставил `httpx==0.28.1` с зависимостями.
- Целевой unit-прогон конфигурации, domain и Bybit client после первой реализации —
  `67 passed`; после него тесты ещё были дополнены пограничными случаями.
- Промежуточный `ruff check .` сначала нашёл несортированный import и одну длинную строку;
  после исправления прошёл. После разделения DB/transport settings следующий прогон нашёл
  один `B018`; он также исправлен. Финальный `ruff check .` — `All checks passed!`.
- Полный `.venv/bin/pytest -q` без `DATABASE_URL` — `72 passed, 1 skipped`; PostgreSQL-тест
  ожидаемо пропущен, сетевых запросов standard suite не выполнял.
- `POSTGRES_PORT=5433 docker compose ps` — PostgreSQL имеет статус `healthy`.
- Промежуточный полный прогон с `DATABASE_URL` на порту `5433` — `73 passed`; после
  добавления последних пограничных тестов финальный прогон — `74 passed` без пропусков.
  Интеграционный тест выполнил `upgrade → downgrade → upgrade` в отдельной базе
  `trading_strategy_test` и удалил её.
- `python3 -m compileall -q src tests scripts migrations` — успешно.
- `DATABASE_URL=... .venv/bin/alembic check` — `No new upgrade operations detected`.
- `docker compose config -q` — успешно.
- `.venv/bin/python -m pip check` — `No broken requirements found`.
- `git diff --check` — ошибок не найдено.
- Отдельная проверка всех 33 текстовых файлов вне `.git/.venv` на trailing whitespace и
  EOF — `text_files=33 bad=[]`. Она включает untracked-файлы, которые обычный
  `git diff --check` не видит, и подтверждает коррекцию 0.1.
- Статический поиск `sqlalchemy|trading_strategy.db` в domain/transport/config/smoke слоях
  Market Data не нашёл зависимостей.
- Первый `.venv/bin/python scripts/smoke_bybit.py` в sandbox исчерпал 4 попытки из-за
  запрещённого DNS (`nodename nor servname provided`). Повторный разрешённый read-only
  mainnet-запуск успешно вернул:
  `instrument=BTCUSDT launch_time=2020-03-15T00:00:00+00:00 closed_candles=2
  newest=2026-08-28T12:00:00+00:00 numeric_type=Decimal`. Свечи были UTC, Decimal и закрыты.

## Известные ограничения, долг и незавершённая работа

- На рабочей машине host port `5432` занят; PostgreSQL оставлен запущенным и healthy на
  `5433`. Значение проекта по умолчанию осталось `5432`, named volume не удалялся.
- `history_years = 3` задаёт целевую глубину, но клиент намеренно не запускает загрузку сам:
  вызывающий код обязан явно передать UTC-диапазон. Оркестрация и сохранение относятся к
  шагу 0.3.
- Standard suite полностью mock-based для HTTP. Реальный smoke является отдельной ручной
  проверкой и требует сети.
- Функциональность шага 0.3 и следующих этапов намеренно отсутствует.

## Отклонения от instructions.md

Функциональных отклонений и расширения scope нет. Официальные ответы Bybit в документации и
успешном smoke не выявили расхождений с заданием. Первый smoke был заблокирован только
сетевой песочницей и успешно повторён с разрешённым read-only доступом.

## Вопросы и решения для архитектурного рассмотрения

Новых архитектурных, продуктовых или risk-решений не требуется.

## Пункты plan.md — кандидаты на завершение

Разработческий чат считает кандидатами все пункты шага 0.2, но не меняет их отметки:

- добавить конфигурацию капитала, риск-лимитов, timeframe и статического universe;
- реализовать публичный клиент Bybit для OHLCV без торговых ключей;
- реализовать постраничную загрузку примерно трёх лет истории через явный range method;
- нормализовать ответы Bybit в типизированную доменную модель свечи.

Дополнительно устранено обязательное замечание приёмки шага 0.1 по пустым строкам EOF.

## Итоговый git status

Ожидаемо сохранена общая незакоммиченная рабочая копия: modified
`docs/architecture.md`, `docs/decisions.md`, `instructions.md`, `plan.md`; untracked
`.env.example`, `.gitignore`, `README.md`, `alembic.ini`, `compose.yaml`, `config/`,
`migrations/`, `pyproject.toml`, `scripts/`, `src/`, `summary.md`, `tests/`.

Commit, push, staging и destructive-команды не выполнялись.

## Рекомендуемый следующий шаг

Архитектурному чату проверить коррекцию 0.1, реализацию и тесты шага 0.2, затем решить вопрос
об отметках кандидатов в `plan.md` и подготовить отдельное задание для шага 0.3.
