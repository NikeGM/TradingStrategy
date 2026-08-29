from datetime import UTC, datetime
from decimal import Decimal

import pytest

from trading_strategy import cli
from trading_strategy.market_data.service import SymbolSyncResult, SyncReport
from trading_strategy.market_data.validator import (
    SymbolValidationReport,
    ValidationReport,
    format_symbol_validation,
)
from trading_strategy.research.domain import DataPartition, Direction, ResearchDataError
from trading_strategy.research.reports import ArtifactPaths
from trading_strategy.research.service import BreakoutStudyRun
from trading_strategy.research.simulation import (
    BreakoutSimulationResult,
    SimulationVariantResult,
)
from trading_strategy.research.simulation_reports import SimulationArtifactPaths
from trading_strategy.research.simulation_service import BreakoutSimulationRun
from trading_strategy.research.study import BreakoutStudyResult


def _sync_report(*, success: bool = True) -> SyncReport:
    return SyncReport(
        results=(
            SymbolSyncResult(
                symbol="BTCUSDT",
                start=datetime(2026, 1, 1, tzinfo=UTC),
                end=datetime(2026, 1, 2, tzinfo=UTC),
                fetched=2,
                received=2 if success else 0,
                written=1 if success else 0,
                unchanged=1 if success else 0,
                success=success,
                error=None if success else "safe failure",
            ),
        )
    )


def _validation_report(*, valid: bool = True) -> ValidationReport:
    return ValidationReport(
        results=(
            SymbolValidationReport(
                symbol="BTCUSDT",
                row_count=2,
                min_open_time=datetime(2026, 1, 1, tzinfo=UTC),
                max_open_time=datetime(2026, 1, 1, 4, tzinfo=UTC),
                gap_count=0 if valid else 1,
                error_count=0 if valid else 1,
                error_examples=() if valid else ("time_sequence: missing candle",),
            ),
        )
    )


def test_sync_cli_selects_one_configured_symbol_and_returns_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    selected: list[tuple[str, ...]] = []

    def fake_sync(_config: object, symbols: tuple[str, ...]) -> SyncReport:
        selected.append(symbols)
        return _sync_report()

    monkeypatch.setattr(cli, "run_market_data_sync", fake_sync)

    exit_code = cli.main(["market-data", "sync", "--symbol", "BTCUSDT"])

    assert exit_code == 0
    assert selected == [("BTCUSDT",)]
    output = capsys.readouterr().out
    assert "BTCUSDT OK" in output
    assert "TOTAL OK" in output


def test_sync_cli_uses_complete_universe_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    selected: list[tuple[str, ...]] = []

    def fake_sync(_config: object, symbols: tuple[str, ...]) -> SyncReport:
        selected.append(symbols)
        return _sync_report()

    monkeypatch.setattr(cli, "run_market_data_sync", fake_sync)

    assert cli.main(["market-data", "sync"]) == 0
    assert len(selected[0]) == 12


def test_sync_cli_returns_one_for_partial_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        cli, "run_market_data_sync", lambda _config, _symbols: _sync_report(success=False)
    )

    assert cli.main(["market-data", "sync"]) == 1
    assert "TOTAL FAILED" in capsys.readouterr().out


def test_cli_rejects_symbol_outside_config_without_running_command(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        cli,
        "run_market_data_sync",
        lambda _config, _symbols: pytest.fail("sync must not run"),
    )

    assert cli.main(["market-data", "sync", "--symbol", "NOTUSDT"]) == 1
    assert "not present in configured universe" in caplog.text


@pytest.mark.parametrize(("valid", "exit_code"), [(True, 0), (False, 1)])
def test_validate_cli_formats_report_and_returns_stable_exit_code(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    valid: bool,
    exit_code: int,
) -> None:
    monkeypatch.setattr(
        cli,
        "run_market_data_validation",
        lambda _config, _symbols: _validation_report(valid=valid),
    )

    assert cli.main(["market-data", "validate", "--symbol", "BTCUSDT"]) == exit_code
    output = capsys.readouterr().out
    assert f"TOTAL {'VALID' if valid else 'INVALID'}" in output


def test_validation_formatter_limits_output_to_structured_examples() -> None:
    result = _validation_report(valid=False).results[0]

    line = format_symbol_validation(result)

    assert line.startswith("BTCUSDT INVALID rows=2")
    assert "gaps=1 errors=1" in line
    assert "time_sequence: missing candle" in line


def test_argparse_usage_error_is_two() -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["market-data"])

    assert exc_info.value.code == 2


def _research_run(output_dir) -> BreakoutStudyRun:
    return BreakoutStudyRun(
        result=BreakoutStudyResult(
            symbols=("BTCUSDT",),
            partitions=(
                DataPartition(
                    symbol="BTCUSDT",
                    in_sample_count=700,
                    in_sample_start=datetime(2025, 1, 1, tzinfo=UTC),
                    in_sample_end=datetime(2025, 11, 30, 20, tzinfo=UTC),
                    out_of_sample_count=100,
                    out_of_sample_start=datetime(2025, 12, 1, tzinfo=UTC),
                    out_of_sample_end=datetime(2025, 12, 17, 12, tzinfo=UTC),
                    warmup_rows=540,
                    horizon_excluded_rows=84,
                    eligible_signal_rows=76,
                ),
            ),
            long_events=(),
            short_events=(),
            rejections=(),
        ),
        artifacts=ArtifactPaths(output_dir=output_dir),
    )


def test_research_cli_selects_symbol_output_dir_and_does_not_construct_bybit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    selected: list[tuple[tuple[str, ...], object]] = []

    def fake_research(_config, symbols, output_dir):
        selected.append((tuple(symbols), output_dir))
        return _research_run(output_dir)

    class ForbiddenBybitClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pytest.fail("research CLI must not construct a Bybit client")

    monkeypatch.setattr(cli, "run_breakout_research", fake_research)
    monkeypatch.setattr(cli, "BybitPublicClient", ForbiddenBybitClient)
    output_dir = tmp_path / "reports"

    exit_code = cli.main(
        [
            "research",
            "breakout-study",
            "--symbol",
            "BTCUSDT",
            "--output-dir",
            str(output_dir),
        ]
    )

    assert exit_code == 0
    assert selected == [(('BTCUSDT',), output_dir)]
    output = capsys.readouterr().out
    assert "OOS SEALED cutoff=2025-12-01T00:00:00+00:00" in output
    assert "LONG candidates=0 accepted=0 rejected=0" in output
    assert "performance=NOT_COMPUTED" in output


def test_research_cli_returns_one_without_creating_reports_on_safe_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    output_dir = tmp_path / "reports"

    def fail_research(_config, _symbols, _output_dir):
        raise ResearchDataError("sealed research cannot run")

    monkeypatch.setattr(cli, "run_breakout_research", fail_research)

    assert (
        cli.main(
            [
                "research",
                "breakout-study",
                "--output-dir",
                str(output_dir),
            ]
        )
        == 1
    )
    assert "sealed research cannot run" in caplog.text
    assert not output_dir.exists()


def _simulation_run(output_dir) -> BreakoutSimulationRun:
    variants = tuple(
        SimulationVariantResult(
            direction=direction,
            trailing_atr_multiplier=multiplier,
            trades=(),
        )
        for direction in (Direction.LONG, Direction.SHORT)
        for multiplier in (Decimal("2"), Decimal("2.5"), Decimal("3"))
    )
    return BreakoutSimulationRun(
        result=BreakoutSimulationResult(
            symbols=("BTCUSDT",),
            partitions=_research_run(output_dir).result.partitions,
            variants=variants,
        ),
        artifacts=SimulationArtifactPaths(
            output_dir=output_dir,
            names=("comparison.json", "manifest.json"),
        ),
    )


def test_simulation_cli_is_is_only_selects_output_and_never_constructs_bybit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    selected: list[tuple[tuple[str, ...], object]] = []

    def fake_simulation(_config, symbols, output_dir):
        selected.append((tuple(symbols), output_dir))
        return _simulation_run(output_dir)

    class ForbiddenBybitClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pytest.fail("simulation CLI must not construct a Bybit client")

    monkeypatch.setattr(cli, "run_breakout_simulation", fake_simulation)
    monkeypatch.setattr(cli, "BybitPublicClient", ForbiddenBybitClient)
    output_dir = tmp_path / "stage2" / "is"

    exit_code = cli.main(
        [
            "research",
            "simulate-breakout",
            "--partition",
            "in-sample",
            "--symbol",
            "BTCUSDT",
            "--output-dir",
            str(output_dir),
        ]
    )

    assert exit_code == 0
    assert selected == [(("BTCUSDT",), output_dir)]
    output = capsys.readouterr().out
    assert "IS ONLY" in output
    assert "OOS SEALED — NOT RUN" in output
    assert "LONG trailing_atr=2 accepted=0" in output


def test_simulation_cli_rejects_oos_partition_before_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        cli,
        "run_breakout_simulation",
        lambda *_args: pytest.fail("OOS simulation must not run before the gate"),
    )

    with pytest.raises(SystemExit) as exc_info:
        cli.main(
            [
                "research",
                "simulate-breakout",
                "--partition",
                "out-of-sample",
            ]
        )

    assert exc_info.value.code == 2
