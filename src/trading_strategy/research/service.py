"""Application orchestration for the read-only breakout research command."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from trading_strategy.market_data.service import SessionFactory
from trading_strategy.market_data.validator import MarketDataValidator
from trading_strategy.research.domain import ResearchDataError
from trading_strategy.research.loader import ResearchDataLoader
from trading_strategy.research.reports import ArtifactPaths, write_reports
from trading_strategy.research.study import BreakoutStudy, BreakoutStudyResult
from trading_strategy.strategy_config import StrategyConfig


@dataclass(frozen=True, slots=True)
class BreakoutStudyRun:
    result: BreakoutStudyResult
    artifacts: ArtifactPaths


class BreakoutResearchService:
    """Validate, load, calculate, and publish without network or database writes."""

    def __init__(
        self, config: StrategyConfig, session_factory: SessionFactory
    ) -> None:
        self._config = config
        self._session_factory = session_factory

    def run(
        self, symbols: Sequence[str], output_dir: Path
    ) -> BreakoutStudyRun:
        validation = MarketDataValidator(
            self._config.market_data, self._session_factory
        ).validate(symbols)
        if not validation.valid:
            raise ResearchDataError(
                "market-data validation failed before research: "
                f"errors={validation.error_count} gaps={validation.gap_count}"
            )

        datasets = ResearchDataLoader(
            self._config.market_data,
            self._config.research.breakout,
            self._session_factory,
        ).load(symbols)
        result = BreakoutStudy(
            self._config.research.breakout, self._config.portfolio
        ).run(datasets)
        artifacts = write_reports(
            output_dir,
            result,
            self._config.research.breakout,
            self._config.portfolio,
        )
        return BreakoutStudyRun(result=result, artifacts=artifacts)
