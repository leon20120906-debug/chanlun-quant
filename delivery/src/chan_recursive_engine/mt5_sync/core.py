from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from ..api import compute_level0_from_klines
from ..io.mt5_chunked import fetch_mt5_klines_chunked, parse_date as _parse_date, resolve_end_date as _resolve_end_date
from ..io.source_loader import normalize_snapshot_rows
from ..pipeline.alternating_group_flow import run_alternating_group_flow_from_l0_segments
from ..pipeline.l0_movement_classifier import classify_l0_movements
from ..notify.mt5_signal_push import load_mt5_signal_push_config, push_mt5_signals_from_manifest
from .config import *
from .console import *
from .display import *
from .fetch_plan import build_date_windows, resolve_incremental_fetch_plan
from .files import *
from .kline_cache import merge_kline_rows
from .paths import build_symbol_level_stub, legacy_level_token, safe_filename_token
from .stitch import (
    build_continuity_report_by_layer,
    continuity_gap_key,
    dedupe_display_segments,
    find_display_segment_continuity_gaps,
    new_continuity_issue_layers,
    stitch_display_segments,
)
from .time_utils import canonical_json, format_mt5_display_time, parse_segment_time_text, parse_segment_time_text_cached

# Legacy private-name aliases used by existing wrappers/tests during migration.
_parse_segment_time_text_cached = parse_segment_time_text_cached
_parse_segment_time_text = parse_segment_time_text
_format_mt5_display_time = format_mt5_display_time
_canonical_json = canonical_json
_parse_list_args = parse_list_args
_discover_mt5_terminal_roots = discover_mt5_terminal_roots
_replace_path_with_retry = replace_path_with_retry
_atomic_tmp_path = atomic_tmp_path
_write_json_atomic = write_json_atomic
_record_mt5_copy_warning = record_mt5_copy_warning
_preserve_pending_mt5_copy = preserve_pending_mt5_copy
_copy_file_atomic = copy_file_atomic
_load_json_if_exists = load_json_if_exists
_load_payload_segments = load_payload_segments
_cleanup_existing_chunk_files = cleanup_existing_chunk_files
_resolve_console_mode = resolve_console_mode
_format_duration_text = format_duration_text
_build_progress_bar = build_progress_bar
_terminal_width = terminal_width
_clear_inline_progress = clear_inline_progress
_print_console_line = print_console_line
_print_console_progress = print_console_progress
_finalize_console_progress = finalize_console_progress
_print_cycle_start_banner = print_cycle_start_banner
_print_job_progress_line = print_job_progress_line
_print_cycle_finish_banner = print_cycle_finish_banner
_build_mt5_display_payload = build_mt5_display_payload
_resolve_recent_l2_window = resolve_recent_l2_window
_filter_segments_by_window = filter_segments_by_window
_build_mt5_display_segments = build_mt5_display_segments
_augment_latest_l2_display_endpoint = augment_latest_l2_display_endpoint
_dedupe_display_segments = lambda segments: dedupe_display_segments(segments, parse_segment_time_text=parse_segment_time_text)
_find_display_segment_continuity_gaps = find_display_segment_continuity_gaps
_build_continuity_report_by_layer = build_continuity_report_by_layer
_continuity_gap_key = continuity_gap_key
_new_continuity_issue_layers = new_continuity_issue_layers
_build_bsp_flow_export_payload = build_bsp_flow_export_payload
_build_ea_signal_export_payload = build_ea_signal_export_payload
_stitch_display_segments = lambda previous_segments, recomputed_segments, *, requested_replace_start: stitch_display_segments(previous_segments, recomputed_segments, requested_replace_start=requested_replace_start, parse_segment_time_text=parse_segment_time_text)
_resolve_incremental_fetch_plan = lambda **kwargs: resolve_incremental_fetch_plan(**kwargs, load_json_if_exists=load_json_if_exists, load_payload_segments=load_payload_segments, parse_segment_time_text=parse_segment_time_text)
_build_layer_source_info = build_layer_source_info
_build_display_payloads_for_export = build_display_payloads_for_export
_write_mt5_symbol_level_exports = lambda **kwargs: write_mt5_symbol_level_exports(**kwargs, write_json_atomic=write_json_atomic, copy_file_atomic=copy_file_atomic)
