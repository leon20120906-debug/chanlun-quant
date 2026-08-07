from __future__ import annotations

from . import core as _core
from . import job as _job
from . import cycle as _cycle
from .contracts import validate_mt5_json_contracts

globals().update({name: getattr(_core, name) for name in dir(_core) if not name.startswith("__")})
globals().update({name: getattr(_job, name) for name in dir(_job) if not name.startswith("__")})
globals().update({name: getattr(_cycle, name) for name in dir(_cycle) if not name.startswith("__")})


def _build_parser(defaults: dict[str, Any] | None = None) -> argparse.ArgumentParser:
    config_defaults = defaults or {}
    parser = argparse.ArgumentParser(
        prog="chan-recursive-mt5-sync",
        description="Fetch MT5 bars in overlapping windows, merge JSON chunks, analyze L0/L1/L2, and refresh MT5 files.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(str(config_defaults.get("config_path") or DEFAULT_CONFIG_PATH)),
        help="optional JSON config file for fixed MT5 sync defaults",
    )
    parser.add_argument(
        "--symbols",
        nargs="*",
        default=config_defaults.get("symbols"),
        help="symbol list; defaults to the configured MT5 basket",
    )
    parser.add_argument(
        "--base-levels",
        nargs="*",
        default=config_defaults.get("base_levels") or DEFAULT_BASE_LEVELS,
        help="base levels, default: 1M",
    )
    parser.add_argument("--start-date", type=str, default=str(config_defaults.get("start_date") or DEFAULT_START_DATE))
    parser.add_argument("--end-date", type=str, default=str(config_defaults.get("end_date") or ""))
    parser.add_argument("--window-days", type=int, default=int(config_defaults.get("window_days", DEFAULT_WINDOW_DAYS)))
    parser.add_argument(
        "--overlap-days",
        type=int,
        default=int(config_defaults.get("overlap_days", DEFAULT_WINDOW_OVERLAP_DAYS)),
    )
    parser.add_argument(
        "--fetch-chunk-days",
        type=int,
        default=int(config_defaults.get("fetch_chunk_days", DEFAULT_FETCH_CHUNK_DAYS)),
    )
    parser.add_argument("--max-depth", type=int, default=int(config_defaults.get("max_depth", DEFAULT_MAX_DEPTH)))
    parser.add_argument(
        "--recent-l2-segment-count",
        type=int,
        default=int(config_defaults.get("recent_l2_segment_count", DEFAULT_RECENT_L2_SEGMENT_COUNT)),
    )
    parser.add_argument(
        "--incremental-enabled",
        type=str,
        choices=("true", "false"),
        default="true" if bool(config_defaults.get("incremental_enabled", DEFAULT_INCREMENTAL_ENABLED)) else "false",
    )
    parser.add_argument(
        "--incremental-tail-l2-segment-count",
        type=int,
        default=int(
            config_defaults.get(
                "incremental_tail_l2_segment_count",
                DEFAULT_INCREMENTAL_TAIL_L2_SEGMENT_COUNT,
            )
        ),
    )
    parser.add_argument(
        "--incremental-warmup-days",
        type=int,
        default=int(config_defaults.get("incremental_warmup_days", DEFAULT_INCREMENTAL_WARMUP_DAYS)),
    )
    parser.add_argument(
        "--recursive-refinement-enabled",
        type=str,
        choices=("true", "false"),
        default=(
            "true"
            if bool(config_defaults.get("recursive_refinement_enabled", DEFAULT_RECURSIVE_REFINEMENT_ENABLED))
            else "false"
        ),
        help="enable recursive complex-group refinement (default: true)",
    )
    parser.add_argument("--max-workers", type=int, default=int(config_defaults.get("max_workers", DEFAULT_MAX_WORKERS)))
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(str(config_defaults.get("output_dir") or DEFAULT_OUTPUT_DIR)),
    )
    parser.add_argument(
        "--mt5-files-dir",
        type=Path,
        default=Path(str(config_defaults.get("mt5_files_dir") or DEFAULT_MT5_FILES_DIR)),
    )
    parser.add_argument(
        "--l0-input",
        type=str,
        default=str(config_defaults.get("l0_input_path") or ""),
        help="optional L0 segments JSON file or directory (per-symbol files) to bypass recursive L0 extraction",
    )
    parser.add_argument(
        "--run-interval-seconds",
        type=int,
        default=int(config_defaults.get("run_interval_seconds", DEFAULT_RUN_INTERVAL_SECONDS)),
    )
    parser.add_argument(
        "--signal-push-enabled",
        type=str,
        choices=("true", "false"),
        default="true" if bool(config_defaults.get("signal_push_enabled", DEFAULT_SIGNAL_PUSH_ENABLED)) else "false",
        help="enable Telegram push for MT5 BSP signals after each completed cycle",
    )
    parser.add_argument(
        "--signal-push-config",
        type=Path,
        default=Path(str(config_defaults.get("signal_push_config_path") or DEFAULT_SIGNAL_PUSH_CONFIG_PATH)),
        help="JSON config for MT5 signal Telegram push",
    )
    parser.add_argument(
        "--console-mode",
        choices=("auto", "pretty", "json", "quiet"),
        default="auto",
        help="console output mode; auto=pretty on tty, json otherwise",
    )
    parser.add_argument(
        "--validate-mt5-json-contracts",
        type=str,
        choices=("true", "false"),
        default=str(config_defaults.get("validate_mt5_json_contracts", "false")).strip().lower(),
        help="validate that every requested symbol wrote all MQ5 JSON contract files after each cycle",
    )
    parser.add_argument("--run-once", action="store_true", help="run one sync cycle and exit")
    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    bootstrap = argparse.ArgumentParser(add_help=False)
    bootstrap.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    bootstrap_args, _ = bootstrap.parse_known_args(raw_argv)

    config_defaults: dict[str, Any] = {}
    config_path = Path(bootstrap_args.config)
    if config_path.exists():
        config_defaults = load_mt5_sync_config(config_path)
    elif "--config" in raw_argv:
        raise FileNotFoundError(f"mt5 sync config not found: {config_path}")

    parser = _build_parser(config_defaults)
    args = parser.parse_args(raw_argv)

    symbols = _parse_list_args(args.symbols, default=DEFAULT_SYMBOLS)
    base_levels = [item.upper() for item in _parse_list_args(args.base_levels, default=DEFAULT_BASE_LEVELS)]
    run_interval_seconds = max(1, int(args.run_interval_seconds))
    incremental_enabled = str(args.incremental_enabled).strip().lower() == "true"
    recursive_refinement_enabled = str(args.recursive_refinement_enabled).strip().lower() == "true"
    signal_push_enabled = str(args.signal_push_enabled).strip().lower() == "true"
    validate_contracts_enabled = str(args.validate_mt5_json_contracts).strip().lower() == "true"
    console_mode = _resolve_console_mode(str(args.console_mode), stdout_is_tty=sys.stdout.isatty())
    cycle_index = 0
    effective_workers = min(max(1, int(args.max_workers)), max(1, len(symbols) * len(base_levels)))

    def _run_once() -> dict[str, Any]:
        nonlocal cycle_index
        cycle_index += 1

        if console_mode == "pretty":
            _print_cycle_start_banner(
                cycle_index=cycle_index,
                symbols=symbols,
                base_levels=base_levels,
                output_dir=Path(args.output_dir),
                run_interval_seconds=run_interval_seconds,
                max_workers=effective_workers,
                incremental_enabled=bool(incremental_enabled),
                incremental_tail_l2_segment_count=int(args.incremental_tail_l2_segment_count),
                incremental_warmup_days=int(args.incremental_warmup_days),
            )

        def _progress_callback(event: dict[str, Any]) -> None:
            if console_mode != "pretty":
                return
            _print_job_progress_line(
                result=dict(event.get("result") or {}),
                completed=int(event.get("completed") or 0),
                total=int(event.get("total") or 0),
            )

        manifest = run_mt5_sync_cycle(
            symbols=symbols,
            base_levels=base_levels,
            start_date=str(args.start_date),
            end_date=str(args.end_date),
            output_root=args.output_dir,
            mt5_files_dir=args.mt5_files_dir,
            l0_input_path=(str(args.l0_input).strip() or None),
            window_days=int(args.window_days),
            overlap_days=int(args.overlap_days),
            fetch_chunk_days=int(args.fetch_chunk_days),
            max_depth=int(args.max_depth),
            recent_l2_segment_count=int(args.recent_l2_segment_count),
            incremental_enabled=bool(incremental_enabled),
            incremental_tail_l2_segment_count=int(args.incremental_tail_l2_segment_count),
            incremental_warmup_days=int(args.incremental_warmup_days),
            recursive_refinement_enabled=bool(recursive_refinement_enabled),
            max_workers=effective_workers,
            progress_callback=_progress_callback if console_mode == "pretty" else None,
        )
        _apply_signal_push_to_cycle_manifest(
            manifest=manifest,
            enabled=bool(signal_push_enabled),
            config_path=args.signal_push_config,
        )
        if validate_contracts_enabled:
            contract_validation = validate_mt5_json_contracts(
                files_dir=manifest["requested"]["resolved_mt5_files_dir"],
                symbols=symbols,
                base_levels=base_levels,
            )
            manifest["mt5_json_contract_validation"] = contract_validation
            if not bool(contract_validation.get("ok")):
                manifest["summary"]["failure_count"] = int(manifest["summary"].get("failure_count") or 0) + 1
                manifest["summary"]["contract_failure_count"] = int(contract_validation.get("error_count") or 0)
            if manifest.get("manifest_path"):
                write_json_atomic(Path(str(manifest["manifest_path"])), manifest, ensure_ascii=False, indent=2)
            if manifest.get("latest_manifest_path"):
                write_json_atomic(Path(str(manifest["latest_manifest_path"])), manifest, ensure_ascii=False, indent=2)
        return manifest

    if args.run_once:
        manifest = _run_once()
        if console_mode == "pretty":
            _print_cycle_finish_banner(cycle_index=cycle_index, manifest=manifest, sleep_seconds=None, run_once=True)
        elif console_mode == "json":
            print(json.dumps(manifest, ensure_ascii=False))
        return 0 if int(manifest["summary"]["failure_count"]) == 0 else 1

    while True:
        manifest = _run_once()
        sleep_seconds = run_interval_seconds
        if console_mode == "pretty":
            _print_cycle_finish_banner(
                cycle_index=cycle_index,
                manifest=manifest,
                sleep_seconds=sleep_seconds,
                run_once=False,
            )
        elif console_mode == "json":
            print(json.dumps(manifest, ensure_ascii=False))
        time.sleep(sleep_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
