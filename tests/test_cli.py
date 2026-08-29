from datetime import UTC, datetime

import pytest

from trading_strategy import cli
from trading_strategy.market_data.service import SymbolSyncResult, SyncReport
from trading_strategy.market_data.validator import (
    SymbolValidationReport,
    ValidationReport,
    format_symbol_validation,
)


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
