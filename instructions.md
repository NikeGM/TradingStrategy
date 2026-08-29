# Задание для разработческого чата: Этап 2, Phase B

## Статус и цель

Phase A Этапа 2 принята по независимой архитектурной проверке. Отсутствие нового
`summary.md` предыдущего разработческого чата отдельно разрешено пользователем и
зафиксировано в `D-039`; старый `summary.md` не является описанием текущего состояния.

Завершить оставшуюся часть `Этапа 2 — симулятор сделки`: заморозить единственную выбранную
модель, реализовать защищённый однократный запуск на заранее отложенном OOS, выполнить этот
запуск ровно один раз и сформировать достаточный для решения о paper operation отчёт.

Разрешённая frozen model согласно `D-040`:

- setup: принятый Stage 1 breakout без изменений;
- direction: только `Short`;
- trailing activation: `+1.5R`;
- trailing distance: только `3 × ATR[t]`;
- taker fee: `0.00055` на каждый fill;
- adverse slippage: `0.0005` на каждый fill;
- entry, structural SL, fixed risk, breakeven и conservative OHLC order: без изменений;
- OOS: `[2025-12-01T00:00:00Z, 2026-08-29T04:00:00Z)`.

Long и Short `2/2.5 × ATR[t]` в OOS не рассчитывать даже для сравнения. Пользователь уже
разрешил единственный OOS-запуск этой frozen model. До успешной атомарной публикации полного
канонического набора неудачный технический запуск можно безопасно повторить; после публикации
повтор запрещён.

## 1. Сохранить принятую Phase A

Перед изменениями проверить текущие канонические SHA-256.

Frozen baseline inputs до Phase B:

| Файл | SHA-256 |
|---|---|
| `config/strategy.toml` | `b4f7bf7796f961580ae2cc2dd14887d8e37153aeaceeabb0289ee2b6edfc9d40` |
| `src/trading_strategy/research/domain.py` | `0027c33e75dda16167a90914430f9da06ce0fe864acfc5e9acc90317ec002b50` |
| `src/trading_strategy/research/indicators.py` | `e401d488f6ddd397adebaa9746bce08cd0ecfbdf8222ed0613db59da58cc9437` |
| `src/trading_strategy/research/loader.py` | `7e9009dd473d2e03ae9317e747ddaea6c4d4ac9559988a999b8f6dd5b79c01fa` |
| `src/trading_strategy/research/study.py` | `594932eac3470a2ceed236c7a24b8c018a9e54d1da5c2d168630c300f6cb5226` |
| `src/trading_strategy/research/simulation.py` | `d7bbf3bc91a9b2d249b345fbb48c7102a6e412998f720d75aa7e1f6072c5d2f4` |
| `src/trading_strategy/strategy_config.py` | `695b358895a2b516d8029193b4fabfe65e2d4b34761e57054f98442f7df7d71d` |

Stage 1 canonical hashes должны остаться равны принятым `D-034` значениям. Phase A:

| Файл | SHA-256 |
|---|---|
| `artifacts/stage2/is/comparison.json` | `85d84ecfa17b3a0dea1825f1689d3ef7573bdab04343a5e671340cf313275434` |
| `artifacts/stage2/is/curves.csv` | `48231c46b76ed2efcdb553c74a44038553e1044143f04da8fd974a2eed2d33fd` |
| `artifacts/stage2/is/manifest.json` | `5b971230c444de18da24e5d463dd1f1f227366e05eff979b0719c4dc245f7e58` |
| `artifacts/stage2/is/trades_long_2.csv` | `912ff7f0984c727c0c8ffb64c4d9604a39c99a995e8d9d0b3f750b81b1e394ea` |
| `artifacts/stage2/is/trades_long_2_5.csv` | `e159b74fd6669ae90615909e793185307d5dc875611a705fc4096c27b44a8506` |
| `artifacts/stage2/is/trades_long_3.csv` | `6b5057097649e30d649966dc2397f06191d43dc7577a0f00b49c85d5289a0fb8` |
| `artifacts/stage2/is/trades_short_2.csv` | `7a1319b7830c1142fff1cdaeb40e1b167d210c15ffc5d55f7ae030d63b926ece` |
| `artifacts/stage2/is/trades_short_2_5.csv` | `61303c8931f98b5e5846e457af9ceeea7ef6df05ba8280a81534c1a2779863c6` |
| `artifacts/stage2/is/trades_short_3.csv` | `72bf0157e95b28660c284ab38b269c92b25c1cf005c6bd33985fd86e7bc0870d` |

Предпочтительно добавить OOS orchestration/reporting отдельными модулями. Допустим только
минимальный refactor detector/simulator API, если без него нельзя причинно сканировать OOS
и передать accepted candidate в существующий lifecycle. Такой refactor не может менять
правила или Phase A output и обязан сохранить все перечисленные artifact hashes.

## 2. Frozen selection

До реального OOS-расчёта создать детерминированный
`artifacts/stage2/frozen_selection.json`. Он должен содержать:

- schema version и дату решения `2026-08-30` без wall-clock timestamp;
- точные границы OOS;
- только `SHORT`, multiplier `3` и все параметры исполнения;
- обоснование выбора только по IS realized metrics;
- список отключённых направлений/вариантов;
- Git base commit Phase A;
- SHA-256 config, model-critical source files, Stage 1 и Phase A artifacts;
- ожидаемые OOS counts/ranges из принятого sealed manifest;
- предупреждения об independent events, funding exclusion и отсутствии portfolio simulation;
- статус `AUTHORIZED_NOT_RUN`.

Selection не должна содержать OOS signals или performance. После её создания и успешной
проверки hashes запрещено менять model-critical source/config. OOS-результат сохраняет точную
копию selection со статусом `CONSUMED` и checksum исходного selection.

## 3. Причинный OOS scan

Для расчёта индикаторов разрешено использовать исторические свечи до cutoff как warm-up.
Сигнал OOS обязан иметь `signal_time >= 2025-12-01T00:00:00Z` и
`signal_time < 2026-08-29T04:00:00Z`. На свече `t` доступны только данные не позднее `t`.

- Сканировать только Short по неизменным Stage 1 rules.
- Accepted/rejected evaluation не должна требовать будущего 84-bar event-study horizon.
- Вход остаётся на следующей непрерывной OOS-свече; сигнал без разрешённой `t+1` считается
  отдельным technical exclusion, а не сделкой и не rejection стратегии.
- Lifecycle использует только свечи с `open_time < OOS end exclusive`.
- Открытая на конце позиция получает отдельную boundary mark по последнему OOS close.
- `POSITION_REVIEW_DUE` не закрывает сделку.
- Нельзя использовать Stage 1 event metrics как OOS-метрики и нельзя запускать альтернативные
  направления/multipliers скрыто.

Сделать новый public API scan минимальным и переиспользовать существующую candidate
evaluation; не копировать формулы detector, structural SL, costs или trailing.

## 4. Единственная команда и защита от повторного запуска

Добавить отдельную явную CLI-команду, например:

```shell
trading-strategy research simulate-breakout-oos \
  --selection artifacts/stage2/frozen_selection.json \
  --output-dir artifacts/stage2/oos
```

До чтения performance команда обязана проверить schema selection, exact direction/
multiplier/window, все frozen hashes, точные DB ranges/counts, отсутствие существующего
успешного canonical OOS manifest и отсутствие model changes. Любое расхождение — exit `1`
без частичного output.

Не добавлять `--force`, выбор direction, multiplier, dates или parameter overrides. После
успешной публикации `artifacts/stage2/oos/manifest.json` повтор команды должен завершаться
ошибкой до расчёта. Unit/integration tests используют только synthetic data и временные
каталоги; они не должны обращаться к performance рабочей OOS.

## 5. OOS-артефакты

Атомарно опубликовать в `artifacts/stage2/oos` как минимум:

- `trades_short_3.csv` — все accepted signals с полным журналом lifecycle;
- `rejections_short.csv` — стабильные candidate rejection counts/details либо отдельный
  детерминированный файл counts, если подробности избыточны;
- `curve.csv` — independent-event realized curve и отдельный boundary snapshot;
- `result.json` — after-costs metrics и предварительно определённый verdict;
- `manifest.json` — exact data ranges/counts/digest, hashes, selection checksum, ограничения,
  `partition=OUT_OF_SAMPLE`, `run_status=CONSUMED`;
- `frozen_selection.json` — точная consumed-копия выбора.

Не создавать comparison grid. Все JSON/CSV детерминированы, без абсолютных путей и текущего
времени. Публикация полного набора атомарная. До публикации считать результат техническим
пробным запуском; после неё не повторять и не перезаписывать.

Realized и boundary-marked значения не смешивать. Отчёт должен показывать accepted/opened,
gap skips, closed initial/trailing, boundary open, fees, slippage estimate, gross/net PnL,
mean/median realized `R`, win rate, profit factor, final realized/marked equity и drawdown.

## 6. Предварительно заданный verdict

Реализовать буквально `D-041`:

- `SUPPORTS_PAPER`, только если opened trades `>= 20`, final after-costs net с отдельными
  boundary marks `> 0`, closed-trade profit factor `> 1`, mean closed-trade realized `R > 0`
  и max marked cohort drawdown `< 0.15`;
- `INCONCLUSIVE`, если opened trades `< 20`;
- `DOES_NOT_SUPPORT_PAPER`, если сделок достаточно, но хотя бы один критерий не выполнен;
- `INVALID`, если нарушена методика, hashes, data boundary или полнота артефактов.

Boundary marks не считать realized и не включать в closed-trade profit factor/mean `R`.
Результат не исправлять изменением модели. Даже `SUPPORTS_PAPER` разрешает только следующий
paper-operation этап без реальной или автоматической торговли.

## 7. Тесты до реального запуска

До раскрытия рабочей OOS добавить synthetic unit/integration tests без сети:

- IS warm-up допустим, но OOS signal не использует future candles;
- сканируется только frozen Short/3 variant;
- last signal без next bar исключается технически;
- OOS lifecycle не выходит за fixed end exclusive;
- boundary mark отделён от realized;
- alternate direction/multiplier/date/config/hash отклоняются;
- existing successful manifest блокирует повтор до расчёта;
- failed/partial publication не расходует запуск и допускает безопасный retry;
- verdict покрыт на границах `20`, `0`, `1` и `0.15`;
- atomic reports и stable SHA на synthetic fixture;
- Phase A reports остаются byte-identical;
- PostgreSQL integration использует отдельную test database и доказывает read-only;
- standard suite не читает performance рабочей OOS и не обращается к Bybit.

Запустить полный pytest, Ruff, compileall, pip check, `git diff --check`, Docker Compose config,
Alembic current/check и regression hashes. Только после успешных проверок формировать frozen
selection и переходить к единственному реальному OOS-запуску.

## 8. Реальный OOS-запуск

На рабочей PostgreSQL `localhost:5433`:

1. Не выполнять `market-data sync` и не менять данные.
2. Проверить exact range: по `1627` OOS candles на каждый из `12` symbols,
   `2025-12-01T00:00:00Z` — `2026-08-29T00:00:00Z`.
3. Снять counts/content digest `instruments` и `candles` до запуска.
4. Проверить frozen selection и hashes.
5. Выполнить canonical OOS command ровно один раз.
6. Не выполнять второй запуск для проверки детерминированности: она доказывается synthetic
   tests; canonical guard должен вместо этого отклонить повтор до calculation.
7. Вручную пересчитать минимум одну закрытую Short-сделку и одну boundary-open, если она есть.
8. Проверить отсутствие Long/alternate multiplier и свечей вне fixed window.
9. Повторить DB counts/content digest и подтвердить отсутствие изменений.
10. Зафиксировать фактический verdict без изменения параметров.

Если до атомарной публикации произошёл технический сбой, описать его и безопасно повторить
тот же frozen run. Если после публикации обнаружен методический дефект, пометить результат
`INVALID`, не менять модель и не запускать OOS повторно.

## 9. Документация и завершение

Обновить README: frozen model, fixed OOS window, one-time guard, causal warm-up, отдельные
realized/boundary metrics, verdict criteria и ограничения. Не объявлять прибыльность или
готовность к live trading.

В конце полностью перезаписать `summary.md` по `AGENTS.md`. Указать все проверки, frozen
hashes, OOS artifact SHA-256, counts, компактные метрики, verdict, ручную сверку, неизменность
БД и кандидата на последний checkbox/критерий выхода Этапа 2. После этого остановиться.

Не изменять `plan.md`, `docs/decisions.md` или `docs/architecture.md`. Не выполнять commit,
push, sync, Telegram/paper implementation или работу следующих этапов.

## Критерии готовности Этапа 2

- Frozen selection создана до performance и соответствует `D-040`.
- Phase A/Stage 1 artifacts и правила не изменились.
- OOS scan причинный, использует только Short/3 и fixed window.
- Canonical OOS опубликован один раз; повтор блокируется.
- Результаты воспроизводимы на synthetic fixtures и read-only для PostgreSQL.
- Realized/boundary metrics разделены, costs включены, cohort curve честно названа.
- Verdict вычислен строго по `D-041` и не повлиял на модель.
- Документация и `summary.md` полны.

Выполнение критериев завершает Этап 2 технически. Переход к Этапу 3 производится только после
архитектурной приёмки и отдельного решения пользователя по фактическому OOS verdict.
