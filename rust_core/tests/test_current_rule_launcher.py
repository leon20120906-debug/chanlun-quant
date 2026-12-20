from __future__ import annotations

import importlib.util
import ast
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


REPO = Path(__file__).resolve().parents[2]
RUST = REPO / "rust_core"


def _load_verifier():
    path = RUST / "scripts" / "verify_mt5_runtime.py"
    spec = importlib.util.spec_from_file_location("current_rule_runtime_verifier", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generic_config_is_unpinned_and_legacy_config_is_rejected() -> None:
    verifier = _load_verifier()
    current = json.loads(
        (RUST / "config" / "mt5_sync.18.json").read_text(encoding="utf-8")
    )
    legacy = json.loads(
        (RUST / "config" / "mt5_sync.v24_18.json").read_text(encoding="utf-8")
    )
    assert verifier.validate_config(current) == []
    assert any(
        "version-locked config profile" in error
        for error in verifier.validate_config(legacy)
    )


def test_all_entry_points_use_current_config_and_fresh_cycle_processes() -> None:
    generic_cmd = (REPO / "run_mt5_sync_18_half_hourly.cmd").read_text(
        encoding="utf-8"
    )
    legacy_cmd = (REPO / "run_mt5_sync_v24_18_half_hourly.cmd").read_text(
        encoding="utf-8"
    )
    helper = (RUST / "scripts" / "start_mt5_runtime.ps1").read_text(
        encoding="utf-8"
    )
    verifier = (RUST / "scripts" / "verify_mt5_runtime.py").read_text(
        encoding="utf-8"
    )

    assert "config\\mt5_sync.18.json" in generic_cmd
    assert "mt5_sync.v24_18.json" not in generic_cmd
    assert "run_mt5_sync_18_half_hourly.cmd" in legacy_cmd
    assert "--run-once" in helper
    assert "verify_mt5_runtime.py" in helper
    assert "Show-WaitCountdown -Milliseconds ($effectiveRest * 1000)" in helper
    assert "[Math]::Pow(2, $count - 1)" in helper
    assert "CHAN_EXPECTED_ALGORITHM_REVISION" in helper
    assert "CHAN_EXPECTED_RULE_VERSION" in helper
    assert "module is not production delivery/src" in verifier
    assert "EXPECTED_RULE_VERSION" in verifier
    assert "EXPECTED_ALGORITHM_REVISION" not in verifier
    assert 'set "CHAN_PENDING_WINDOW_L2_COUNT=2"' in generic_cmd
    assert "if not defined CHAN_PENDING_WINDOW_L2_COUNT" not in generic_cmd
    for name, target in (
        ("run_once.cmd", "run_mt5_sync_18_once.cmd"),
        ("run_half_hourly.cmd", "run_mt5_sync_18_half_hourly.cmd"),
    ):
        compat = (RUST / name).read_text(encoding="utf-8")
        assert target in compat
        assert "run_mt5_periodic_sync.py" not in compat
        assert "exit /b %EXIT_CODE%" in compat


def test_preflight_rejects_other_rule_versions() -> None:
    verifier = _load_verifier()
    revision = "sha256:" + "a" * 64
    assert verifier.validate_rule_identity(verifier.EXPECTED_RULE_VERSION, revision) == []
    for wrong in ("", "ver9_legal_whole_priority_v42_origin_prefix_reverse_third_bsp_guard"):
        assert any("RULE_VERSION must equal" in error for error in verifier.validate_rule_identity(wrong, revision))
    assert verifier.validate_rule_identity(verifier.EXPECTED_RULE_VERSION, "stale")


def test_compat_launchers_reject_overrides_instead_of_running_all_symbols() -> None:
    entries = [RUST / name for name in ("run_once.cmd", "run_half_hourly.cmd")]
    entries += [REPO / name for name in (
        "run_mt5_sync_18_once.cmd", "run_mt5_sync_18_half_hourly.cmd",
        "run_mt5_sync_v24_18_once.cmd", "run_mt5_sync_v24_18_half_hourly.cmd",
    )]
    for entry in entries:
        result = subprocess.run(
            ["cmd", "/d", "/c", str(entry), "--symbols", "EURUSD"],
            cwd=REPO, capture_output=True, text=True,
        )
        assert result.returncode == 2
        assert "does not accept CLI overrides" in result.stdout


def test_broker_identity_stays_separate_from_isolated_publication(monkeypatch, tmp_path: Path) -> None:
    _load_verifier()
    import mt5_sync_engine as engine
    from mt5_sync_support import mt5_broker as broker

    terminal = tmp_path / "terminal" / "MQL5" / "Files"
    output = tmp_path / "shadow"
    captured = {}
    def make_broker(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(stop=lambda: None, cleanup_stage_files=lambda **kw: {})
    def run_jobs(jobs, *args, **kwargs):
        assert all(job["mt5_dir"] == str(output) for job in jobs)
        return [dict(status="ok", symbol=job["symbol"], base_level=job["base_level"]) for job in jobs]
    monkeypatch.setattr(broker, "Mt5BrokerSupervisor", make_broker)
    monkeypatch.setattr(engine, "_run_jobs_supervised", run_jobs)
    for source_dir, expected in ((None, output), (terminal, terminal)):
        engine.run_cycle(
            symbols=["EURUSD"], base_levels=["1M"], output_dir=tmp_path / "local",
            mt5_dir=output, rust_bin="unused", window_days=40, overlap_days=5,
            fetch_chunk_days=14, max_depth=2, start_date="2025-01-01", end_date="",
            max_workers=1, broker_enabled=True, broker_mt5_files_dir=source_dir,
        )
        assert captured["mt5_files_dir"] == expected
    real_info = SimpleNamespace(terminal_info=lambda: SimpleNamespace(data_path=str(terminal.parents[1])))
    broker._validate_terminal_files_dir(real_info, terminal)
    with pytest.raises(broker.Mt5BrokerError, match="terminal files mismatch"):
        broker._validate_terminal_files_dir(real_info, output)


def test_helper_parses_and_real_preflight_reads_production_delivery() -> None:
    helper = RUST / "scripts" / "start_mt5_runtime.ps1"
    parser_command = (
        "$e=$null;$t=$null;"
        f"[System.Management.Automation.Language.Parser]::ParseFile('{helper}',[ref]$t,[ref]$e)"
        "|Out-Null;if($e.Count){$e|ForEach-Object{$_.ToString()};exit 1}"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", parser_command],
        check=True,
        cwd=REPO,
    )
    completed = subprocess.run(
        [
            sys.executable,
            "-B",
            str(RUST / "scripts" / "verify_mt5_runtime.py"),
            "--config",
            str(RUST / "config" / "mt5_sync.18.json"),
            "--rust-bin",
            str(RUST / "target" / "release" / "seg_runner.exe"),
        ],
        check=True,
        cwd=REPO,
        text=True,
        encoding="utf-8",
        capture_output=True,
    )
    result = json.loads(completed.stdout)
    assert result["passed"] is True
    assert Path(result["rule_module"]).is_relative_to(REPO / "delivery" / "src")
    assert Path(result["delivery_module"]).is_relative_to(REPO / "delivery" / "src")


def test_scheduler_only_stops_for_current_contract_failure(tmp_path: Path) -> None:
    helper = RUST / "scripts" / "start_mt5_runtime.ps1"
    proof_path = tmp_path / "proof.json"
    script = tmp_path / "check.ps1"
    script.write_text(
        "$ErrorActionPreference='Stop'\n"
        "$tokens=$null;$errors=$null\n"
        f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{helper}',[ref]$tokens,[ref]$errors)\n"
        "$fn=$ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Test-DeterministicCycleFailure'},$true)\n"
        "Invoke-Expression $fn.Extent.Text\n"
        f"$proofPath='{proof_path}'\n"
        "$proof=@{scheduler_launch_token='fresh';runner_pid=123;scheduler_cycle_index=7;cycle_failure_class='deterministic_contract'}\n"
        "$proof | ConvertTo-Json | Set-Content -LiteralPath $proofPath -Encoding UTF8\n"
        "if (-not (Test-DeterministicCycleFailure $proofPath 'fresh' 123 7)) {throw 'current failure ignored'}\n"
        "if (Test-DeterministicCycleFailure $proofPath 'stale' 123 7) {throw 'stale token accepted'}\n"
        "if (Test-DeterministicCycleFailure $proofPath 'fresh' 124 7) {throw 'wrong pid accepted'}\n"
        "if (Test-DeterministicCycleFailure $proofPath 'fresh' 123 8) {throw 'wrong cycle accepted'}\n"
        "$proof.cycle_failure_class='';$proof | ConvertTo-Json | Set-Content -LiteralPath $proofPath -Encoding UTF8\n"
        "if (Test-DeterministicCycleFailure $proofPath 'fresh' 123 7) {throw 'transient failure stopped'}\n",
        encoding="utf-8-sig",
    )
    subprocess.run(["powershell", "-NoProfile", "-File", str(script)], check=True, cwd=REPO)


def test_scheduler_fixed_rest_override(tmp_path: Path, monkeypatch) -> None:
    helper = RUST / "scripts" / "start_mt5_runtime.ps1"
    config = tmp_path / "config.json"
    config.write_text('{"rest_between_cycles_seconds":60}', encoding="utf-8")
    script = tmp_path / "fixed_rest.ps1"
    script.write_text(
        "$ErrorActionPreference='Stop'\n"
        "$tokens=$null;$errors=$null\n"
        f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{helper}',[ref]$tokens,[ref]$errors)\n"
        "if($errors.Count){throw 'scheduler syntax error'}\n"
        "$fn=$ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Get-RestSeconds'},$true)\n"
        "Invoke-Expression $fn.Extent.Text\n"
        f"$config='{config}'\n"
        "$env:MT5_REST_BETWEEN_CYCLES_SECONDS=$null\n"
        "if((Get-RestSeconds $config) -ne 60){throw 'config fallback changed'}\n"
        "foreach($seconds in @(900,1800)){\n"
        "  $env:MT5_REST_BETWEEN_CYCLES_SECONDS=[string]$seconds\n"
        "  if((Get-RestSeconds $config) -ne $seconds){throw 'fixed rest ignored'}\n"
        "}\n"
        "$env:MT5_REST_BETWEEN_CYCLES_SECONDS='60'\n"
        "$rejected=$false\n"
        "try{$null=Get-RestSeconds $config}catch{$rejected=$true}\n"
        "if(-not $rejected){throw 'invalid override accepted'}\n",
        encoding="utf-8-sig",
    )
    subprocess.run(["powershell", "-NoProfile", "-File", str(script)], check=True, cwd=REPO)

    # Execute only the runner's real interval selection and display functions;
    # do not start its broker, workers, or publication path.
    runner = ast.parse((RUST / "scripts" / "run_mt5_periodic_sync.py").read_text(encoding="utf-8-sig"))
    functions = [node for node in runner.body if isinstance(node, ast.FunctionDef)
                 and node.name in ("_normalize_rest_between_cycles_seconds", "_format_duration_text")]
    main = next(node for node in runner.body if isinstance(node, ast.FunctionDef) and node.name == "main")
    setting = next(node for node in ast.walk(main) if isinstance(node, ast.Assign)
                   and any(isinstance(target, ast.Name) and target.id == "rest_seconds" for target in node.targets))
    code = compile(ast.Module(body=functions + [setting], type_ignores=[]), "runner_rest", "exec")
    import os
    for seconds, display in ((900, "15:00"), (1800, "30:00")):
        monkeypatch.setenv("MT5_REST_BETWEEN_CYCLES_SECONDS", str(seconds))
        scope = dict(os=os, cfg={"rest_between_cycles_seconds": 60}, DEFAULT_REST_BETWEEN_CYCLES_SECONDS=1800)
        exec(code, scope)
        assert scope["rest_seconds"] == seconds
        assert scope["_format_duration_text"](seconds) == display


def test_cycle_rule_snapshot_and_scheduler_recovery_contract(tmp_path: Path) -> None:
    """Keep one cycle on one rule copy and keep every symbol in the next cycle."""
    helper = RUST / "scripts" / "start_mt5_runtime.ps1"
    helper_text = helper.read_text(encoding="utf-8-sig")
    fake_repo = tmp_path / "repo"
    live_package = fake_repo / "delivery" / "src" / "chan_recursive_engine"
    snapshot = fake_repo / "artifacts" / "mt5_sync" / "logs" / (
        ".rule_src_" + "1" * 32
    )
    live_package.mkdir(parents=True)
    (live_package / "__init__.py").write_text("", encoding="utf-8")
    (live_package / "production_api.py").write_text(
        "REVISION = 'before-copy'\n", encoding="utf-8"
    )

    # Execute the production PowerShell snapshot functions against an isolated
    # package. No broker, runtime lock, production state, or MT5 file is used.
    snapshot_script = tmp_path / "snapshot.ps1"
    snapshot_script.write_text(
        "$ErrorActionPreference='Stop'\n"
        "$tokens=$null;$errors=$null\n"
        f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{helper}',[ref]$tokens,[ref]$errors)\n"
        "if($errors.Count){throw 'scheduler syntax error'}\n"
        "foreach($name in @('Get-RuleSourceHashes','New-CycleRuleSource')){\n"
        "  $fn=$ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)\n"
        "  if($null -eq $fn){throw \"missing function $name\"}\n"
        "  Invoke-Expression $fn.Extent.Text\n"
        "}\n"
        f"New-CycleRuleSource '{fake_repo / 'delivery' / 'src'}' '{snapshot}'\n",
        encoding="utf-8-sig",
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-File", str(snapshot_script)],
        check=True,
        cwd=REPO,
    )
    (live_package / "production_api.py").write_text(
        "REVISION = 'after-copy'\n", encoding="utf-8"
    )
    probe = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            (
                "import os,sys;from pathlib import Path;"
                f"sys.path.insert(0,{str(RUST / 'src')!r});"
                f"os.environ['CHAN_MT5_CYCLE_DELIVERY_SRC']={str(snapshot)!r};"
                "from mt5_rule_source import activate_mt5_rule_source;"
                f"activate_mt5_rule_source(Path({str(fake_repo)!r}));"
                "from chan_recursive_engine.production_api import REVISION;print(REVISION)"
            ),
        ],
        check=True,
        cwd=REPO,
        text=True,
        encoding="utf-8",
        capture_output=True,
    )
    assert probe.stdout.strip() == "before-copy"

    # Execute the coordinator's outcome and dispatch statements without a broker.
    ast_probe = tmp_path / "scheduler_contract.ps1"
    ast_probe.write_text(
        "$ErrorActionPreference='Stop'\n"
        "$tokens=$null;$errors=$null\n"
        f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{helper}',[ref]$tokens,[ref]$errors)\n"
        "if($errors.Count){throw 'scheduler syntax error'}\n"
        "$identityIf=$ast.Find({param($node) $node -is [System.Management.Automation.Language.IfStatementAst] -and $node.Extent.Text -match '^if \\(\\$previousRuleIdentity.*-cne.*\\$ruleIdentity\\)'},$true)\n"
        "$driftIf=$ast.Find({param($node) $node -is [System.Management.Automation.Language.IfStatementAst] -and $node.Extent.Text -match '^if \\(\\$sourceDrift\\)'},$true)\n"
        "$select=$ast.Find({param($node) $node -is [System.Management.Automation.Language.AssignmentStatementAst] -and $node.Left.Extent.Text -eq '$cycleSymbols'},$true).Extent.Text\n"
        "if($null -eq $identityIf -or $null -eq $driftIf -or -not $select){throw 'scheduler branch missing'}\n"
        "$driftBody=($driftIf.Clauses[0].Item2.Statements | ForEach-Object {$_.Extent.Text}) -join [Environment]::NewLine\n"
        "$ordinaryBody=($driftIf.Clauses[1].Item2.Statements | ForEach-Object {$_.Extent.Text}) -join [Environment]::NewLine\n"
        "function Write-SchedulerStatus([string]$message){}\n"
        "$configuredSymbols=@(1..18 | ForEach-Object {\"S$_\"})\n"
        "$preflight=[pscustomobject]@{symbols=$configuredSymbols}\n"
        "$quarantinedSymbols=@{};$retrySymbols=@();$transientRetryCounts=@{};$continuationCursors=@{}\n"
        "$waitingSymbols=@{};$marketFrontierBlockedSymbols=@{};$MARKET_FRONTIER_BLOCKED='market_frontier_blocked'\n"
        "$cycle=1;$sourceDriftRetries=0;$sourceDrift=$true\n"
        "$cycleResult=[pscustomobject]@{cycle_failure_class='runtime_source_drift';results=@();failed_jobs=@()}\n"
        "Invoke-Expression $driftBody\n"
        "if($sourceDriftRetries -ne 1){throw 'source drift was not scheduled for retry'}\n"
        "$bounded=$false;try{Invoke-Expression $driftBody}catch{$bounded=$true}\n"
        "if(-not $bounded){throw 'repeated source drift was not bounded'}\n"
        "$previousRuleIdentity='same';$ruleIdentity='same'\n"
        "foreach($class in @('unknown','deterministic_contract','transient_broker_or_io','timeout_or_budget','market_frontier_blocked')){\n"
        "  $failedJobs=@([pscustomobject]@{symbol='S18';failure_class=$class;resumable=$true;checkpoint_progress=@{checkpoint_identity='input';resume_cursor='input:1'}})\n"
        "  $cycleResult=[pscustomobject]@{cycle_failure_class=$class;results=@();failed_jobs=$failedJobs}\n"
        "  $waitingJobs=@();$waitingNames=@();$failedNames=@('S18');$legacyMarketFrontierNames=@()\n"
        "  Invoke-Expression $ordinaryBody\n"
        "  Invoke-Expression $identityIf.Extent.Text;Invoke-Expression $select\n"
        "  if(($cycleSymbols -join ',') -ne ($configuredSymbols -join ',')){throw ('after {0}, selected {1} of 18 symbols' -f $class,$cycleSymbols.Count)}\n"
        "}\n"
        "$ruleIdentity='changed'\n"
        "Invoke-Expression $identityIf.Extent.Text;Invoke-Expression $select\n"
        "if(($cycleSymbols -join ',') -ne ($configuredSymbols -join ',')){throw 'rule change lost configured symbols'}\n",
        encoding="utf-8-sig",
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-File", str(ast_probe)],
        check=True,
        cwd=REPO,
    )

    sys.path.insert(0, str(RUST / "src"))
    try:
        from mt5_sync_support.failure_classification import (
            RUNTIME_SOURCE_DRIFT,
            classify_failure,
        )

        assert classify_failure(
            "sidepath source revision does not match launcher preflight: expected a, loaded b",
            exception_type="RuntimeError",
        ) == RUNTIME_SOURCE_DRIFT
        assert classify_failure(
            "one symbol has a genuine analysis failure",
            exception_type="RuntimeError",
        ) == "unknown"
    finally:
        sys.path.remove(str(RUST / "src"))
