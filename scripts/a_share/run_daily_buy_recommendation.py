"""Local, trading-day A-share 1B/3B daily entry using the existing scanner."""
from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("A股分析与推送已停用。")

import argparse
import json
import os
import shutil
import sys
import uuid
from datetime import datetime, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _paths import REPO_ROOT, RUST_CORE_ROOT, add_project_paths
add_project_paths()

from a_share.run_daily_recommendation import main as scan_main, resolve_daily_config
from a_share_scanner.production_runtime import RunLock, TradingCalendar, now_shanghai
from a_share_scanner.l0_end_observer import SCHEMA as L0_END_STATE_SCHEMA
from a_share_scanner.run_revision import (
    EXPECTED_RULE_VERSION,
    capture_run_revision,
    validate_current_run_revision,
)


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _stage_end_states(output: Path, previous_dir: Path | None) -> Path | None:
    """Build an immutable generation; the success pointer commits it with the report."""
    results_path = output/'scan_results.json'
    if not results_path.is_file():
        raise ValueError('成功日报缺少逐股票观察状态提案文件')
    results = json.loads(results_path.read_text(encoding='utf-8'))
    generation = output/'l0_end_state'
    generation.mkdir()
    if previous_dir is not None:
        for path in previous_dir.glob('*.json'):
            shutil.copyfile(path, generation/path.name)
    for row in results:
        if row.get('ok') is not True:
            continue
        proposal = row.get('l0_end_state_proposal')
        if not proposal:
            raise ValueError('成功股票缺少L0结束观察状态提案')
        symbol = str(row['symbol'])
        if (proposal.get('schema_version') != L0_END_STATE_SCHEMA
                or proposal.get('symbol') != symbol or proposal.get('replay') is not False):
            raise ValueError('L0结束观察状态提案绑定错误')
        _write_json(generation/(symbol.replace('.', '_')+'.json'), proposal)
    return generation.resolve()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='沪深A股每日一买、三买本地日报；强制不外发')
    parser.add_argument('--config', type=Path, default=RUST_CORE_ROOT/'config/a_share_daily_scanner.json')
    parser.add_argument('--calendar', type=Path, default=RUST_CORE_ROOT/'config/a_share_trading_calendar_2026.json')
    parser.add_argument('--universe-csv', type=Path, default=REPO_ROOT/'var/a_share/daily_buy_universe.csv')
    parser.add_argument('--cache-root', type=Path, default=REPO_ROOT/'var/a_share/cache')
    parser.add_argument('--output-root', type=Path, default=REPO_ROOT/'var/output/a_share_buy_daily')
    parser.add_argument('--state-root', type=Path, default=REPO_ROOT/'var/a_share/state')
    parser.add_argument('--trade-date', default='')
    parser.add_argument('--no-refresh', action='store_true', help='严格离线：不更新行情或股票池')
    parser.add_argument('--no-refresh-universe', action='store_true')
    parser.add_argument('--limit', type=int, default=None, help='明确指定小样本，结果不称为全池扫描')
    parser.add_argument('--max-workers', type=int, default=None)
    args = parser.parse_args(argv)
    # The local daily entry owns this execution profile.  Set it explicitly so
    # an inherited shell variable cannot silently dispatch a worker to ver8 or
    # strict endpoint geometry.
    os.environ['CHAN_L0_RULESET'] = 'ver9'
    os.environ['CHAN_L0_ENDPOINT_POLICY'] = 'legacy_compatible'
    os.environ['CHAN_INCREMENTAL_SCOPE'] = 'off'
    clock = now_shanghai()
    trade_date = args.trade_date or clock.date().isoformat()
    state = args.state_root/'daily_buy'
    output: Path | None = None
    run_revision: dict | None = None
    revision_path: Path | None = None
    lock_acquired = False
    try:
        status = TradingCalendar(args.calendar).status(trade_date)
        if status == 'CLOSED':
            print(json.dumps({'status': 'SKIPPED', 'trade_date': trade_date, 'reason': 'market_closed'}, ensure_ascii=False))
            return 0
        if status != 'OPEN':
            raise ValueError('交易日历未确认该日期为 OPEN')
        requested_date = datetime.strptime(trade_date, '%Y-%m-%d').date()
        if requested_date > clock.date() or (requested_date == clock.date() and clock.time() < time(15, 0)):
            raise ValueError('该交易日尚未收盘')
        config = resolve_daily_config(config_path=args.config, output_dir=None)
        if (config.get('base_level') != '5M' or config.get('recommendation_level') not in {'L0', 'L1'}
                or set(config.get('include_bsp_codes') or []) != {'1B', '3B'}
                or set(config.get('include_sides') or []) != {'buy'} or config.get('watch_n') != 0
                or not config.get('limit_per_bsp_code') or (config.get('historical_ledger') or {}).get('enabled')):
            raise ValueError('本地日报要求 5M/L0、仅1B/3B买点、分类型限额、WATCH=0、历史账本关闭')
        if args.limit is not None and args.limit <= 0:
            raise ValueError('--limit 必须大于0')
        output = args.output_root/trade_date/clock.strftime('%H%M%S_%f')
        with RunLock(args.state_root/'a_share_daily_scan.lock'):
            lock_acquired = True
            run_revision = capture_run_revision(config_path=args.config)
            revision_path = output/'run_revision.json'
            _write_json(revision_path, run_revision)
            success_path = state/('latest_sample_success.json' if args.limit is not None else 'latest_success.json')
            previous_dir = None
            if success_path.is_file():
                previous = json.loads(success_path.read_text(encoding='utf-8'))
                if previous.get('l0_end_state_dir'):
                    previous_dir = Path(previous['l0_end_state_dir'])
                    if not previous_dir.is_dir():
                        raise ValueError('上一成功日报的L0观察状态目录缺失')
            command = ['--config', str(args.config), '--universe-csv', str(args.universe_csv),
                       '--trade-date', trade_date, '--cache-root', str(args.cache_root),
                       '--output-dir', str(output), '--no-send', '--progress-path', str(state/'progress.json'),
                       '--run-revision-evidence', str(revision_path)]
            if previous_dir is not None:
                command += ['--l0-end-state-generation', str(previous_dir)]
            if args.no_refresh:
                if not args.universe_csv.is_file():
                    raise FileNotFoundError('离线模式缺少股票池CSV')
                command.append('--no-refresh')
            elif not args.no_refresh_universe:
                command.append('--refresh-universe')
            if args.limit is not None:
                command += ['--limit', str(args.limit)]
            if args.max_workers is not None:
                command += ['--max-workers', str(args.max_workers)]
            code = scan_main(command)
            result = {'status': 'SUCCEEDED' if code == 0 else 'FAILED', 'trade_date': trade_date,
                      'output_dir': str(output), 'limited_scope': args.limit is not None,
                      'notifications_sent': False, 'exit_code': code,
                      'rule_version': EXPECTED_RULE_VERSION,
                      'run_revision_id': run_revision['run_revision_id'],
                      'run_revision_path': str(revision_path.resolve())}
            if code == 0:
                payload = json.loads((output/'daily_candidates.json').read_text(encoding='utf-8'))
                summary = json.loads((output/'scan_summary.json').read_text(encoding='utf-8'))
                published_revision = summary.get('run_revision') or {}
                if (published_revision.get('run_revision_id') != run_revision['run_revision_id']
                        or (published_revision.get('worker_validation') or {}).get('passed') is not True):
                    raise ValueError('日报缺少一致的V40运行版本证据')
                validate_current_run_revision(run_revision, config_path=args.config)
                rows = payload['candidates']
                if payload['trade_date'] != trade_date or any(
                        row.get('target_level') != 'L0' or row.get('bsp_code') not in {'1B', '3B'}
                        or row.get('side') != 'buy' or row.get('candidate_bucket') != 'confirmed'
                        for row in rows):
                    raise ValueError('生成日报的候选范围不符合1B/3B契约')
                result.update(report_path=str(output/'daily_candidates.html'),
                              first_buy_count=sum(row['bsp_code'] == '1B' for row in rows),
                              third_buy_count=sum(row['bsp_code'] == '3B' for row in rows),
                              worker_revision_validation=dict(published_revision['worker_validation']))
                generation = _stage_end_states(output, previous_dir)
                if generation is not None:
                    result['l0_end_state_dir'] = str(generation)
                _write_json(success_path, result)
            _write_json(state/'last_run.json', result)
            print(json.dumps(result, ensure_ascii=False))
            return code
    except Exception as exc:
        failure = {'status': 'FAILED', 'trade_date': trade_date,
                   'reason': f'{type(exc).__name__}: {exc}',
                   'notifications_sent': False, 'exit_code': 1}
        if output is not None:
            failure['output_dir'] = str(output)
        if run_revision is not None and revision_path is not None:
            failure.update(rule_version=EXPECTED_RULE_VERSION,
                           run_revision_id=run_revision['run_revision_id'],
                           run_revision_path=str(revision_path.resolve()))
        if lock_acquired:
            diagnostics_path = (output or state)/'run_failure.json'
            failure['diagnostics_path'] = str(diagnostics_path.resolve())
            _write_json(diagnostics_path, failure)
            _write_json(state/'last_run.json', failure)
        print(json.dumps(failure, ensure_ascii=False))
        return 1
