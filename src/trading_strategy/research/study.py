"""Pure detector, risk hypothesis, and event study for the fixed breakout baseline."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from trading_strategy.research.domain import (
    BarrierOutcome,
    DataPartition,
    Direction,
    ResearchCalculationError,
    ResearchCandle,
    SymbolResearchData,
)
from trading_strategy.research.indicators import (
    exponential_moving_average,
    wilder_average_true_range,
)
from trading_strategy.strategy_config import BreakoutResearchConfig, PortfolioConfig

TREND_FILTER = "TREND_FILTER"
NO_CONFIRMED_SWING = "NO_CONFIRMED_SWING"
STOP_WRONG_SIDE = "STOP_WRONG_SIDE"
STOP_TOO_CLOSE = "STOP_TOO_CLOSE"
STOP_TOO_FAR = "STOP_TOO_FAR"
OVEREXTENDED = "OVEREXTENDED"
INSUFFICIENT_EXPECTED_ROOM = "INSUFFICIENT_EXPECTED_ROOM"

REASON_ORDER = (
    TREND_FILTER,
    NO_CONFIRMED_SWING,
    STOP_WRONG_SIDE,
    STOP_TOO_CLOSE,
    STOP_TOO_FAR,
    OVEREXTENDED,
    INSUFFICIENT_EXPECTED_ROOM,
)


@dataclass(frozen=True, slots=True)
class CandidateEvaluation:
    symbol: str
    direction: Direction
    signal_index: int
    signal_time: datetime
    entry: Decimal
    ema_fast: Decimal
    ema_slow: Decimal
    atr: Decimal
    swing_index: int | None
    swing_time: datetime | None
    swing_price: Decimal | None
    stop: Decimal | None
    risk_per_unit: Decimal | None
    stop_distance_atr: Decimal | None
    overextension_atr: Decimal
    expected_level: Decimal | None
    expected_room_status: str
    expected_room_r: Decimal | None
    risk_usdt: Decimal | None
    theoretical_quantity: Decimal | None
    theoretical_notional_usdt: Decimal | None
    reason_codes: tuple[str, ...]

    @property
    def accepted(self) -> bool:
        return not self.reason_codes


@dataclass(frozen=True, slots=True)
class EventMetrics:
    mfe_r: Decimal
    mae_r: Decimal
    outcome_1r: BarrierOutcome
    outcome_2r: BarrierOutcome
    horizon_returns_r: tuple[tuple[int, Decimal], ...]


@dataclass(frozen=True, slots=True)
class EventRecord:
    candidate: CandidateEvaluation
    metrics: EventMetrics


@dataclass(frozen=True, slots=True)
class BreakoutStudyResult:
    symbols: tuple[str, ...]
    partitions: tuple[DataPartition, ...]
    long_events: tuple[EventRecord, ...]
    short_events: tuple[EventRecord, ...]
    rejections: tuple[CandidateEvaluation, ...]


def is_breakout(
    candles: Sequence[ResearchCandle],
    signal_index: int,
    direction: Direction,
    lookback_bars: int,
) -> bool:
    """Evaluate close breakout using only candles strictly before the signal bar."""

    if lookback_bars <= 0:
        raise ValueError("breakout lookback must be positive")
    if signal_index < lookback_bars or signal_index >= len(candles):
        return False
    previous = candles[signal_index - lookback_bars : signal_index]
    entry = candles[signal_index].close
    if direction is Direction.LONG:
        return entry > max(candle.high for candle in previous)
    return entry < min(candle.low for candle in previous)


def find_latest_confirmed_swing(
    candles: Sequence[ResearchCandle],
    signal_index: int,
    direction: Direction,
    *,
    left_bars: int,
    right_bars: int,
    search_bars: int,
) -> int | None:
    """Find the latest strict swing that is already confirmed at signal close."""

    if min(left_bars, right_bars, search_bars) <= 0:
        raise ValueError("swing parameters must be positive")
    latest_possible = signal_index - right_bars
    earliest = max(left_bars, signal_index - search_bars + 1)
    for index in range(latest_possible, earliest - 1, -1):
        center = candles[index].low if direction is Direction.LONG else candles[index].high
        neighbors = (
            candles[neighbor].low
            if direction is Direction.LONG
            else candles[neighbor].high
            for neighbor in range(index - left_bars, index + right_bars + 1)
            if neighbor != index
        )
        if direction is Direction.LONG:
            if all(center < value for value in neighbors):
                return index
        elif all(center > value for value in neighbors):
            return index
    return None


def barrier_outcome(
    future: Sequence[ResearchCandle],
    direction: Direction,
    entry: Decimal,
    risk_per_unit: Decimal,
    target_r: Decimal,
) -> BarrierOutcome:
    """Resolve a target versus -1R without inventing the intrabar path."""

    if risk_per_unit <= 0 or target_r <= 0:
        raise ValueError("barrier distances must be positive")
    if direction is Direction.LONG:
        target = entry + target_r * risk_per_unit
        stop = entry - risk_per_unit
    else:
        target = entry - target_r * risk_per_unit
        stop = entry + risk_per_unit

    for candle in future:
        if direction is Direction.LONG:
            target_hit = candle.high >= target
            stop_hit = candle.low <= stop
        else:
            target_hit = candle.low <= target
            stop_hit = candle.high >= stop
        if target_hit and stop_hit:
            return BarrierOutcome.AMBIGUOUS
        if target_hit:
            return BarrierOutcome.TARGET_FIRST
        if stop_hit:
            return BarrierOutcome.STOP_FIRST
    return BarrierOutcome.NEITHER


def calculate_event_metrics(
    candidate: CandidateEvaluation,
    future: Sequence[ResearchCandle],
    horizons: Sequence[int],
) -> EventMetrics:
    """Calculate the fixed-horizon path metrics for one accepted candidate."""

    if not candidate.accepted or candidate.risk_per_unit is None:
        raise ResearchCalculationError("event metrics require an accepted candidate")
    if not future or max(horizons, default=0) > len(future):
        raise ResearchCalculationError("event path does not cover all configured horizons")

    entry = candidate.entry
    risk_per_unit = candidate.risk_per_unit
    if candidate.direction is Direction.LONG:
        mfe = max(candle.high for candle in future) - entry
        mae = entry - min(candle.low for candle in future)
    else:
        mfe = entry - min(candle.low for candle in future)
        mae = max(candle.high for candle in future) - entry
    mfe_r = max(Decimal(0), mfe / risk_per_unit)
    mae_r = max(Decimal(0), mae / risk_per_unit)
    horizon_returns = tuple(
        (
            horizon,
            candidate.direction.multiplier
            * (future[horizon - 1].close - entry)
            / risk_per_unit,
        )
        for horizon in horizons
    )
    return EventMetrics(
        mfe_r=mfe_r,
        mae_r=mae_r,
        outcome_1r=barrier_outcome(
            future, candidate.direction, entry, risk_per_unit, Decimal(1)
        ),
        outcome_2r=barrier_outcome(
            future, candidate.direction, entry, risk_per_unit, Decimal(2)
        ),
        horizon_returns_r=horizon_returns,
    )


class BreakoutStudy:
    """Run the one configured baseline over sealed in-sample data."""

    def __init__(
        self, config: BreakoutResearchConfig, portfolio: PortfolioConfig
    ) -> None:
        self._config = config
        self._portfolio = portfolio

    def evaluate_candidate_at(
        self,
        candles: Sequence[ResearchCandle],
        signal_index: int,
        direction: Direction,
    ) -> CandidateEvaluation | None:
        """Evaluate one bar causally; candles after ``signal_index`` are ignored."""

        if not is_breakout(
            candles,
            signal_index,
            direction,
            self._config.breakout_lookback_bars,
        ):
            return None
        causal_candles = candles[: signal_index + 1]
        closes = tuple(candle.close for candle in causal_candles)
        fast = exponential_moving_average(closes, self._config.ema_fast_period)[-1]
        slow = exponential_moving_average(closes, self._config.ema_slow_period)[-1]
        atr = wilder_average_true_range(causal_candles, self._config.atr_period)[-1]
        if fast is None or slow is None or atr is None:
            raise ResearchCalculationError("signal does not have complete indicator warm-up")
        if signal_index < self._config.expected_reward_lookback_bars:
            raise ResearchCalculationError("signal does not have expected-room warm-up")
        return self._evaluate_candidate(
            causal_candles, signal_index, direction, fast, slow, atr
        )

    def run(self, datasets: Sequence[SymbolResearchData]) -> BreakoutStudyResult:
        long_events: list[EventRecord] = []
        short_events: list[EventRecord] = []
        rejections: list[CandidateEvaluation] = []
        partitions: list[DataPartition] = []

        for dataset in datasets:
            in_sample = dataset.in_sample
            out_of_sample = dataset.out_of_sample
            warmup_rows = max(
                self._config.breakout_lookback_bars,
                self._config.ema_slow_period - 1,
                self._config.atr_period - 1,
                self._config.expected_reward_lookback_bars,
            )
            horizon_excluded_rows = self._config.event_horizon_bars
            partitions.append(
                DataPartition(
                    symbol=dataset.symbol,
                    in_sample_count=len(in_sample),
                    in_sample_start=in_sample[0].open_time,
                    in_sample_end=in_sample[-1].open_time,
                    out_of_sample_count=len(out_of_sample),
                    out_of_sample_start=out_of_sample[0].open_time,
                    out_of_sample_end=out_of_sample[-1].open_time,
                    warmup_rows=warmup_rows,
                    horizon_excluded_rows=horizon_excluded_rows,
                    eligible_signal_rows=max(
                        0,
                        len(in_sample) - warmup_rows - horizon_excluded_rows,
                    ),
                )
            )
            symbol_events, symbol_rejections = self._run_symbol(dataset)
            for event in symbol_events:
                target = (
                    long_events
                    if event.candidate.direction is Direction.LONG
                    else short_events
                )
                target.append(event)
            rejections.extend(symbol_rejections)

        def event_key(event: EventRecord) -> tuple[str, datetime]:
            return event.candidate.symbol, event.candidate.signal_time

        def rejection_key(
            candidate: CandidateEvaluation,
        ) -> tuple[str, datetime, str]:
            return (
                candidate.symbol,
                candidate.signal_time,
                candidate.direction.value,
            )
        return BreakoutStudyResult(
            symbols=tuple(dataset.symbol for dataset in datasets),
            partitions=tuple(partitions),
            long_events=tuple(sorted(long_events, key=event_key)),
            short_events=tuple(sorted(short_events, key=event_key)),
            rejections=tuple(sorted(rejections, key=rejection_key)),
        )

    def _run_symbol(
        self, dataset: SymbolResearchData
    ) -> tuple[list[EventRecord], list[CandidateEvaluation]]:
        candles = dataset.in_sample
        closes = tuple(candle.close for candle in candles)
        ema_fast = exponential_moving_average(closes, self._config.ema_fast_period)
        ema_slow = exponential_moving_average(closes, self._config.ema_slow_period)
        atr = wilder_average_true_range(candles, self._config.atr_period)
        first_signal_index = max(
            self._config.breakout_lookback_bars,
            self._config.ema_slow_period - 1,
            self._config.atr_period - 1,
            self._config.expected_reward_lookback_bars,
        )
        last_signal_exclusive = len(candles) - self._config.event_horizon_bars

        events: list[EventRecord] = []
        rejections: list[CandidateEvaluation] = []
        for signal_index in range(first_signal_index, last_signal_exclusive):
            for direction in (Direction.LONG, Direction.SHORT):
                if not is_breakout(
                    candles,
                    signal_index,
                    direction,
                    self._config.breakout_lookback_bars,
                ):
                    continue
                fast = ema_fast[signal_index]
                slow = ema_slow[signal_index]
                current_atr = atr[signal_index]
                if fast is None or slow is None or current_atr is None:
                    raise ResearchCalculationError(
                        f"{dataset.symbol}: missing configured indicator at eligible signal"
                    )
                candidate = self._evaluate_candidate(
                    candles,
                    signal_index,
                    direction,
                    fast,
                    slow,
                    current_atr,
                )
                if not candidate.accepted:
                    rejections.append(candidate)
                    continue
                future = candles[
                    signal_index + 1 : signal_index + 1 + self._config.event_horizon_bars
                ]
                metrics = calculate_event_metrics(
                    candidate, future, self._config.horizon_bars
                )
                events.append(EventRecord(candidate=candidate, metrics=metrics))
        return events, rejections

    def _evaluate_candidate(
        self,
        candles: Sequence[ResearchCandle],
        signal_index: int,
        direction: Direction,
        ema_fast: Decimal,
        ema_slow: Decimal,
        atr: Decimal,
    ) -> CandidateEvaluation:
        if not atr.is_finite() or atr <= 0:
            raise ResearchCalculationError("ATR must be positive and finite")
        candle = candles[signal_index]
        entry = candle.close
        reasons: set[str] = set()

        if direction is Direction.LONG:
            trend_passes = ema_fast > ema_slow and entry > ema_slow
        else:
            trend_passes = ema_fast < ema_slow and entry < ema_slow
        if not trend_passes:
            reasons.add(TREND_FILTER)

        overextension_atr = abs(entry - ema_fast) / atr
        if overextension_atr > self._config.max_overextension_atr:
            reasons.add(OVEREXTENDED)

        swing_index = find_latest_confirmed_swing(
            candles,
            signal_index,
            direction,
            left_bars=self._config.swing_left_bars,
            right_bars=self._config.swing_right_bars,
            search_bars=self._config.swing_search_bars,
        )
        swing_time = None
        swing_price = None
        stop = None
        risk_per_unit = None
        stop_distance_atr = None
        expected_level = None
        expected_room_status = "NOT_COMPUTED"
        expected_room_r = None
        if swing_index is None:
            reasons.add(NO_CONFIRMED_SWING)
        else:
            swing = candles[swing_index]
            swing_time = swing.open_time
            swing_price = swing.low if direction is Direction.LONG else swing.high
            buffer = self._config.atr_buffer * atr
            stop = swing_price - buffer if direction is Direction.LONG else swing_price + buffer
            risk_per_unit = abs(entry - stop)
            if not risk_per_unit.is_finite() or risk_per_unit <= 0:
                raise ResearchCalculationError("risk per unit must be positive and finite")
            stop_distance_atr = risk_per_unit / atr
            if direction is Direction.LONG:
                correct_side = stop < entry
            else:
                correct_side = stop > entry
            if not correct_side:
                reasons.add(STOP_WRONG_SIDE)
            if stop_distance_atr < self._config.min_stop_atr:
                reasons.add(STOP_TOO_CLOSE)
            if stop_distance_atr > self._config.max_stop_atr:
                reasons.add(STOP_TOO_FAR)

            previous = candles[
                signal_index
                - self._config.expected_reward_lookback_bars : signal_index
            ]
            if len(previous) != self._config.expected_reward_lookback_bars:
                raise ResearchCalculationError("expected-room lookback is incomplete")
            if direction is Direction.LONG:
                expected_level = max(item.high for item in previous)
                beyond = entry > expected_level
                room = expected_level - entry
            else:
                expected_level = min(item.low for item in previous)
                beyond = entry < expected_level
                room = entry - expected_level
            if beyond:
                expected_room_status = "OPEN_BEYOND_LOOKBACK"
            else:
                expected_room_status = "LEVEL_AVAILABLE"
                expected_room_r = room / risk_per_unit
                if expected_room_r <= self._config.min_expected_reward_r:
                    reasons.add(INSUFFICIENT_EXPECTED_ROOM)

        ordered_reasons = tuple(code for code in REASON_ORDER if code in reasons)
        risk_usdt = None
        theoretical_quantity = None
        theoretical_notional = None
        if not ordered_reasons:
            if risk_per_unit is None:
                raise ResearchCalculationError("accepted candidate has no risk distance")
            risk_usdt = self._portfolio.capital_usdt * self._portfolio.risk_per_trade
            theoretical_quantity = risk_usdt / risk_per_unit
            theoretical_notional = theoretical_quantity * entry

        return CandidateEvaluation(
            symbol=candle.symbol,
            direction=direction,
            signal_index=signal_index,
            signal_time=candle.open_time,
            entry=entry,
            ema_fast=ema_fast,
            ema_slow=ema_slow,
            atr=atr,
            swing_index=swing_index,
            swing_time=swing_time,
            swing_price=swing_price,
            stop=stop,
            risk_per_unit=risk_per_unit,
            stop_distance_atr=stop_distance_atr,
            overextension_atr=overextension_atr,
            expected_level=expected_level,
            expected_room_status=expected_room_status,
            expected_room_r=expected_room_r,
            risk_usdt=risk_usdt,
            theoretical_quantity=theoretical_quantity,
            theoretical_notional_usdt=theoretical_notional,
            reason_codes=ordered_reasons,
        )
