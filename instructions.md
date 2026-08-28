# Задание для разработческого чата: шаг 0.3

## Цель

Реализовать только шаг `0.3 — сохранение, валидация и CLI` из `plan.md`.

Нужно соединить уже готовые Bybit/domain и PostgreSQL слои: последовательно синхронизировать static universe, идемпотентно сохранять закрытые `4H` свечи, выполнять инкрементальную дозагрузку и проверять качество сохранённого набора отдельной CLI-командой.

После реализации выполнить реальную первоначальную синхронизацию 12 инструментов примерно за три года, повторный инкрементальный запуск и полную валидацию локальной БД.

Setup, индикаторы, backtest и торговая логика по-прежнему не входят в работу.

## Обязательный контекст

Перед изменениями полностью прочитать:

1. `AGENTS.md`;
2. `docs/decisions.md`;
3. `docs/architecture.md`;
4. `plan.md`;
5. этот файл;
6. `summary.md`.

Сначала проверить `git status` и сохранить существующие изменения. Не изменять отметки в `plan.md`. Не выполнять commit или push без отдельного указания пользователя.

## Принятые границы

- Использовать существующие PostgreSQL, SQLAlchemy models, Alembic migration, TOML config, domain dataclasses и `BybitPublicClient`.
- Реализация остаётся синхронной и последовательной.
- Database transaction охватывает сохранение одного symbol, но не сетевую загрузку.
- Ошибка одного symbol не откатывает успешно сохранённые другие symbol.
- Повтор одинаковых данных не создаёт дубликаты и не изменяет строки без необходимости.
- Новая миграция и новые таблицы на этом шаге не нужны.
- Все операции записи должны быть additive/upsert; нельзя удалять, truncate или пересоздавать рабочие данные.
- Standard test suite не использует интернет.

## 1. Database engine и sessions

Добавить минимальный infrastructure-модуль для создания SQLAlchemy engine и session factory из существующего `DatabaseSettings`.

Требования:

- URL берётся только из `DATABASE_URL`;
- engine/session не создаются при импорте модуля;
- lifecycle engine контролируется вызывающим кодом;
- session всегда закрывается;
- commit/rollback происходит на явной границе transaction;
- connection errors преобразуются в понятную application/CLI ошибку без печати пароля.

Не добавлять dependency-injection framework и глобальный mutable session.

## 2. Repositories

Реализовать repositories, которые принимают доменные `InstrumentInfo` и `MarketCandle`, но не JSON Bybit.

### Instrument repository

Идентичность:

`(exchange='bybit', category='linear', symbol)`.

Операции:

- найти инструмент по identity;
- получить его `id`;
- upsert metadata из `InstrumentInfo`;
- получить время последней свечи для symbol/timeframe.

Upsert:

- insert нового инструмента;
- при конфликте обновлять `base_asset`, `quote_asset`, `enabled=true` и `updated_at` только если значения действительно отличаются;
- сохранять первоначальный `created_at`;
- не отключать и не удалять инструменты, отсутствующие в текущем запуске.

### Candle repository

Идентичность:

`(instrument_id, timeframe, open_time)`.

Требования:

- принимать только свечи одного symbol/timeframe за вызов;
- сохранять батчами разумного размера, без insert по одной строке;
- использовать PostgreSQL `INSERT ... ON CONFLICT`;
- при конфликте обновлять OHLCV, turnover и `ingested_at` только если хотя бы одно нормализованное значение отличается;
- сравнивать nullable turnover через корректную null-safe семантику;
- одинаковый повторный батч не должен менять строки;
- возвращать статистику как минимум `received`, `written`, `unchanged`;
- не использовать PostgreSQL internal columns для определения insert/update;
- не принимать незакрытые свечи как валидные только на доверии вызывающему коду: service обязан повторно проверить закрытость перед repository.

Отдельные `inserted` и `updated` counts не обязательны. `written` может объединять новые и действительно изменённые строки.

## 3. Market Data sync service

Создать application service, не содержащий HTTP JSON parsing и SQL statements.

Для каждого configured symbol последовательно:

1. Получить и проверить `InstrumentInfo` через существующий Bybit client.
2. Определить диапазон синхронизации.
3. Получить закрытые свечи через `get_candles`.
4. Проверить соответствие symbol/timeframe и закрытость относительно injected UTC clock.
5. Открыть отдельную DB transaction.
6. Upsert инструмента и свечей.
7. Commit только этого symbol.
8. Сформировать результат symbol: диапазон, fetched/received/written/unchanged, статус или безопасная ошибка.

Если symbol завершился ошибкой:

- rollback его DB transaction;
- продолжить остальные configured symbols;
- общий результат запуска считается неуспешным;
- частичный результат нельзя выдавать как полный успех.

### Диапазон первой загрузки

Если свечей для symbol/timeframe ещё нет:

- `end = injected UTC now`;
- `start = end - 365 × history_years days`;
- фактический `start = max(start, instrument.launch_time)`.

### Инкрементальная загрузка

Если история существует:

- `start = latest stored open_time`, то есть overlap в одну последнюю свечу;
- `end = injected UTC now`.

Не использовать отдельную checkpoint-таблицу. Не запускать загрузку при импорте модуля.

### Защитные проверки service

Перед записью отклонить symbol, если:

- Bybit вернул свечу другого symbol/timeframe;
- timestamps не UTC или не возрастают после нормализации;
- есть дубликаты open_time в result;
- присутствует свеча, для которой `open_time + 4H > now`;
- candle выходит за запрошенный `[start, end)`.

Существующие domain invariants OHLCV должны оставаться активными.

## 4. Validator сохранённых данных

Создать независимый validator, читающий PostgreSQL и возвращающий структурированный отчёт, а не печатающий напрямую.

Для всего configured universe или одного выбранного symbol проверить:

- instrument существует, enabled и имеет `exchange=bybit`, `category=linear`;
- instrument metadata соответствует configured symbol и `USDT` quote;
- существует хотя бы одна `4H` свеча;
- нет строк другого timeframe в проверяемой выборке;
- нет дубликатов identity;
- open_time timezone-aware при чтении и лежит на UTC `4H` grid: часы `00/04/08/12/16/20`, минуты/секунды/microseconds равны нулю;
- каждая свеча закрыта относительно injected UTC now;
- OHLC положительны, high/low согласованы, volume/turnover неотрицательны;
- последовательные open_time отличаются ровно на четыре часа;
- данные отсортированы для анализа по возрастанию времени.

Для каждого symbol отчёт должен содержать минимум:

- row count;
- min/max open_time;
- количество gaps;
- количество validation errors;
- первые несколько безопасных примеров ошибок без бесконечного вывода.

DB constraints не заменяют validator: он должен явно обнаруживать проблему и возвращать общий invalid status. Validator ничего не исправляет и не удаляет.

## 5. CLI

Добавить один console entry point и поддержку запуска через `python -m trading_strategy`.

Минимальные команды:

### `market-data sync`

- по умолчанию обрабатывает весь configured universe;
- optional `--symbol SYMBOL` обрабатывает один symbol, только если он присутствует в config;
- optional `--config PATH` выбирает TOML;
- показывает краткий итог по каждому symbol и общий итог;
- exit `0`, только если все выбранные symbol успешны;
- exit `1` при operational/data error;
- не выводит traceback в обычном ожидаемом отказе;
- не выводит DB password.

### `market-data validate`

- по умолчанию проверяет весь configured universe;
- поддерживает те же `--symbol` и `--config`;
- печатает row count, min/max, gaps/errors по symbol;
- exit `0`, только если все выбранные данные валидны;
- exit `1` при invalid data или operational error.

Argparse usage error может использовать стандартный exit `2`.

Не добавлять interactive prompts, scheduler, progress UI или web server.

## 6. Наблюдаемость

Использовать стандартный logging.

- INFO: начало/конец symbol, диапазон, число fetched/written/unchanged.
- WARNING/ERROR: безопасная причина отказа symbol.
- Не логировать каждую свечу.
- Не логировать `DATABASE_URL`, password, API response целиком.
- Итог CLI должен оставаться читаемым при 12 инструментах.

## 7. Тесты

### Unit tests без сети и PostgreSQL

С fake client/repository/session abstractions покрыть:

- initial range и ограничение launch time;
- incremental range с overlap одной свечи;
- последовательную обработку configured universe;
- один symbol failure не останавливает остальные;
- общий unsuccessful status при частичном сбое;
- rollback/commit boundary на symbol;
- защиту от unclosed/out-of-range/duplicate/wrong-symbol candles;
- CLI selection и exit codes;
- validator report formatting без SQL-зависимости, если форматирование вынесено отдельно.

### PostgreSQL integration tests

В отдельной временной test database покрыть:

- instrument insert и metadata update;
- сохранение candle batch;
- identical replay: `written=0`, строки не меняются;
- изменённая историческая свеча обновляется ровно один раз;
- nullable turnover сравнивается корректно;
- repeated sync не создаёт дубликаты;
- latest open_time;
- transaction rollback одного symbol;
- validator обнаруживает gap, grid/closedness и invalid universe state;
- валидный последовательный набор проходит validator.

Standard `pytest` не обращается к Bybit. Существующие тесты шагов 0.1/0.2 должны продолжить проходить.

## 8. Реальная приёмочная проверка

После unit/integration тестов:

1. Убедиться, что PostgreSQL healthy и migration head применён.
2. Запустить `market-data sync` для всего universe с реальным public Bybit API.
3. Запустить `market-data validate` для всего universe.
4. Зафиксировать row count и min/max open_time для каждого symbol.
5. Повторно запустить `market-data sync`.
6. Подтвердить отсутствие дубликатов и минимальную инкрементальную загрузку с overlap.
7. Снова выполнить validate.

Рабочую базу и named volume после проверки не удалять. Если один symbol объективно не даёт требуемую историю или API недоступен, не ослаблять validator молча — записать точный блокер в `summary.md`.

## 9. Документация

Обновить README:

- архитектурный путь `Bybit → domain → service → repository → PostgreSQL`;
- команды sync/validate;
- initial и incremental range rules;
- transaction per symbol;
- идемпотентный upsert;
- значения exit codes;
- использование порта `5433`, если локальный `5432` занят;
- предупреждение о сохранении named volume;
- отсутствие торгового API и торговой логики.

## Что не делать

- Не изменять существующую migration и схему таблиц без архитектурного блокера.
- Не добавлять новые таблицы «на будущее».
- Не удалять, truncate или пересоздавать рабочие market data.
- Не добавлять async, concurrency, queue, scheduler или cache.
- Не добавлять WebSocket, funding или Open Interest.
- Не реализовывать setup, индикаторы, scoring, SL, backtest, Telegram или ML.
- Не выбирать universe автоматически.
- Не изменять `plan.md` и не объявлять шаг завершённым самостоятельно.

## Критерии приёмки

- Полный configured universe синхронизируется последовательным запуском.
- Повторный запуск идемпотентен и не создаёт дубликаты.
- Изменённая историческая свеча может быть безопасно обновлена.
- Ошибка одного symbol изолирована transaction и отражается в общем exit code.
- Validator обнаруживает gaps, незакрытые/невыравненные/некорректные данные.
- CLI `sync` и `validate` имеют стабильные exit codes и безопасный вывод.
- Все unit/integration/static проверки проходят.
- Реальная БД содержит валидные закрытые `4H` данные по всем 12 configured symbols.
- Повторная реальная sync/validate проверка успешна.
- README обновлён.
- `summary.md` полностью перезаписан по формату `AGENTS.md`.

## Перед завершением

Разработческий чат должен:

1. показать итоговый `git status`;
2. перечислить реально выполненные проверки и их результаты;
3. привести компактную таблицу row count/min/max по 12 symbols;
4. полностью перезаписать `summary.md`;
5. перечислить пункты шага 0.3, которые считает кандидатами на выполнение;
6. не изменять отметки в `plan.md`;
7. не выполнять commit или push без отдельного указания пользователя.
