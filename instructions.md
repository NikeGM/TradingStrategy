# Задание для разработческого чата: Этап 2

## Цель этапа

Реализовать `Этап 2 — симулятор сделки` из `plan.md`: превратить принятые IS breakout-events Этапа 1 в детерминированные независимые виртуальные сделки с next-bar-open entry, первоначальным SL, комиссиями, slippage и тремя простыми вариантами fixed-ATR trailing.

Этап 1 принят. Его baseline, Long/Short-разделение и канонические артефакты нельзя менять задним числом. Период начиная с `2025-12-01T00:00:00Z` остаётся sealed OOS.

Этап 2 имеет две фазы внутри одной stage-инструкции:

1. `Phase A — IS simulation and selection evidence`: реализовать simulator и сравнить варианты только на IS.
2. `Phase B — one-time OOS`: после отдельного прямого подтверждения пользователя зафиксировать выбранную модель и ровно один раз раскрыть OOS.

Текущее задание разрешает выполнить только Phase A. После полного IS-отчёта разработческий чат обязан остановиться, перезаписать `summary.md` и запросить выбор/подтверждение пользователя. Реальный OOS запуск, OOS-signals и OOS-performance до этого запрещены. Это осознанный gate `D-037`, а не незавершённость разработчика.

## Принятые границы

- Использовать только принятые Stage 1 breakout rules и сохранённые закрытые `4H` candles.
- Не менять параметры setup, фильтры, structural SL или Stage 1 reports.
- Long и Short симулировать и оценивать раздельно; combined-метрики являются дополнительными.
- Каждый принятый signal — независимый research event. Пересечения, доступный капитал, margin и максимум позиций пока не ограничивают входы.
- Все деньги, цены, fees, slippage, quantity, PnL и `R` рассчитывать детерминированно через `Decimal`, без binary float.
- Research path остаётся read-only для PostgreSQL и не обращается к Bybit.
- Новые таблицы, миграции и runtime-зависимости не нужны.
- Funding не учитывать: необходимые исторические данные появятся на более позднем этапе. Ограничение должно быть заметно в каждом отчёте.
- Simulator не является разрешением на реальную торговлю.

## 1. Версионируемая конфигурация Phase A

Добавить отдельную секцию без изменения `[research.breakout]`:

```toml
[research.simulation]
taker_fee_rate = "0.00055"
slippage_rate = "0.0005"
trailing_activation_r = "1.5"
trailing_atr_multipliers = ["2", "2.5", "3"]
position_review_bars = 84
```

Требования к loader:

- все дробные значения — quoted finite nonnegative/positive `Decimal` по смыслу;
- activation и trailing multipliers строго положительны;
- multipliers уникальны и строго возрастают;
- `position_review_bars` — положительный integer и в baseline равен `84`;
- неизвестные поля отклоняются;
- CLI не принимает overrides этих параметров.

`0.055%` — baseline taker fee для non-VIP Bybit perpetual/futures на дату решения. Фактический account/region rate может отличаться, поэтому README должен требовать сверку `My Fee Rate` перед paper/live. `0.05%` slippage на fill — исследовательская гипотеза, а не измеренное значение. Не подбирать fees/slippage по результатам.

## 2. Повторное использование Stage 1

Не копировать detector и risk rules. Получать accepted IS candidates через существующий причинный `BreakoutStudy` или аккуратно выделенный общий API так, чтобы:

- канонические Stage 1 SHA-256 и counts не изменились;
- signal, structural SL и `ATR[t]` были теми же;
- rejected candidates в simulator не попадали;
- OOS candles не влияли на IS signals или results;
- для simulation path после сигнала были доступны все IS candles до cutoff, а не только первые `84` bars event study.

Если для этого требуется небольшой refactor Stage 1, сохранить полную обратную совместимость и доказать тестами byte-identical Stage 1 reports.

## 3. Entry и initial risk

Signal формируется на close свечи `t`. Виртуальный вход выполняется на open следующей непрерывной свечи `t+1`.

Adverse entry fill:

- Long: `entry_fill = next_open × (1 + slippage_rate)`;
- Short: `entry_fill = next_open × (1 - slippage_rate)`.

Structural SL остаётся уровнем, рассчитанным Stage 1 на `t`; не перестраивать swing и не передвигать SL из-за gap.

До открытия:

- Long next open или adverse fill на/ниже SL → `GAP_THROUGH_STOP`, сделка не открывается;
- Short next open или adverse fill на/выше SL → `GAP_THROUGH_STOP`;
- отсутствующая/непрерывно недоступная next candle → явная data error, не сделка.

Для открытой сделки:

```text
risk_usdt = capital_usdt × risk_per_trade = 25.3125
initial_risk_per_unit = abs(entry_fill - structural_stop)
quantity = risk_usdt / initial_risk_per_unit
entry_notional = quantity × entry_fill
entry_fee = entry_notional × taker_fee_rate
```

Не округлять quantity по lot size и не выбирать leverage. Gross loss при normal fill structural SL до расходов равен `25.3125 USDT`; net realized loss после slippage/fees может быть хуже и должен быть честно отражён.

## 4. Exit fill, fees и realized R

Для stop, действовавшего до начала свечи:

- Long trigger: `low <= active_stop`;
- Short trigger: `high >= active_stop`.

Base stop fill при gap:

- Long: если candle open ниже stop, использовать open, иначе stop;
- Short: если candle open выше stop, использовать open, иначе stop.

Затем применить adverse exit slippage:

- Long exit fill: `base_fill × (1 - slippage_rate)`;
- Short exit fill: `base_fill × (1 + slippage_rate)`.

Каждый выход платит:

```text
exit_fee = quantity × exit_fill × taker_fee_rate
```

Net PnL:

```text
Long  = quantity × (exit_fill - entry_fill) - entry_fee - exit_fee
Short = quantity × (entry_fill - exit_fill) - entry_fee - exit_fee
realized_r = net_pnl_usdt / 25.3125
```

Нельзя ограничивать stop fill самим stop при неблагоприятном gap и нельзя считать fees только один раз.

## 5. Conservative trailing state machine

Для каждой сделки независимо прогнать все три distances: `2`, `2.5`, `3 × ATR[t]`. `ATR[t]` фиксирован на весь lifecycle; динамический ATR trailing сейчас запрещён.

Состояния как минимум:

- `PENDING_ENTRY`;
- `INITIAL_STOP_ACTIVE`;
- `TRAILING_ACTIVE`;
- `CLOSED_INITIAL_STOP`;
- `CLOSED_TRAILING_STOP`;
- `OPEN_AT_PARTITION_BOUNDARY`;
- `SKIPPED_GAP_THROUGH_STOP`.

Правила обработки каждой свечи после entry:

1. Stop, перенесённый с предыдущей свечи, проверяется первым по OHLC текущей свечи.
2. Если stop сработал, выполнить exit и больше не использовать high/low этой свечи для activation/ratchet.
3. Если stop не сработал, после завершения свечи обновить favorable extreme: maximum high для Long, minimum low для Short.
4. Если favorable extreme впервые достиг `+1.5R`, trailing активируется только для следующей свечи.
5. Если trailing уже активен, новый ratchet, вычисленный по завершённой свече, также действует только со следующей свечи.
6. Stop никогда не двигается в сторону увеличения риска.

Этот порядок означает: если старая stop-граница и activation/новый trailing могли быть затронуты одной OHLC-свечой, сначала действует только старая граница. Внутрисвечной путь не угадывается.

### Breakeven после расходов

После activation новый stop должен гарантировать не хуже расчётного net breakeven при normal non-gap exit с настроенными fee/slippage.

Использовать точные trigger-уровни:

```text
Long BE trigger  = entry_fill × (1 + fee) / ((1 - fee) × (1 - slippage))
Short BE trigger = entry_fill × (1 - fee) / ((1 + fee) × (1 + slippage))
```

Trailing candidate:

```text
Long  = favorable_high - multiplier × ATR[t]
Short = favorable_low  + multiplier × ATR[t]
```

Следующий active stop:

- Long: максимум из предыдущего stop, Long BE trigger и trailing candidate;
- Short: минимум из предыдущего stop, Short BE trigger и trailing candidate.

Проверить тестом, что normal fill BE-trigger даёт `net_pnl_usdt >= 0` с точностью Decimal и что stop монотонен.

## 6. Position review и граница partition

После `84` полностью прошедших bars от entry записать событие `POSITION_REVIEW_DUE`, но не закрывать позицию только по времени. Симуляция продолжается с тем же state до stop либо конца разрешённого partition.

Если stop не сработал до IS cutoff:

- outcome = `OPEN_AT_PARTITION_BOUNDARY`;
- это не торговый exit;
- отдельно рассчитать boundary mark по последнему IS close с adverse exit slippage и предполагаемой exit fee;
- сохранить `marked_net_pnl_usdt` и `marked_r`, не смешивая их с realized closed-trade metrics.

Ни одна цена с `open_time >= 2025-12-01T00:00:00Z` не может закрывать, активировать или переоценивать IS trade.

## 7. Equity curve и drawdown Phase A

Из-за отсутствия Portfolio Selector строить явно названную `independent-event cohort curve`, а не выдавать её за исполнимую portfolio equity.

Для каждого direction/multiplier и combined-view:

- начальный расчётный equity `3375 USDT`;
- fixed risk `25.3125 USDT`, без compounding;
- closed event добавляет net PnL в момент exit;
- open-at-boundary event добавляет отдельный marked PnL только в финальной boundary snapshot серии;
- события сортируются по `(resolution_time, symbol, signal_time)`;
- overlapping events не подавляются и margin не проверяется.

Рассчитать:

- final realized equity и final marked equity;
- realized/marked peak-to-trough drawdown в USDT и процентах от соответствующего running peak;
- curve points, позволяющие независимо пересчитать drawdown.

Эта кривая нужна только для сравнения вариантов. Настоящие ограничения максимум трёх позиций, clusters и available risk относятся к Этапу 4.

## 8. IS-метрики и сравнение вариантов

Для каждого `direction × trailing multiplier` вывести минимум:

- accepted signals;
- opened trades и `GAP_THROUGH_STOP` skips;
- initial-stop exits, trailing-stop exits и open-at-boundary count;
- position-review count;
- gross PnL, entry fees, exit fees, estimated slippage cost и net PnL;
- mean/median realized R только для closed trades;
- win rate и profit factor после costs;
- mean/median marked R отдельно для boundary-open;
- final realized/marked equity;
- max realized/marked drawdown USDT/%;
- median holding bars для closed trades.

Сформировать combined-view, но не смешивать Long/Short при выборе. Не выбирать «победителя» автоматически и не создавать frozen `selection.json`: пользователь должен увидеть таблицу IS и отдельно решить:

- допускать ли Long, Short или оба направления;
- какой один trailing multiplier закрепить для каждого допущенного направления;
- достаточно ли результата для единственного OOS.

Не менять setup, activation, fees или slippage после просмотра сравнения.

## 9. CLI и артефакты Phase A

Добавить read-only команду уровня:

```shell
trading-strategy research simulate-breakout \
  --partition in-sample \
  --output-dir artifacts/stage2/is
```

Поддержать `--config` и опциональный `--symbol` для диагностического запуска. Каноническое сравнение выполняется для полного configured universe.

На этой фазе CLI обязан принимать только `--partition in-sample`. Значение `out-of-sample`, скрытый flag или автоматический второй запуск должны завершаться usage/config error без расчёта OOS performance.

Атомарно создать как минимум:

- `trades_long_2.csv`, `trades_long_2_5.csv`, `trades_long_3.csv`;
- `trades_short_2.csv`, `trades_short_2_5.csv`, `trades_short_3.csv`;
- `curves.csv` — проверяемые cohort curve points;
- `comparison.json` — полные отдельные и combined IS-метрики;
- `manifest.json` — exact config, Stage 1 rule/schema version, IS/OOS counts/ranges, `partition=IN_SAMPLE`, предупреждения об independent events, excluded funding и sealed OOS.

Trade row должен позволять пересчитать entry, initial SL/risk, quantity, fees, каждый state transition, activation, final active stop, exit/mark, gross/net PnL, realized/marked R и holding bars. State transitions можно хранить как стабильный JSON field либо отдельным детерминированным CSV, если это делает проверку проще.

Повтор на неизменных DB/config должен дать byte-identical файлы. Не включать wall-clock timestamp и абсолютные пути. Ошибка не должна оставлять частично новый набор.

Console output показывает только IS counts/metrics и факт `OOS SEALED — NOT RUN`. Exit codes сохраняют соглашение `0/1/2`.

Канонические Stage 2 Phase A artifacts до архитектурной приёмки не коммитить; перечислить их paths и SHA-256 в `summary.md`.

## 10. Тесты

Добавить unit-тесты без сети:

- strict simulation config и Decimal validation;
- next-bar-open causal entry и Long/Short adverse slippage;
- gap-through-SL до entry;
- fixed-risk quantity от actual fill до неизменного structural SL;
- fees на entry и exit и точный net realized R;
- adverse gap stop fill хуже trigger;
- existing stop имеет приоритет перед same-candle activation/ratchet;
- trailing становится активным только на следующей свече;
- Long/Short symmetry;
- BE formulas действительно покрывают configured fees/slippage;
- stop monotonicity;
- три fixed ATR variants используют один `ATR[t]`;
- position review не закрывает trade;
- boundary-open mark отделён от realized exit;
- IS trade никогда не использует OOS candle;
- независимая cohort curve и drawdown на известной последовательности;
- repeat reports byte-identical и atomic rollback;
- CLI отклоняет OOS partition до gate;
- изменение sealed OOS values не меняет ни одного Phase A artifact;
- Stage 1 reports остаются byte-identical текущим каноническим SHA-256.

Добавить PostgreSQL integration test полного Phase A service на отдельной test database и сравнить все `instruments`/`candles` до/после. Standard suite не обращается к Bybit и не читает performance рабочей OOS.

## 11. Реальная проверка Phase A

На рабочей PostgreSQL `localhost:5433`:

1. выполнить существующий `market-data validate`;
2. подтвердить текущие Stage 1 SHA-256;
3. снять counts/content digest рабочих `instruments` и `candles`;
4. дважды выполнить полный IS simulation в отдельный output directory;
5. подтвердить byte-identical SHA-256;
6. вручную пересчитать минимум одну Long и одну Short сделку, включая fees, slippage, activation, stop и PnL;
7. проверить manifest/console на `OOS SEALED — NOT RUN` и отсутствие OOS metrics/signals;
8. повторить DB counts/content digest и подтвердить отсутствие изменений;
9. привести компактную сравнительную IS-таблицу `direction × multiplier`.

Слабый результат не исправлять сменой параметров. Нулевой/отрицательный результат является допустимым исследовательским исходом и может означать отказ от OOS или всей гипотезы.

## 12. Gate и будущая Phase B

После Phase A разработческий чат останавливается. В `summary.md` он должен явно написать: `OOS НЕ ЗАПУСКАЛСЯ`.

Только после прямого подтверждения пользователя архитектурный чат уточнит эту же stage-инструкцию:

1. зафиксирует допустимые directions и один multiplier для каждого;
2. создаст проверяемый frozen selection с hashes кода/config/IS artifacts;
3. разрешит отдельную one-time OOS-команду;
4. запретит любые изменения модели после раскрытия OOS;
5. определит критерий решения о переходе к paper operation.

Если после OOS обнаружится дефект методики, результат помечается invalid, а новый OOS нельзя выбирать молча — потребуется отдельное решение и новый untouched период.

## Документация

Обновить README:

- next-bar-open и adverse fill semantics;
- формулы fees/slippage/net PnL/R;
- conservative OHLC order;
- trailing activation/ratchet и fixed `ATR[t]`;
- position review без time exit;
- отличие realized от boundary mark;
- ограничения independent-event curve;
- исключение funding, leverage, margin, liquidation и portfolio constraints;
- команду Phase A и OOS gate;
- ссылку на официальный Bybit fee source и требование проверить реальный account rate.

Принятые решения не менять молча. Существенный новый вопрос фиксировать в `summary.md` и останавливать только затронутую часть.

## Что не делать

- Не запускать и не публиковать OOS signals/performance.
- Не менять Stage 1 baseline, accepted events или canonical reports.
- Не подбирать breakout/filter/SL/activation/fee/slippage параметры.
- Не добавлять funding/OI, dynamic ATR, pullback, score или ML.
- Не моделировать leverage, margin, liquidation и lot-size rounding.
- Не подавлять overlapping events и не реализовывать Portfolio Selector.
- Не добавлять Telegram, scheduler, live/paper positions или торговый API.
- Не писать simulation results в PostgreSQL и не менять schema/migrations.
- Не изменять `plan.md`, не отмечать весь Этап 2 завершённым и не выполнять commit/push без отдельного указания пользователя.

## Критерии готовности Phase A

- Все Stage 1 regressions и canonical hashes сохранены.
- Next-bar entry, initial stop, costs и fixed-risk sizing однозначны и симметричны.
- Conservative state machine не использует неизвестный intrabar order.
- Три trailing variants воспроизводимо сравниваются только на IS.
- Realized и boundary-marked результаты разделены.
- Independent-event curve и drawdown явно не выдаются за portfolio simulation.
- Phase A reports byte-identical при повторе и достаточны для пользовательского выбора.
- OOS performance не рассчитывалась, не публиковалась и не повлияла на Phase A.
- Research path не использует сеть и не меняет рабочую БД.
- Все unit/integration/static проверки и реальная приёмочная проверка проходят.
- README и `summary.md` точно отражают формулы, результаты и ограничения.

Эти критерии означают готовность к пользовательскому gate, но не завершение всего Этапа 2. Пункты `один раз проверить frozen model на OOS` и общий критерий выхода остаются невыполненными до Phase B.

## Перед завершением текущего разработческого чата

Разработческий чат обязан:

1. показать итоговый `git status`;
2. перечислить точные автоматические и реальные проверки;
3. привести SHA-256 двух Phase A запусков;
4. привести компактное сравнение IS отдельно для Long/Short и трёх multipliers;
5. подтвердить Stage 1 canonical SHA-256 и неизменность рабочей БД;
6. явно написать `OOS НЕ ЗАПУСКАЛСЯ`;
7. полностью перезаписать `summary.md` по формату `AGENTS.md`;
8. перечислить кандидаты Phase A и всё, что остаётся до завершения Этапа 2;
9. не менять `plan.md` и не выполнять commit/push.
