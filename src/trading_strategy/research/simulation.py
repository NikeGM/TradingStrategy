"""Deterministic Phase A lifecycle simulation for accepted Stage 1 events."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from trading_strategy.research.domain import (
    DataPartition,
    Direction,
    ResearchCalculationError,
    ResearchCandle,
    SymbolResearchData,
)
from trading_strategy.research.study import (
    BreakoutStudyResult,
    CandidateEvaluation,
    EventRecord,
)
from trading_strategy.strategy_config import PortfolioConfig, SimulationResearchConfig

FOUR_HOURS = timedelta(hours=4)


class TradeState(StrEnum):
    PENDING_ENTRY = "PENDING_ENTRY"
    INITIAL_STOP_ACTIVE = "INITIAL_STOP_ACTIVE"
    TRAILING_ACTIVE = "TRAILING_ACTIVE"
    CLOSED_INITIAL_STOP = "CLOSED_INITIAL_STOP"
    CLOSED_TRAILING_STOP = "CLOSED_TRAILING_STOP"
    OPEN_AT_PARTITION_BOUNDARY = "OPEN_AT_PARTITION_BOUNDARY"
    SKIPPED_GAP_THROUGH_STOP = "SKIPPED_GAP_THROUGH_STOP"


@dataclass(frozen=True, slots=True)
class StateTransition:
    event: str
    event_time: datetime
    state: TradeState
    effective_time: datetime | None = None
    active_stop: Decimal | None = None
    favorable_extreme: Decimal | None = None


@dataclass(frozen=True, slots=True)
class SimulatedTrade:
    candidate: CandidateEvaluation
    trailing_atr_multiplier: Decimal
    final_state: TradeState
    entry_time: datetime
    entry_open: Decimal
    entry_fill: Decimal
    structural_stop: Decimal
    initial_risk_per_unit: Decimal | None
    risk_usdt: Decimal
    quantity: Decimal | None
    entry_notional_usdt: Decimal | None
    entry_fee_usdt: Decimal | None
    entry_slippage_cost_usdt: Decimal | None
    activation_price: Decimal | None
    breakeven_trigger: Decimal | None
    activation_time: datetime | None
    position_review_time: datetime | None
    final_active_stop: Decimal | None
    favorable_extreme: Decimal | None
    exit_time: datetime | None
    exit_trigger_stop: Decimal | None
    exit_base_fill: Decimal | None
    exit_fill: Decimal | None
    exit_fee_usdt: Decimal | None
    exit_slippage_cost_usdt: Decimal | None
    gross_pnl_usdt: Decimal | None
    net_pnl_usdt: Decimal | None
    realized_r: Decimal | None
    boundary_time: datetime | None
    boundary_close: Decimal | None
    marked_exit_fill: Decimal | None
    marked_exit_fee_usdt: Decimal | None
    marked_exit_slippage_cost_usdt: Decimal | None
    marked_gross_pnl_usdt: Decimal | None
    marked_net_pnl_usdt: Decimal | None
    marked_r: Decimal | None
    holding_bars: int
    transitions: tuple[StateTransition, ...]

    @property
    def opened(self) -> bool:
        return self.final_state is not TradeState.SKIPPED_GAP_THROUGH_STOP

    @property
    def closed(self) -> bool:
        return self.final_state in {
            TradeState.CLOSED_INITIAL_STOP,
            TradeState.CLOSED_TRAILING_STOP,
        }

    @property
    def position_review_due(self) -> bool:
        return self.position_review_time is not None

    @property
    def resolution_time(self) -> datetime:
        if self.exit_time is not None:
            return self.exit_time
        if self.boundary_time is not None:
            return self.boundary_time
        return self.entry_time


@dataclass(frozen=True, slots=True)
class SimulationVariantResult:
    direction: Direction
    trailing_atr_multiplier: Decimal
    trades: tuple[SimulatedTrade, ...]


@dataclass(frozen=True, slots=True)
class BreakoutSimulationResult:
    symbols: tuple[str, ...]
    partitions: tuple[DataPartition, ...]
    variants: tuple[SimulationVariantResult, ...]

    def variant(
        self, direction: Direction, multiplier: Decimal
    ) -> SimulationVariantResult:
        for variant in self.variants:
            if (
                variant.direction is direction
                and variant.trailing_atr_multiplier == multiplier
            ):
                return variant
        raise KeyError((direction, multiplier))


def adverse_entry_fill(
    open_price: Decimal, direction: Direction, slippage_rate: Decimal
) -> Decimal:
    if direction is Direction.LONG:
        return open_price * (Decimal(1) + slippage_rate)
    return open_price * (Decimal(1) - slippage_rate)


def adverse_exit_fill(
    base_fill: Decimal, direction: Direction, slippage_rate: Decimal
) -> Decimal:
    if direction is Direction.LONG:
        return base_fill * (Decimal(1) - slippage_rate)
    return base_fill * (Decimal(1) + slippage_rate)


def breakeven_stop_trigger(
    entry_fill: Decimal,
    direction: Direction,
    taker_fee_rate: Decimal,
    slippage_rate: Decimal,
) -> Decimal:
    """Trigger whose normal adverse exit fill covers both taker fees exactly."""

    one = Decimal(1)
    if direction is Direction.LONG:
        trigger = entry_fill * (one + taker_fee_rate) / (
            (one - taker_fee_rate) * (one - slippage_rate)
        )
    else:
        trigger = entry_fill * (one - taker_fee_rate) / (
            (one + taker_fee_rate) * (one + slippage_rate)
        )

    def normal_exit_net(candidate: Decimal) -> Decimal:
        exit_fill = adverse_exit_fill(candidate, direction, slippage_rate)
        return (
            direction.multiplier * (exit_fill - entry_fill)
            - entry_fill * taker_fee_rate
            - exit_fill * taker_fee_rate
        )

    while normal_exit_net(trigger) < 0:
        trigger = (
            trigger.next_plus()
            if direction is Direction.LONG
            else trigger.next_minus()
        )
    return trigger


class BreakoutTradeSimulator:
    """Simulate each accepted Stage 1 event independently on IS candles only."""

    def __init__(
        self,
        config: SimulationResearchConfig,
        portfolio: PortfolioConfig,
    ) -> None:
        self._config = config
        self._portfolio = portfolio

    def run(
        self,
        datasets: Sequence[SymbolResearchData],
        stage1_result: BreakoutStudyResult,
    ) -> BreakoutSimulationResult:
        by_symbol = {dataset.symbol: dataset for dataset in datasets}
        if tuple(by_symbol) != stage1_result.symbols:
            raise ResearchCalculationError(
                "simulation datasets do not match Stage 1 symbol ordering"
            )
        events = (*stage1_result.long_events, *stage1_result.short_events)
        variants: list[SimulationVariantResult] = []
        for direction in (Direction.LONG, Direction.SHORT):
            selected = [
                event for event in events if event.candidate.direction is direction
            ]
            for multiplier in self._config.trailing_atr_multipliers:
                trades = tuple(
                    sorted(
                        (
                            self.simulate_event(
                                event,
                                by_symbol[event.candidate.symbol].in_sample,
                                multiplier,
                            )
                            for event in selected
                        ),
                        key=lambda trade: (
                            trade.candidate.symbol,
                            trade.candidate.signal_time,
                        ),
                    )
                )
                variants.append(
                    SimulationVariantResult(
                        direction=direction,
                        trailing_atr_multiplier=multiplier,
                        trades=trades,
                    )
                )
        return BreakoutSimulationResult(
            symbols=stage1_result.symbols,
            partitions=stage1_result.partitions,
            variants=tuple(variants),
        )

    def simulate_event(
        self,
        event: EventRecord,
        in_sample_candles: Sequence[ResearchCandle],
        trailing_atr_multiplier: Decimal,
    ) -> SimulatedTrade:
        candidate = event.candidate
        if not candidate.accepted:
            raise ResearchCalculationError("simulator requires an accepted Stage 1 event")
        if candidate.stop is None or candidate.atr <= 0:
            raise ResearchCalculationError("accepted event has no valid stop or ATR")
        if trailing_atr_multiplier not in self._config.trailing_atr_multipliers:
            raise ResearchCalculationError("unconfigured trailing multiplier")
        signal_index = candidate.signal_index
        if signal_index < 0 or signal_index >= len(in_sample_candles):
            raise ResearchCalculationError("signal index lies outside the IS partition")
        signal_candle = in_sample_candles[signal_index]
        if (
            signal_candle.symbol != candidate.symbol
            or signal_candle.open_time != candidate.signal_time
        ):
            raise ResearchCalculationError("Stage 1 event does not match IS candles")
        entry_index = signal_index + 1
        if entry_index >= len(in_sample_candles):
            raise ResearchCalculationError("accepted signal has no next IS candle")
        entry_candle = in_sample_candles[entry_index]
        if entry_candle.open_time - signal_candle.open_time != FOUR_HOURS:
            raise ResearchCalculationError("next-bar entry candle is not continuous")

        direction = candidate.direction
        stop = candidate.stop
        risk_usdt = self._portfolio.capital_usdt * self._portfolio.risk_per_trade
        entry_fill = adverse_entry_fill(
            entry_candle.open, direction, self._config.slippage_rate
        )
        transitions = [
            StateTransition(
                event="SIGNAL_ACCEPTED",
                event_time=signal_candle.open_time + FOUR_HOURS,
                state=TradeState.PENDING_ENTRY,
            )
        ]
        gap_through = (
            entry_candle.open <= stop or entry_fill <= stop
            if direction is Direction.LONG
            else entry_candle.open >= stop or entry_fill >= stop
        )
        if gap_through:
            transitions.append(
                StateTransition(
                    event="GAP_THROUGH_STOP",
                    event_time=entry_candle.open_time,
                    state=TradeState.SKIPPED_GAP_THROUGH_STOP,
                    active_stop=stop,
                )
            )
            return SimulatedTrade(
                candidate=candidate,
                trailing_atr_multiplier=trailing_atr_multiplier,
                final_state=TradeState.SKIPPED_GAP_THROUGH_STOP,
                entry_time=entry_candle.open_time,
                entry_open=entry_candle.open,
                entry_fill=entry_fill,
                structural_stop=stop,
                initial_risk_per_unit=None,
                risk_usdt=risk_usdt,
                quantity=None,
                entry_notional_usdt=None,
                entry_fee_usdt=None,
                entry_slippage_cost_usdt=None,
                activation_price=None,
                breakeven_trigger=None,
                activation_time=None,
                position_review_time=None,
                final_active_stop=stop,
                favorable_extreme=None,
                exit_time=None,
                exit_trigger_stop=None,
                exit_base_fill=None,
                exit_fill=None,
                exit_fee_usdt=None,
                exit_slippage_cost_usdt=None,
                gross_pnl_usdt=None,
                net_pnl_usdt=None,
                realized_r=None,
                boundary_time=None,
                boundary_close=None,
                marked_exit_fill=None,
                marked_exit_fee_usdt=None,
                marked_exit_slippage_cost_usdt=None,
                marked_gross_pnl_usdt=None,
                marked_net_pnl_usdt=None,
                marked_r=None,
                holding_bars=0,
                transitions=tuple(transitions),
            )

        initial_risk_per_unit = abs(entry_fill - stop)
        if initial_risk_per_unit <= 0:
            raise ResearchCalculationError("actual fill has no positive initial risk")
        quantity = risk_usdt / initial_risk_per_unit
        entry_notional = quantity * entry_fill
        entry_fee = entry_notional * self._config.taker_fee_rate
        entry_slippage_cost = quantity * abs(entry_fill - entry_candle.open)
        activation_price = (
            entry_fill
            + direction.multiplier
            * self._config.trailing_activation_r
            * initial_risk_per_unit
        )
        be_trigger = breakeven_stop_trigger(
            entry_fill,
            direction,
            self._config.taker_fee_rate,
            self._config.slippage_rate,
        )
        active_stop = stop
        state = TradeState.INITIAL_STOP_ACTIVE
        favorable_extreme = entry_fill
        activation_time: datetime | None = None
        position_review_time: datetime | None = None
        transitions.append(
            StateTransition(
                event="ENTRY_FILLED",
                event_time=entry_candle.open_time,
                state=state,
                active_stop=active_stop,
                favorable_extreme=favorable_extreme,
            )
        )

        for holding_bars, candle in enumerate(
            in_sample_candles[entry_index:], start=1
        ):
            triggered = (
                candle.low <= active_stop
                if direction is Direction.LONG
                else candle.high >= active_stop
            )
            if triggered:
                if direction is Direction.LONG:
                    base_fill = candle.open if candle.open < active_stop else active_stop
                else:
                    base_fill = candle.open if candle.open > active_stop else active_stop
                exit_fill = adverse_exit_fill(
                    base_fill, direction, self._config.slippage_rate
                )
                exit_fee = quantity * exit_fill * self._config.taker_fee_rate
                gross_pnl = (
                    quantity
                    * direction.multiplier
                    * (exit_fill - entry_fill)
                )
                net_pnl = gross_pnl - entry_fee - exit_fee
                exit_slippage_cost = quantity * abs(exit_fill - base_fill)
                final_state = (
                    TradeState.CLOSED_TRAILING_STOP
                    if state is TradeState.TRAILING_ACTIVE
                    else TradeState.CLOSED_INITIAL_STOP
                )
                transitions.append(
                    StateTransition(
                        event="STOP_FILLED",
                        event_time=candle.open_time,
                        state=final_state,
                        active_stop=active_stop,
                        favorable_extreme=favorable_extreme,
                    )
                )
                return SimulatedTrade(
                    candidate=candidate,
                    trailing_atr_multiplier=trailing_atr_multiplier,
                    final_state=final_state,
                    entry_time=entry_candle.open_time,
                    entry_open=entry_candle.open,
                    entry_fill=entry_fill,
                    structural_stop=stop,
                    initial_risk_per_unit=initial_risk_per_unit,
                    risk_usdt=risk_usdt,
                    quantity=quantity,
                    entry_notional_usdt=entry_notional,
                    entry_fee_usdt=entry_fee,
                    entry_slippage_cost_usdt=entry_slippage_cost,
                    activation_price=activation_price,
                    breakeven_trigger=be_trigger,
                    activation_time=activation_time,
                    position_review_time=position_review_time,
                    final_active_stop=active_stop,
                    favorable_extreme=favorable_extreme,
                    exit_time=candle.open_time,
                    exit_trigger_stop=active_stop,
                    exit_base_fill=base_fill,
                    exit_fill=exit_fill,
                    exit_fee_usdt=exit_fee,
                    exit_slippage_cost_usdt=exit_slippage_cost,
                    gross_pnl_usdt=gross_pnl,
                    net_pnl_usdt=net_pnl,
                    realized_r=net_pnl / risk_usdt,
                    boundary_time=None,
                    boundary_close=None,
                    marked_exit_fill=None,
                    marked_exit_fee_usdt=None,
                    marked_exit_slippage_cost_usdt=None,
                    marked_gross_pnl_usdt=None,
                    marked_net_pnl_usdt=None,
                    marked_r=None,
                    holding_bars=holding_bars,
                    transitions=tuple(transitions),
                )

            if direction is Direction.LONG:
                favorable_extreme = max(favorable_extreme, candle.high)
                activation_reached = favorable_extreme >= activation_price
            else:
                favorable_extreme = min(favorable_extreme, candle.low)
                activation_reached = favorable_extreme <= activation_price

            candle_close_time = candle.open_time + FOUR_HOURS
            next_effective_time = candle_close_time
            trailing_candidate = (
                favorable_extreme - trailing_atr_multiplier * candidate.atr
                if direction is Direction.LONG
                else favorable_extreme + trailing_atr_multiplier * candidate.atr
            )
            if state is TradeState.INITIAL_STOP_ACTIVE and activation_reached:
                activation_time = candle_close_time
                active_stop = (
                    max(active_stop, be_trigger, trailing_candidate)
                    if direction is Direction.LONG
                    else min(active_stop, be_trigger, trailing_candidate)
                )
                state = TradeState.TRAILING_ACTIVE
                transitions.append(
                    StateTransition(
                        event="TRAILING_ACTIVATED",
                        event_time=candle_close_time,
                        effective_time=next_effective_time,
                        state=state,
                        active_stop=active_stop,
                        favorable_extreme=favorable_extreme,
                    )
                )
            elif state is TradeState.TRAILING_ACTIVE:
                next_stop = (
                    max(active_stop, be_trigger, trailing_candidate)
                    if direction is Direction.LONG
                    else min(active_stop, be_trigger, trailing_candidate)
                )
                if next_stop != active_stop:
                    active_stop = next_stop
                    transitions.append(
                        StateTransition(
                            event="TRAILING_RATCHETED",
                            event_time=candle_close_time,
                            effective_time=next_effective_time,
                            state=state,
                            active_stop=active_stop,
                            favorable_extreme=favorable_extreme,
                        )
                    )

            if (
                position_review_time is None
                and holding_bars == self._config.position_review_bars
            ):
                position_review_time = candle_close_time
                transitions.append(
                    StateTransition(
                        event="POSITION_REVIEW_DUE",
                        event_time=candle_close_time,
                        state=state,
                        active_stop=active_stop,
                        favorable_extreme=favorable_extreme,
                    )
                )

        boundary_candle = in_sample_candles[-1]
        boundary_time = boundary_candle.open_time + FOUR_HOURS
        marked_exit_fill = adverse_exit_fill(
            boundary_candle.close, direction, self._config.slippage_rate
        )
        marked_exit_fee = (
            quantity * marked_exit_fill * self._config.taker_fee_rate
        )
        marked_gross_pnl = (
            quantity
            * direction.multiplier
            * (marked_exit_fill - entry_fill)
        )
        marked_net_pnl = marked_gross_pnl - entry_fee - marked_exit_fee
        marked_exit_slippage_cost = quantity * abs(
            marked_exit_fill - boundary_candle.close
        )
        transitions.append(
            StateTransition(
                event="PARTITION_BOUNDARY_MARK",
                event_time=boundary_time,
                state=TradeState.OPEN_AT_PARTITION_BOUNDARY,
                active_stop=active_stop,
                favorable_extreme=favorable_extreme,
            )
        )
        return SimulatedTrade(
            candidate=candidate,
            trailing_atr_multiplier=trailing_atr_multiplier,
            final_state=TradeState.OPEN_AT_PARTITION_BOUNDARY,
            entry_time=entry_candle.open_time,
            entry_open=entry_candle.open,
            entry_fill=entry_fill,
            structural_stop=stop,
            initial_risk_per_unit=initial_risk_per_unit,
            risk_usdt=risk_usdt,
            quantity=quantity,
            entry_notional_usdt=entry_notional,
            entry_fee_usdt=entry_fee,
            entry_slippage_cost_usdt=entry_slippage_cost,
            activation_price=activation_price,
            breakeven_trigger=be_trigger,
            activation_time=activation_time,
            position_review_time=position_review_time,
            final_active_stop=active_stop,
            favorable_extreme=favorable_extreme,
            exit_time=None,
            exit_trigger_stop=None,
            exit_base_fill=None,
            exit_fill=None,
            exit_fee_usdt=None,
            exit_slippage_cost_usdt=None,
            gross_pnl_usdt=None,
            net_pnl_usdt=None,
            realized_r=None,
            boundary_time=boundary_time,
            boundary_close=boundary_candle.close,
            marked_exit_fill=marked_exit_fill,
            marked_exit_fee_usdt=marked_exit_fee,
            marked_exit_slippage_cost_usdt=marked_exit_slippage_cost,
            marked_gross_pnl_usdt=marked_gross_pnl,
            marked_net_pnl_usdt=marked_net_pnl,
            marked_r=marked_net_pnl / risk_usdt,
            holding_bars=len(in_sample_candles) - entry_index,
            transitions=tuple(transitions),
        )
