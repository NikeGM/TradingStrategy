# Результат разработческого чата: завершение Этапа 1

Дата: 2026-08-29

## Выполненная цель

Полностью реализован `Этап 1 — минимальный breakout-сканер и event study` в границах
`instructions.md`. Один заранее зафиксированный baseline читает только прошедшие существующий
validator закрытые `4H` свечи из локальной PostgreSQL, формирует причинно воспроизводимые
Long/Short breakout-кандидаты без look-ahead, рассчитывает structural SL и planned theoretical
sizing, выполняет 84-bar event study и атомарно создаёт отдельные детальные/агрегированные
CSV/JSON-отчёты.

Период с `2025-12-01T00:00:00Z` оставлен полностью закрытым out-of-sample. В артефактах и
консольном выводе присутствуют только его cutoff, диапазоны и row counts; сигналы и
performance этого периода не рассчитывались и не раскрывались. Для IS event весь будущий
84-bar horizon обязан закончиться до cutoff. Параметры по результатам не менялись и варианты
baseline не сравнивались.

Исходное состояние до изменений: `git status` показывал только pre-existing изменение
`instructions.md`; PostgreSQL была healthy на host port `5433`; baseline Этапа 0
`DATABASE_URL=... .venv/bin/pytest -q` завершился `102 passed`.

## Реализованный контур

- В `config/strategy.toml` добавлена полная секция `[research.breakout]` из stage-инструкции.
  Loader требует все поля, отклоняет неизвестные, проверяет quoted finite positive Decimal,
  положительные периоды, `EMA fast < slow`, `min SL < max SL`, строго возрастающие horizons,
  совпадение максимального horizon с event horizon и UTC `4H` grid для OOS cutoff.
- Read-only loader получает detached candles в детерминированном порядке, повторно защищается
  от отсутствующего instrument, чужого timeframe, не-UTC/не-`4H` timestamps, gaps,
  незакрытой свечи и недостаточных IS/OOS-фрагментов. Research-код не импортирует HTTP client
  и не выполняет SQL write.
- EMA начинается с SMA первых `p` close; Wilder ATR начинается со среднего первых `p` TR и
  далее использует рекуррентную формулу Wilder. Индикаторы, цены, SL, `R`, quantity, notional
  и агрегаты рассчитываются через `Decimal`, без binary float.
- Long/Short breakout использует только предыдущие 20 свечей. Публичная causal-проверка
  физически обрезает последовательность на `t`; изменение данных после `t` не меняет signal,
  trend filter, swing, SL, reasons или sizing на `t`.
- Trend filter, последний уже подтверждённый swing `2/2`, ATR-буфер, inclusive SL range
  `1.5–3 ATR`, inclusive overextension boundary `2.5 ATR`, 540-bar expected-room proxy и
  строгое требование `>1R` реализованы зеркально. Все вычислимые причины отказа сохраняются
  вместе в стабильном порядке.
- Для принятого event fixed risk равен `3375 × 0.0075 = 25.3125 USDT`; theoretical quantity
  равен `risk / R`, notional — `quantity × entry`. Lot size, leverage, margin и liquidation
  намеренно не добавлены.
- Event study начинает путь со свечи `t+1`, считает nonnegative MFE/MAE, независимые исходы
  `+1R/-1R` и `+2R/-1R`, а также close R-return через 6/18/42/84 bars. Одновременное первое
  касание target/stop одной свечой даёт `AMBIGUOUS`; внутрисвечной порядок не угадывается.
- Warm-up и последние IS-строки без полного horizon не считаются отказами и отражены в
  manifest отдельными technical counters. Обычные свечи без breakout также не попадают в
  `rejections.csv`; cooldown и подавление пересекающихся events отсутствуют.
- CLI-команда
  `trading-strategy research breakout-study --output-dir artifacts/stage1` поддерживает общий
  `--config` и опциональный `--symbol`, сначала выполняет Market Data validation и возвращает
  exit codes `0/1/2`. Ошибка до публикации не оставляет набор, выглядящий как новый полный
  отчёт.
- Пять отчётов полностью рассчитываются в памяти, записываются во временный каталог и только
  затем заменяют прежние файлы с rollback старых целей при ошибке. JSON key order и CSV row
  order стабильны; wall-clock timestamp и абсолютные пути отсутствуют.

## Изменённые файлы

- `config/strategy.toml` — versioned параметры единственного baseline и sealed OOS cutoff.
- `src/trading_strategy/strategy_config.py` — dataclasses и строгая валидация research config.
- `src/trading_strategy/cli.py` — research subcommand, read-only orchestration, краткий
  IS/OOS-safe console report и стабильные exit codes.
- `src/trading_strategy/research/__init__.py` — публичные базовые research exports.
- `src/trading_strategy/research/domain.py` — immutable candles/datasets, directions,
  outcomes, partitions и безопасные research errors.
- `src/trading_strategy/research/indicators.py` — чистые EMA, TR и Wilder ATR.
- `src/trading_strategy/research/loader.py` — read-only ordered PostgreSQL loader и защитные
  data-invariants.
- `src/trading_strategy/research/study.py` — breakout, swings, filters, structural SL,
  fixed-risk sizing, MFE/MAE, barriers и horizon returns.
- `src/trading_strategy/research/reports.py` — детерминированные агрегаты, CSV/JSON render и
  безопасная публикация полного набора файлов.
- `src/trading_strategy/research/service.py` — validation → load → study → publish application
  service без сети и DB writes.
- `tests/test_strategy_config.py` — все config-поля и граничные/ошибочные варианты.
- `tests/test_research_indicators.py` — известные точные последовательности EMA/TR/Wilder ATR.
- `tests/test_breakout_study.py` — previous-only breakout, future invariance, Long/Short
  symmetry, swing confirmation, границы фильтров, stable multi-reasons, sizing и OOS isolation.
- `tests/test_event_study.py` — Long/Short MFE/MAE/horizons и все четыре barrier outcomes.
- `tests/test_research_reports.py` — stable aggregates, sealed manifest, zero-event case и
  byte-identical повторная публикация.
- `tests/test_cli.py` — research selection/output/exit codes и запрет создания Bybit client.
- `tests/test_market_data_postgres.py` — полный research service в отдельной test database со
  сравнением каждой строки `instruments`/`candles` до и после.
- `README.md` — формула baseline, causal timing, команда/файлы, OOS boundary, MFE/MAE/R,
  `AMBIGUOUS`, отсутствие costs/execution/portfolio simulation и предупреждение о гипотезе.
- `artifacts/stage1/{long_events.csv,short_events.csv,rejections.csv,summary.json,manifest.json}`
  — реальные воспроизводимые IS-артефакты для 12 configured symbols.
- `summary.md` — полностью перезаписан этим отчётом.

Pre-existing изменение `instructions.md` сохранено без правок со стороны разработческого
чата. `plan.md`, `docs/decisions.md`, `docs/architecture.md`, Market Data schema/migration и
зависимости `pyproject.toml` не изменялись.

## Выполненные проверки

### Автоматические и статические

- Baseline до изменений с рабочим PostgreSQL: `102 passed`.
- Финальный полный suite с `DATABASE_URL` на `localhost:5433`: `137 passed in 0.86s`.
  В него входят Stage 0 regression, migration integration, все Stage 1 unit-тесты и
  PostgreSQL read-only integration service. Standard suite не обращается к Bybit.
- PostgreSQL integration использует только отдельные базы `trading_strategy_test` и
  `trading_strategy_stage0_test`; рабочая база тестами не очищалась.
- `.venv/bin/ruff check .` — `All checks passed!`.
- `.venv/bin/python -m compileall -q src tests scripts migrations` — успешно.
- `.venv/bin/python -m pip check` — `No broken requirements found` (pip cache недоступен
  sandbox-пользователю, что не влияет на окружение).
- `docker compose config -q` — успешно; контейнер PostgreSQL healthy.
- `git diff --check` — ошибок нет.
- `alembic current` — `20260829_0001 (head)`.
- `alembic check` — `No new upgrade operations detected`.

Один параллельный непривилегированный `alembic check` и первые прямые CLI preflight были
заблокированы sandbox с `Operation not permitted` на local port. Разрешённые read-only
повторные запуски завершились успешно; это ограничение среды чата, а не продукта.

### Реальная приёмочная проверка на рабочей базе

- `market-data validate` для всех 12 symbols — exit `0`:
  `rows=78852`, `gaps=0`, `errors=0`; у каждого symbol `6571` свеча, диапазон
  `2023-08-30T00:00:00Z` — `2026-08-29T00:00:00Z`.
- IS для каждого symbol: `4944` строки, диапазон `2023-08-30T00:00:00Z` —
  `2025-11-30T20:00:00Z`; общий IS row count `59328`.
- Sealed OOS для каждого symbol: `1627` строк, диапазон `2025-12-01T00:00:00Z` —
  `2026-08-29T00:00:00Z`; общий OOS row count `19524`. Performance этого периода не
  вычислялась и не раскрывалась.
- Technical counters на symbol: `warmup_rows=540`, `horizon_excluded_rows=84`,
  `eligible_signal_rows=4320`.
- Два последовательных запуска полного universe дали одинаковые counts и byte-identical
  файлы.
- Manifest содержит fixed cutoff, точный config snapshot, IS/OOS ranges/counts и sealed
  warning; поиск MFE/MAE/barrier/return outcomes в manifest не дал совпадений.

SHA-256 обоих финальных запусков:

| Файл | SHA-256 |
|---|---|
| `long_events.csv` | `494755a8285bb76d1435097b8407b44d6460bf267499cf1a1b6b0d6123ce13a2` |
| `short_events.csv` | `2bd5a340db6c8affe1bc14cb50cbde32929ddf57355974b60dfe7a9313683793` |
| `rejections.csv` | `e1fb2af9750d4ad918c9ac1e09693e333320acfb48b305951d38eba53d582b8b` |
| `summary.json` | `14d3f93d0604ebd04f0bfa5045f991370af1f13f4d8c3e16a5ef9877e5ef0812` |
| `manifest.json` | `2733f2c4f6325ce2fca164e7fed9b16477f8dff20b7661cd5da0bb67a30ecb84` |

Полный content snapshot рабочей БД до и после validator, двух study и ручной проверки
совпал:

- before: `instruments=12`, `candles=78852`, instrument digest
  `49a415bc715676de83292c09097a9db1`, candle digest
  `05875ab8afd8e1f2f08618bbbcd6f6c1`;
- after: те же counts и оба digest.

### Ручная сверка с исходными свечами

- Принятый Long `ADAUSDT` на `2024-02-26T12:00:00Z`: entry/close `0.6065` строго выше
  максимума предыдущих 20 high `0.6017`; swing low `0.5809` на
  `2024-02-25T16:00:00Z` строго ниже четырёх соседних low
  `0.5877/0.5832/0.5871/0.5816`; 540-bar high `0.6819`. Прямой расчёт
  `0.5809 - 0.25 × ATR` совпал с CSV stop `0.5774828732556695840807507823`.
- Принятый Short `ADAUSDT` на `2024-02-07T04:00:00Z`: entry/close `0.4832` строго ниже
  минимума предыдущих 20 low `0.4868`; swing high `0.5039` на
  `2024-02-06T20:00:00Z` строго выше четырёх соседних high
  `0.4974/0.5027/0.5010/0.4913`; 540-bar low `0.3392`. Прямой расчёт
  `0.5039 + 0.25 × ATR` совпал с CSV stop `0.5060500642241127805671429465`.

## Компактный IS-результат baseline

Reason counts ниже могут суммироваться выше числа rejected events, потому что один breakout
сохраняет все применимые причины. Эти числа не использовались для изменения параметров.

| Направление | Candidates | Accepted | Rejected | Median MFE_R | Median MAE_R | +1R first | -1R first |
|---|---:|---:|---:|---:|---:|---:|---:|
| Long | 2850 | 148 | 2702 | 2.0603 | 2.1081 | 69 (46.62%) | 78 (52.70%) |
| Short | 1983 | 136 | 1847 | 1.6546 | 2.0780 | 72 (52.94%) | 63 (46.32%) |

- Long rejections: `STOP_TOO_FAR=2040`, `OVEREXTENDED=1656`, `TREND_FILTER=1289`,
  `INSUFFICIENT_EXPECTED_ROOM=444`, `STOP_TOO_CLOSE=14`.
- Short rejections: `STOP_TOO_FAR=1344`, `OVEREXTENDED=997`, `TREND_FILTER=904`,
  `INSUFFICIENT_EXPECTED_ROOM=213`, `STOP_TOO_CLOSE=4`.
- Long `+2R/-1R`: target first `45 (30.41%)`, stop first `98 (66.22%)`, neither `5`.
- Short `+2R/-1R`: target first `50 (36.76%)`, stop first `82 (60.29%)`, neither `4`.
- Реальных `AMBIGUOUS` events в этом IS наборе не встретилось; поведение same-candle
  `AMBIGUOUS` покрыто отдельными unit-тестами Long/Short barrier logic.

| Direction / horizon | Mean R | Median R | Positive share |
|---|---:|---:|---:|
| Long / 1 day (6 bars) | 0.0378 | -0.0117 | 49.32% |
| Long / 3 days (18 bars) | 0.0329 | -0.3482 | 38.51% |
| Long / 7 days (42 bars) | 0.5208 | -0.1666 | 46.62% |
| Long / 14 days (84 bars) | 0.9921 | -0.0339 | 49.32% |
| Short / 1 day (6 bars) | 0.0050 | -0.0074 | 50.00% |
| Short / 3 days (18 bars) | 0.0920 | 0.0631 | 51.47% |
| Short / 7 days (42 bars) | -0.1020 | -0.2323 | 42.65% |
| Short / 14 days (84 bars) | -0.2151 | -0.2752 | 44.85% |

Это event study без costs/execution/position lifecycle, поэтому он не является оценкой PnL
или достаточным основанием для реальной торговли. Слабые/неоднозначные части результата не
исправлялись подбором параметров.

## Пункты Этапа 1 — кандидаты на приёмку

Разработческий чат не изменял `plan.md`. После архитектурной проверки кандидатами на `[x]`
считаются все пункты Этапа 1:

- формально определить breakout без использования будущих данных;
- добавить простой trend filter с параметрами в конфигурации;
- реализовать Long и Short симметрично, сохраняя результаты раздельно;
- реализовать структурный SL с ATR-буфером как настраиваемую гипотезу;
- отклонять сделки с неразумным расстоянием до SL;
- рассчитывать размер позиции из фиксированного риска и расстояния до SL;
- добавить минимальный фильтр overextension;
- проверять запас до сильного исторического уровня строго больше `1R` без будущих данных;
- для каждого принятого сигнала считать MFE и MAE;
- определять, что произошло раньше: `+1R` или `-1R`;
- фиксировать достижение `+2R` и результаты через 1/3/7/14 дней;
- создать понятный отчёт отдельно для Long и Short;
- зарезервировать последний календарный фрагмент истории как sealed out-of-sample.

Общий критерий выхода Этапа 1 также является кандидатом: сигналы/причины воспроизводимы,
causal invariants и symmetry доказаны тестами, event study достаточен для отдельного решения
о переходе к симулятору, а Stage 0 regression не сломан.

## Известные ограничения, долг и незавершённая работа

- Baseline остаётся гипотезой `H-005`; техническое завершение Этапа 1 не означает, что
  стратегия доказала торговую эффективность.
- OOS performance намеренно не открывалась. Её нельзя смотреть до отдельного решения и
  корректного Этапа 2.
- Комиссии, slippage, funding, фактическая цена исполнения, SL execution, trailing,
  equity curve, drawdown, leverage/margin/liquidation, одновременные позиции и portfolio
  limits отсутствуют согласно границам этапа.
- Research results не сохраняются в PostgreSQL; generated `artifacts/stage1` остаются
  untracked рабочими артефактами.
- Данные актуальны до последней закрытой свечи `2026-08-29T00:00:00Z`; scheduler намеренно
  отсутствует.
- Незавершённой функциональной работы внутри `instructions.md` не известно.

## Отклонения от instructions.md

Функциональных отклонений и расширения scope нет. Market Data schema/migration/sync/validator
не переделывались; новых зависимостей, таблиц, сетевых research-вызовов, backtest, ML,
торгового API или функций следующих этапов не добавлено. `plan.md` не изменён.

## Вопросы и решения для архитектурного рассмотрения

Новых продуктовых, архитектурных или risk-решений не принималось. Реализация следует
`D-031`–`D-033` и `H-005`. После технической приёмки требуется отдельное решение пользователя:
достаточен ли честно зафиксированный IS event-study результат для перехода к Этапу 2. Этот
разработческий чат такого решения не принимает.

## Итоговый git status

Pre-existing и сохранённый без правок разработческого чата:

- `M instructions.md`.

Изменены разработческим чатом:

- `M README.md`;
- `M config/strategy.toml`;
- `M src/trading_strategy/cli.py`;
- `M src/trading_strategy/strategy_config.py`;
- `M summary.md`;
- `M tests/test_cli.py`;
- `M tests/test_market_data_postgres.py`;
- `M tests/test_strategy_config.py`.

Добавлены разработческим чатом:

- `?? artifacts/` (пять файлов `artifacts/stage1`);
- `?? src/trading_strategy/research/`;
- `?? tests/test_breakout_study.py`;
- `?? tests/test_event_study.py`;
- `?? tests/test_research_indicators.py`;
- `?? tests/test_research_reports.py`.

`plan.md` не изменён. Commit, push, staging, reset, checkout, clean и удаление рабочей БД или
Docker volume не выполнялись.

## Рекомендуемый следующий шаг

Архитектурному чату проверить код, tests, README, реальные артефакты, checksum и causal/OOS
инварианты; затем отметить кандидаты и общий критерий выхода Этапа 1 в `plan.md`. После
приёмки пользователю отдельно решить, переходить ли к проектированию Этапа 2 без раскрытия
зарезервированного OOS раньше установленного процесса.
