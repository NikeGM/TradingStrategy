"""Read-only application orchestration for Stage 2 Phase A simulation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from trading_strategy.market_data.service import SessionFactory
from trading_strategy.market_data.validator import MarketDataValidator
from trading_strategy.research.domain import ResearchDataError
from trading_strategy.research.loader import ResearchDataLoader
from trading_strategy.research.simulation import (
    BreakoutSimulationResult,
    BreakoutTradeSimulator,
)
from trading_strategy.research.simulation_reports import (
    SimulationArtifactPaths,
    write_reports,
)
from trading_strategy.research.study import BreakoutStudy
from trading_strategy.strategy_config import StrategyConfig


@dataclass(frozen=True, slots=True)
class BreakoutSimulationRun:
    result: BreakoutSimulationResult
    artifacts: SimulationArtifactPaths


class BreakoutSimulationService:
    """Validate, load, reuse Stage 1, simulate IS, and publish without writes."""

    def __init__(
        self, config: StrategyConfig, session_factory: SessionFactory
    ) -> None:
        self._config = config
        self._session_factory = session_factory

    def run(
        self, symbols: Sequence[str], output_dir: Path
    ) -> BreakoutSimulationRun:
        validation = MarketDataValidator(
            self._config.market_data, self._session_factory
        ).validate(symbols)
        if not validation.valid:
            raise ResearchDataError(
                "market-data validation failed before simulation: "
                f"errors={validation.error_count} gaps={validation.gap_count}"
            )

        datasets = ResearchDataLoader(
            self._config.market_data,
            self._config.research.breakout,
            self._session_factory,
        ).load(symbols)
        stage1_result = BreakoutStudy(
            self._config.research.breakout, self._config.portfolio
        ).run(datasets)
        result = BreakoutTradeSimulator(
            self._config.research.simulation, self._config.portfolio
        ).run(datasets, stage1_result)
        artifacts = write_reports(
            output_dir,
            result,
            self._config.research.breakout,
            self._config.research.simulation,
            self._config.market_data,
            self._config.portfolio,
        )
        return BreakoutSimulationRun(result=result, artifacts=artifacts)
