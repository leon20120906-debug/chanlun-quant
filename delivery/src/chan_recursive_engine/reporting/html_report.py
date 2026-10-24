from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Mapping


ZH_REPORT = "\u7ea7\u522b\u9012\u63a8\u62a5\u544a"
ZH_CHART = "\u7ed3\u6784\u56fe"
ZH_EMPTY_SEG = "\u5f53\u524d\u5c42\u6ca1\u6709\u53ef\u7ed8\u5236\u7684\u7ebf\u6bb5\u3002"
ZH_NONE = "\u65e0"
ZH_ZONE = "\u4e2d\u67a2"
ZH_STOP_REASON = "\u505c\u6b62\u539f\u56e0\uff1a"
ZH_CONFIRMED_SEG = "\u786e\u8ba4\u7ebf\u6bb5"
ZH_PREVIEW_SEG = "\u9884\u89c8\u7ebf\u6bb5"
ZH_CONFIRMED_ZS = "\u786e\u8ba4\u4e2d\u67a2"
ZH_PREVIEW_ZS = "\u9884\u89c8\u4e2d\u67a2"
ZH_STATS = "\u7edf\u8ba1"
ZH_ACTIVE_SEG = "\u5f53\u524d\u6d3b\u52a8\u7ebf\u6bb5"
ZH_ACTIVE_ZS = "\u5f53\u524d\u6d3b\u52a8\u4e2d\u67a2"
ZH_UP_SEG = "\u4e0a\u6da8\u7ebf\u6bb5"
ZH_DOWN_SEG = "\u4e0b\u8dcc\u7ebf\u6bb5"
ZH_PREVIEW_STRUCT = "\u9884\u89c8\u7ed3\u6784"
ZH_ZONE_RANGE = "\u4e2d\u67a2\u533a\u95f4"
ZH_GENERATED_AT = "\u751f\u6210\u65f6\u95f4\uff1a"
ZH_BASE_LEVEL = "\u57fa\u7840\u7ea7\u522b\uff1a"
ZH_MAX_DEPTH = "\u6700\u5927\u6df1\u5ea6\uff1a"
ZH_UNKNOWN_SYMBOL = "\u672a\u77e5\u54c1\u79cd"
ZH_META_SEP = "\uff5c"
ZH_LEFT_PAREN = "\uff08"
ZH_RIGHT_PAREN = "\uff09"
ZH_DESCRIPTION = (
    "\u672c\u62a5\u544a\u57fa\u4e8e "
    "{symbol} "
    "\u7684\u9012\u63a8\u7ed3\u679c\u751f\u6210\uff0c\u5c55\u793a\u5404\u5c42\u7ebf\u6bb5\u4e0e\u4e2d\u67a2\u7ed3\u6784\u3002"
    "\u56fe\u4e2d\u7eff\u8272\u8868\u793a\u4e0a\u6da8\u7ebf\u6bb5\uff0c\u7ea2\u8272\u8868\u793a\u4e0b\u8dcc\u7ebf\u6bb5\uff0c"
    "\u7d2b\u8272\u865a\u7ebf\u8868\u793a\u9884\u89c8\u7ebf\u6bb5\uff0c\u6a59\u8272\u77e9\u5f62\u8868\u793a\u4e2d\u67a2\u3002"
)
ZH_L0_MOVEMENT_VIEW = "\u004c\u0030\u8d70\u52bf\u5212\u5206\u6821\u9a8c\u56fe"
ZH_L0_MOVEMENT_DESC = "\u4e0b\u56fe\u5c06\u004c\u0031 \u7684\u8d70\u52bf\u5207\u5206\u7ed3\u679c\u56de\u6295\u5f71\u5230 \u004c\u0030 \u7ebf\u6bb5\u4e0a\uff0c\u7528\u4e8e\u76f4\u89c2\u68c0\u67e5\u76d8\u6574\u3001\u8d8b\u52bf\u4e0e\u7ed3\u675f\u4f4d\u7f6e\u662f\u5426\u5408\u7406\u3002"
ZH_CONFIRMED_MOVEMENT = "\u786e\u8ba4\u8d70\u52bf"
ZH_PREVIEW_MOVEMENT = "\u9884\u89c8\u8d70\u52bf"
ZH_CONSOLIDATION = "\u76d8\u6574"
ZH_TREND_UP = "\u4e0a\u5347\u8d8b\u52bf"
ZH_TREND_DOWN = "\u4e0b\u964d\u8d8b\u52bf"
ZH_COMPOSITE = "\u590d\u5408\u8d70\u52bf"
ZH_UNKNOWN_MOVEMENT = "\u672a\u77e5\u8d70\u52bf"
ZH_END_BY_T3 = "\u4e09\u7c7b\u7ed3\u675f"
ZH_END_BY_UPGRADE = "\u4e2d\u67a2\u5347\u7ea7\u7ed3\u675f"
ZH_ONGOING = "\u8fdb\u884c\u4e2d"
ZH_STRUCTURE_SWITCH = "\u7ed3\u6784\u5207\u6362"
ZH_STRUCTURE_TAIL = "\u7ed3\u6784\u5ef6\u7eed\u4e2d"
ZH_NEW_CENTER_TAKEOVER = "\u65b0\u4e2d\u67a2\u63a5\u7ba1"
ZH_TREND_ACTIVATION = "\u8d8b\u52bf\u53d1\u529b\u70b9"
ZH_TREND_ACTIVATION_SPLIT = "\u53d1\u529b\u524d\u76d8\u6574"
ZH_CENTER_COMPOSITION = "\u4f7f\u7528\u4e2d\u67a2"
ZH_MOVEMENT_EXPLAIN = "\u8d70\u52bf\u4e2d\u67a2\u6807\u6ce8"
ZH_TAKEOVER_START = "\u63a5\u7ba1\u8d77\u70b9"
ZH_ORIGIN_CENTER_END = "\u539f\u4e2d\u67a2\u7ed3\u675f"
ZH_SEG_RANGE = "seg"
ZH_UPGRADE_SEG = "\u5347\u7ea7\u6bb5"
ZH_STRUCTURE_CENTER = "\u4e2d\u67a2\u6bb5"
ZH_STRUCTURE_EXPANSION = "\u6269\u5f20\u6bb5"
ZH_STRUCTURE_CONNECTOR = "\u8fde\u63a5\u6bb5"
ZH_OVERLAP_CLUSTER = "\u4e2d\u67a2\u91cd\u53e0\u533a"
ZH_ZOOM_IN = "\u653e\u5927"
ZH_ZOOM_OUT = "\u7f29\u5c0f"
ZH_RESET_VIEW = "\u590d\u4f4d"
ZH_DRAG_ZOOM_HINT = "\u62d6\u52a8\u79fb\u52a8\uff0c\u6eda\u8f6e\u653e\u7f29"


def _fmt_num(value: Any) -> str:
    try:
        number = float(value)
    except Exception:
        return str(value)
    text = f"{number:.4f}".rstrip("0").rstrip(".")
    return text or "0"


LEVEL_LABELS = {
    "1M": "\u0031\u5206\u949f",
    "5M": "\u0035\u5206\u949f",
    "30M": "\u0033\u0030\u5206\u949f",
}


def _display_base_level(raw_level: Any) -> str:
    value = str(raw_level or "").strip()
    return LEVEL_LABELS.get(value, value)


def _display_base_level_meta(raw_level: Any) -> str:
    value = str(raw_level or "").strip()
    label = _display_base_level(value)
    if value and label and label != value:
        return f"{label}{ZH_LEFT_PAREN}{value}{ZH_RIGHT_PAREN}"
    return label or value or ZH_NONE


def _movement_type_label(raw_value: Any) -> str:
    value = str(raw_value or "").strip().upper()
    mapping = {
        "CONSOLIDATION": ZH_CONSOLIDATION,
        "TREND_UP": ZH_TREND_UP,
        "TREND_DOWN": ZH_TREND_DOWN,
        "COMPOSITE": ZH_COMPOSITE,
    }
    return mapping.get(value, ZH_UNKNOWN_MOVEMENT)


def _movement_end_label(reason: Any, bsp_type: Any = None) -> str:
    value = str(reason or "").strip().lower()
    bsp_text = str(bsp_type or "").strip()
    if value.startswith("third_class_bsp"):
        if bsp_text:
            return f"{ZH_END_BY_T3}{ZH_LEFT_PAREN}{bsp_text}{ZH_RIGHT_PAREN}"
        return ZH_END_BY_T3
    if value.startswith("zs_upgrade"):
        return ZH_END_BY_UPGRADE
    if value == "new_external_center_takeover":
        return ZH_NEW_CENTER_TAKEOVER
    if value == "new_external_zs_confirmed":
        return ZH_NEW_CENTER_TAKEOVER
    if value == "trend_activation_split":
        return ZH_TREND_ACTIVATION_SPLIT
    if value == "ongoing_no_third_class_bsp":
        return ZH_ONGOING
    if value == "ongoing_no_new_external_zs":
        return ZH_ONGOING
    if value == "ongoing_wait_new_external_zs":
        return ZH_ONGOING
    if value == "structure_relation_change":
        return ZH_STRUCTURE_SWITCH
    if value == "ongoing_structure":
        return ZH_STRUCTURE_TAIL
    return str(reason or ZH_NONE)


def _movement_fill(raw_value: Any, is_preview: bool) -> tuple[str, str, float]:
    value = str(raw_value or "").strip().upper()
    if value == "TREND_UP":
        return "#16a34a", "#15803d", (0.12 if not is_preview else 0.06)
    if value == "TREND_DOWN":
        return "#dc2626", "#b91c1c", (0.12 if not is_preview else 0.06)
    if value == "COMPOSITE":
        return "#475569", "#334155", (0.10 if not is_preview else 0.05)
    return "#0ea5e9", "#0284c7", (0.10 if not is_preview else 0.05)


def _overlap_cluster_fill(cluster_idx: int) -> tuple[str, str, float]:
    palette = [
        ("#f59e0b", "#d97706", 0.12),
        ("#14b8a6", "#0f766e", 0.10),
        ("#8b5cf6", "#7c3aed", 0.10),
        ("#ec4899", "#db2777", 0.09),
        ("#22c55e", "#16a34a", 0.09),
    ]
    fill, stroke, opacity = palette[int(cluster_idx) % len(palette)]
    return fill, stroke, opacity


def _base_segment_stroke_width(segment_count: int, *, compact: bool = False) -> float:
    count = max(0, int(segment_count))
    if count >= 250:
        return 0.7 if compact else 0.9
    if count >= 120:
        return 0.9 if compact else 1.1
    if count >= 60:
        return 1.1 if compact else 1.4
    return 1.4 if compact else 1.8


def _center_window_label(window: Mapping[str, Any]) -> str:
    idx = window.get("idx")
    start_seg = window.get("start_segment_idx")
    end_seg = window.get("end_segment_idx")
    return f"\u4e2d\u67a2#{idx}[{ZH_SEG_RANGE} {start_seg}-{end_seg}]"


def _structure_type_label(raw_value: Any) -> str:
    value = str(raw_value or "").strip().upper()
    mapping = {
        "CENTER": ZH_STRUCTURE_CENTER,
        "EXPANSION": ZH_STRUCTURE_EXPANSION,
        "CONNECTOR": ZH_STRUCTURE_CONNECTOR,
    }
    return mapping.get(value, ZH_NONE)


def _wrap_interactive_chart(svg_html: str) -> str:
    return (
        '<div class="chart-shell" data-chart-shell="1">'
        f'<div class="chart-controls" aria-hidden="true">'
        f'<button type="button" data-action="zoom-in" title="{html.escape(ZH_ZOOM_IN)}">＋</button>'
        f'<button type="button" data-action="zoom-out" title="{html.escape(ZH_ZOOM_OUT)}">－</button>'
        f'<button type="button" data-action="reset" title="{html.escape(ZH_RESET_VIEW)}">↺</button>'
        f'<span class="chart-hint">{html.escape(ZH_DRAG_ZOOM_HINT)}</span>'
        '</div>'
        f"{svg_html}"
        "</div>"
    )


def _inject_svg_stroke_scale(svg_html: str) -> str:
    return svg_html.replace('<svg ', '<svg data-stroke-scale="1" ', 1)


def _interactive_chart_script() -> str:
    return """
    <script>
    (() => {
      const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

      function parseViewBox(svg) {
        const raw = svg.getAttribute('viewBox') || '0 0 100 100';
        const nums = raw.trim().split(/\\s+/).map(Number);
        return {
          x: Number.isFinite(nums[0]) ? nums[0] : 0,
          y: Number.isFinite(nums[1]) ? nums[1] : 0,
          w: Number.isFinite(nums[2]) && nums[2] > 0 ? nums[2] : 100,
          h: Number.isFinite(nums[3]) && nums[3] > 0 ? nums[3] : 100,
        };
      }

      function setViewBox(svg, state) {
        svg.setAttribute('viewBox', `${state.x} ${state.y} ${state.w} ${state.h}`);
        updateStrokeScale(svg, state);
      }

      function clientToSvg(svg, state, clientX, clientY) {
        const rect = svg.getBoundingClientRect();
        const x = state.x + ((clientX - rect.left) / rect.width) * state.w;
        const y = state.y + ((clientY - rect.top) / rect.height) * state.h;
        return { x, y };
      }

      function updateStrokeScale(svg, state) {
        const original = parseViewBox(svg);
        const scale = Math.max(original.w / state.w, original.h / state.h);
        svg.querySelectorAll('[data-stroke-scale="1"]').forEach((node) => {
          const base = Number(node.getAttribute('data-base-stroke-width') || node.getAttribute('stroke-width') || '1');
          const next = Math.max(0.5, Math.min(base * scale, 12));
          node.style.strokeWidth = next.toFixed(2);
        });
      }

      function initShell(shell) {
        const svg = shell.querySelector('svg');
        if (!svg) return;

        const original = parseViewBox(svg);
        const minW = Math.max(original.w * 0.18, 40);
        const minH = Math.max(original.h * 0.18, 40);
        const maxW = original.w * 8;
        const maxH = original.h * 8;
        let state = { ...original };
        let dragging = false;
        let last = null;

        function reset() {
          state = { ...original };
          setViewBox(svg, state);
        }

        function zoomAt(factor, point) {
          const nextW = clamp(state.w * factor, minW, maxW);
          const nextH = clamp(state.h * factor, minH, maxH);
          const scaleX = nextW / state.w;
          const scaleY = nextH / state.h;
          state = {
            x: point.x - (point.x - state.x) * scaleX,
            y: point.y - (point.y - state.y) * scaleY,
            w: nextW,
            h: nextH,
          };
          setViewBox(svg, state);
        }

        shell.querySelector('[data-action="zoom-in"]')?.addEventListener('click', () => {
          const rect = svg.getBoundingClientRect();
          zoomAt(0.8, clientToSvg(svg, state, rect.left + rect.width / 2, rect.top + rect.height / 2));
        });

        shell.querySelector('[data-action="zoom-out"]')?.addEventListener('click', () => {
          const rect = svg.getBoundingClientRect();
          zoomAt(1.25, clientToSvg(svg, state, rect.left + rect.width / 2, rect.top + rect.height / 2));
        });

        shell.querySelector('[data-action="reset"]')?.addEventListener('click', reset);

        svg.addEventListener('wheel', (event) => {
          event.preventDefault();
          const point = clientToSvg(svg, state, event.clientX, event.clientY);
          zoomAt(event.deltaY > 0 ? 1.12 : 0.88, point);
        }, { passive: false });

        svg.addEventListener('pointerdown', (event) => {
          if (event.button !== 0) return;
          dragging = true;
          last = { x: event.clientX, y: event.clientY };
          svg.setPointerCapture(event.pointerId);
          svg.style.cursor = 'grabbing';
        });

        svg.addEventListener('pointermove', (event) => {
          if (!dragging || !last) return;
          const rect = svg.getBoundingClientRect();
          const dx = (event.clientX - last.x) / rect.width * state.w;
          const dy = (event.clientY - last.y) / rect.height * state.h;
          state.x -= dx;
          state.y -= dy;
          last = { x: event.clientX, y: event.clientY };
          setViewBox(svg, state);
        });

        function stopDrag(event) {
          if (!dragging) return;
          dragging = false;
          last = null;
          svg.style.cursor = 'grab';
          try { svg.releasePointerCapture(event.pointerId); } catch (err) {}
        }

        svg.addEventListener('pointerup', stopDrag);
        svg.addEventListener('pointercancel', stopDrag);
        svg.addEventListener('pointerleave', stopDrag);
        svg.addEventListener('dblclick', reset);
        svg.style.cursor = 'grab';
        svg.style.touchAction = 'none';
        updateStrokeScale(svg, state);
      }

      function init() {
        document.querySelectorAll('[data-chart-shell="1"]').forEach(initShell);
      }

      if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init, { once: true });
      } else {
        init();
      }
    })();
    </script>
    """


def _build_center_display_map(level1_meta: Mapping[str, Any] | None) -> dict[int, str]:
    meta = dict(level1_meta or {})
    confirmed = list(meta.get("confirmed_movements") or [])
    preview = list(meta.get("preview_movements") or [])
    upgrade_indices: set[int] = set()
    base_indices: set[int] = set()
    for trace in [*confirmed, *preview]:
        zs_indices = [int(idx) for idx in list(trace.get("zs_indices") or [])]
        for raw_idx in zs_indices[1:]:
            upgrade_indices.add(raw_idx)
        if zs_indices:
            base_indices.add(zs_indices[0])
    label_map: dict[int, str] = {}
    for idx in sorted(upgrade_indices):
        label_map[idx] = ZH_UPGRADE_SEG
    for idx in sorted(base_indices):
        label_map[idx] = f"{ZH_ZONE}#{idx}"
    return label_map


def _movement_center_text(trace: Mapping[str, Any]) -> str:
    windows = list(trace.get("zs_windows") or [])
    if not windows:
        return f"{ZH_CENTER_COMPOSITION}\uff1a{ZH_NONE}"
    labels: list[str] = []
    for pos, window in enumerate(windows):
        start_seg = window.get("start_segment_idx")
        end_seg = window.get("end_segment_idx")
        if pos == 0:
            labels.append(_center_window_label(window))
        else:
            labels.append(f"{ZH_UPGRADE_SEG}[{ZH_SEG_RANGE} {start_seg}-{end_seg}]")
    return f"{ZH_CENTER_COMPOSITION}\uff1a" + "\u3001".join(labels)


def _movement_reason_summary(trace: Mapping[str, Any]) -> str:
    parts: list[str] = []
    takeover = trace.get("takeover_start_segment_idx")
    if takeover is not None:
        parts.append(f"{ZH_TAKEOVER_START}\uff1aseg {takeover}")
    origin_end_reason = trace.get("origin_center_end_reason")
    if origin_end_reason:
        parts.append(f"{ZH_ORIGIN_CENTER_END}\uff1a{_movement_end_label(origin_end_reason, trace.get('origin_center_end_bsp_type'))}")
    return f"{ZH_META_SEP}".join(parts) if parts else ZH_NONE


def _find_l0_movement_projection_layers(layers: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    level0 = next((layer for layer in layers if int(layer.get("depth", -1)) == 0), None)
    if not level0:
        return None
    level0_id = str(level0.get("level_id", ""))
    for layer in layers:
        if str(layer.get("source_level_id", "")) != level0_id:
            continue
        meta = dict((layer.get("data") or {}).get("meta") or {})
        if str(meta.get("promotion_rule", "")).startswith("movement_"):
            return level0, layer
    return None


def _svg_l0_movement_chart(
    level0_layer: dict[str, Any],
    level1_layer: dict[str, Any],
    width: int = 1200,
    height: int = 420,
    *,
    compact: bool = False,
) -> str:
    level0_data = dict(level0_layer.get("data") or {})
    level1_data = dict(level1_layer.get("data") or {})
    level1_meta = dict(level1_data.get("meta") or {})

    confirmed_segments = list(level0_data.get("confirmed_segments") or [])
    preview_segments = list(level0_data.get("preview_segments") or [])
    confirmed_zs = list(level0_data.get("confirmed_zs") or [])
    preview_zs = list(level0_data.get("preview_zs") or [])
    segments = sorted([*confirmed_segments, *preview_segments], key=lambda item: int(item.get("idx", 0)))
    zones = sorted([*confirmed_zs, *preview_zs], key=lambda item: int(item.get("idx", 0)))
    if not segments:
        return f'<div class="empty">{html.escape(ZH_EMPTY_SEG)}</div>'
    base_stroke_width = _base_segment_stroke_width(len(segments), compact=compact)
    source_segments_by_idx = {int(item.get("idx", -1)): item for item in segments}
    base_stroke_width = _base_segment_stroke_width(len(segments), compact=compact)

    movement_segments = {
        int(item.get("idx", -1)): item
        for item in [*list(level1_data.get("confirmed_segments") or []), *list(level1_data.get("preview_segments") or [])]
    }
    movement_items: list[dict[str, Any]] = []
    for trace in list(level1_meta.get("confirmed_movements") or []):
        seg = movement_segments.get(int(trace.get("segment_idx", -1)))
        if seg:
            movement_items.append({"trace": trace, "segment": seg, "is_preview": False})
    for trace in list(level1_meta.get("preview_movements") or []):
        seg = movement_segments.get(int(trace.get("segment_idx", -1)))
        if seg:
            movement_items.append({"trace": trace, "segment": seg, "is_preview": True})

    margin_left = 72
    margin_right = 24
    margin_top = 30
    margin_bottom = 52
    plot_w = width - margin_left - margin_right
    plot_h = height - margin_top - margin_bottom

    x_min = min(int(item.get("begin_idx", 0)) for item in segments)
    x_max = max(int(item.get("end_idx", 0)) for item in segments)
    if x_max <= x_min:
        x_max = x_min + 1

    y_min = min(float(item.get("low", item.get("p1", 0))) for item in segments)
    y_max = max(float(item.get("high", item.get("p2", 0))) for item in segments)
    if zones:
        y_min = min(y_min, min(float(item.get("zd", y_min)) for item in zones))
        y_max = max(y_max, max(float(item.get("zg", y_max)) for item in zones))
    if y_max <= y_min:
        y_max = y_min + 1.0
    pad = (y_max - y_min) * 0.05
    y_min -= pad
    y_max += pad

    def px_x(raw: float) -> float:
        return margin_left + (float(raw) - x_min) / (x_max - x_min) * plot_w

    def px_y(raw: float) -> float:
        return margin_top + (y_max - float(raw)) / (y_max - y_min) * plot_h

    parts: list[str] = []
    aria = f"{level0_layer.get('level_id', '')} {ZH_L0_MOVEMENT_VIEW}"
    parts.append(
        f'<svg viewBox="0 0 {width} {height}" class="chart-svg movement-svg" role="img" aria-label="{html.escape(aria)}">'
    )
    parts.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff" rx="12" ry="12"></rect>')
    overlap_clusters = [
        item
        for item in list(level1_meta.get("zs_overlap_clusters") or [])
        if int(item.get("zs_count", 0) or 0) > 1
    ]
    for cluster in overlap_clusters:
        start_segment = source_segments_by_idx.get(int(cluster.get("start_segment_idx", -1)))
        end_segment = source_segments_by_idx.get(int(cluster.get("end_segment_idx", -1)))
        if start_segment is None or end_segment is None:
            continue
        x1 = px_x(start_segment.get("begin_idx", 0))
        x2 = px_x(end_segment.get("end_idx", 0))
        fill, stroke, opacity = _overlap_cluster_fill(int(cluster.get("idx", 0)))
        parts.append(
            f'<rect x="{min(x1, x2):.2f}" y="{margin_top:.2f}" width="{abs(x2 - x1):.2f}" height="{plot_h:.2f}" class="overlap-cluster-box" fill="{fill}" fill-opacity="{opacity:.3f}" stroke="{stroke}" stroke-width="1.0"></rect>'
        )
        if not compact:
            label_x = min(x1, x2) + abs(x2 - x1) / 2
            label_y = margin_top + 18 + (int(cluster.get("idx", 0)) % 3) * 14
            parts.append(
                f'<text x="{label_x:.2f}" y="{label_y:.2f}" text-anchor="middle" class="overlap-cluster-text" fill="{stroke}">{html.escape(ZH_OVERLAP_CLUSTER)} #{html.escape(str(cluster.get("idx", 0)))}</text>'
            )

    for i in range(6):
        y = margin_top + plot_h * i / 5
        price = y_max - (y - margin_top) / plot_h * (y_max - y_min)
        parts.append(f'<line x1="{margin_left}" y1="{y:.2f}" x2="{width - margin_right}" y2="{y:.2f}" class="grid-line"></line>')
        parts.append(
            f'<text x="{margin_left - 10}" y="{y + 4:.2f}" text-anchor="end" class="axis-text">{html.escape(_fmt_num(price))}</text>'
        )

    for frac in [0, 0.25, 0.5, 0.75, 1.0]:
        raw_x = x_min + (x_max - x_min) * frac
        x = px_x(raw_x)
        parts.append(f'<line x1="{x:.2f}" y1="{margin_top}" x2="{x:.2f}" y2="{height - margin_bottom}" class="grid-line"></line>')

    for item in zones:
        x1 = px_x(item.get("begin_idx", 0))
        x2 = px_x(item.get("end_idx", 0))
        y1 = px_y(item.get("zg", 0))
        y2 = px_y(item.get("zd", 0))
        classes = "zs-box" if item in confirmed_zs else "zs-box preview"
        parts.append(
            f'<rect x="{min(x1, x2):.2f}" y="{min(y1, y2):.2f}" width="{abs(x2 - x1):.2f}" height="{abs(y2 - y1):.2f}" class="{classes}"></rect>'
        )

    for item in segments:
        x1 = px_x(item.get("begin_idx", 0))
        x2 = px_x(item.get("end_idx", 0))
        y1 = px_y(item.get("p1", 0))
        y2 = px_y(item.get("p2", 0))
        seg_class = "seg-up" if str(item.get("dir", "")).upper() == "UP" else "seg-down"
        if not bool(item.get("is_sure", False)):
            seg_class += " preview"
        parts.append(
            f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" class="{seg_class}" data-stroke-scale="1" data-base-stroke-width="{base_stroke_width:.2f}"></line>'
        )
        if not compact:
            parts.append(f'<circle cx="{x1:.2f}" cy="{y1:.2f}" r="2.0" class="point"></circle>')
            parts.append(f'<circle cx="{x2:.2f}" cy="{y2:.2f}" r="2.0" class="point"></circle>')
        mid_x = (x1 + x2) / 2
        mid_y = (y1 + y2) / 2
        if not compact:
            structure_label = _structure_type_label(item.get("structure_type"))
            parts.append(
                f'<text x="{mid_x:.2f}" y="{mid_y - 8:.2f}" text-anchor="middle" class="seg-text">{html.escape(str(item.get("idx", "")))}</text>'
            )
            if structure_label != ZH_NONE:
                parts.append(
                    f'<text x="{mid_x:.2f}" y="{mid_y + 5:.2f}" text-anchor="middle" class="seg-structure-text">{html.escape(structure_label)}</text>'
                )

    for idx, item in enumerate(movement_items):
        segment = dict(item["segment"] or {})
        trace = dict(item["trace"] or {})
        is_preview = bool(item["is_preview"])
        fill, stroke, _ = _movement_fill(trace.get("movement_type") or segment.get("movement_type"), is_preview=is_preview)
        x1 = px_x(segment.get("begin_idx", 0))
        x2 = px_x(segment.get("end_idx", 0))
        if not compact:
            label_x = min(max((x1 + x2) / 2, margin_left + 60), width - margin_right - 60)
            label_y = margin_top + 16 + (idx % 3) * 16
            label = _movement_type_label(trace.get("movement_type") or segment.get("movement_type"))
            prefix = ZH_PREVIEW_MOVEMENT if is_preview else ZH_CONFIRMED_MOVEMENT
            parts.append(
                f'<text x="{label_x:.2f}" y="{label_y:.2f}" text-anchor="middle" class="movement-label" fill="{stroke}">{html.escape(prefix)} {html.escape(label)}</text>'
            )
            center_label = _movement_center_text(trace)
            parts.append(
                f'<text x="{label_x:.2f}" y="{label_y + 12:.2f}" text-anchor="middle" class="movement-center-text" fill="{stroke}">{html.escape(center_label)}</text>'
            )
            activation_idx = trace.get("trend_activation_segment_idx")
            source_begin_idx = segment.get("source_begin_idx")
            if activation_idx is not None:
                activation_source_segment = source_segments_by_idx.get(int(activation_idx))
                if activation_source_segment is not None and (
                    source_begin_idx is None or int(activation_idx) > int(source_begin_idx)
                ):
                    activation_x = px_x(activation_source_segment.get("begin_idx", 0))
                    parts.append(
                        f'<line x1="{activation_x:.2f}" y1="{margin_top:.2f}" x2="{activation_x:.2f}" y2="{height - margin_bottom:.2f}" class="trend-activation-line" data-stroke-scale="1" data-base-stroke-width="0.9"></line>'
                    )
                    activation_label_y = margin_top + 62 + (idx % 3) * 14
                    parts.append(
                        f'<text x="{activation_x + 4:.2f}" y="{activation_label_y:.2f}" text-anchor="start" class="trend-activation-text">{html.escape(ZH_TREND_ACTIVATION)}</text>'
                    )
        end_line_x = x2
        dash_attr = ' stroke-dasharray="5 4"' if is_preview else ""
        parts.append(
            f'<line x1="{end_line_x:.2f}" y1="{margin_top:.2f}" x2="{end_line_x:.2f}" y2="{height - margin_bottom:.2f}" class="movement-end-line" stroke="{stroke}" data-stroke-scale="1" data-base-stroke-width="0.8"{dash_attr}></line>'
        )
        if not compact:
            end_label = _movement_end_label(trace.get("end_reason"), trace.get("end_bsp_type"))
            text_anchor = "start"
            text_x = end_line_x + 6
            if text_x > width - margin_right - 20:
                text_anchor = "end"
                text_x = end_line_x - 6
            text_y = height - margin_bottom - 8 - (idx % 3) * 14
            parts.append(
                f'<text x="{text_x:.2f}" y="{text_y:.2f}" text-anchor="{text_anchor}" class="movement-end-text" fill="{stroke}">{html.escape(end_label)}</text>'
            )

    if not compact:
        first = segments[0]
        last = segments[-1]
        mid = segments[len(segments) // 2]
        x_labels = [
            (px_x(first.get("begin_idx", 0)), str(first.get("t1", ""))),
            (px_x(mid.get("begin_idx", 0)), str(mid.get("t1", ""))),
            (px_x(last.get("end_idx", 0)), str(last.get("t2", ""))),
        ]
        for x, label in x_labels:
            parts.append(
                f'<text x="{x:.2f}" y="{height - 16}" text-anchor="middle" class="axis-text">{html.escape(label)}</text>'
            )

    chart_title = f"{level0_layer.get('level_id', '')} {ZH_L0_MOVEMENT_VIEW}"
    parts.append(f'<text x="{width / 2:.2f}" y="20" text-anchor="middle" class="chart-title">{html.escape(chart_title)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _render_l0_movement_section(layers: list[dict[str, Any]], *, compact: bool = False) -> str:
    pair = _find_l0_movement_projection_layers(layers)
    if pair is None:
        return ""
    level0_layer, level1_layer = pair
    level1_data = dict(level1_layer.get("data") or {})
    level1_meta = dict(level1_data.get("meta") or {})
    confirmed_movements = list(level1_meta.get("confirmed_movements") or [])
    preview_movements = list(level1_meta.get("preview_movements") or [])
    if compact:
        return (
            "<section class=\"layer-section compact-layer\">"
            f"<h2>{html.escape(ZH_L0_MOVEMENT_VIEW)}</h2>"
            f"{_wrap_interactive_chart(_svg_l0_movement_chart(level0_layer, level1_layer, compact=True))}"
            "</section>"
        )
    return (
        "<section class=\"layer-section\">"
        f"<h2>{html.escape(ZH_L0_MOVEMENT_VIEW)}</h2>"
        f"<p class=\"muted\">{html.escape(ZH_L0_MOVEMENT_DESC)}</p>"
        "<div class=\"legend movement-legend\">"
        f"<span class=\"move-pz\">{html.escape(ZH_CONSOLIDATION)}</span>"
        f"<span class=\"move-up\">{html.escape(ZH_TREND_UP)}</span>"
        f"<span class=\"move-down\">{html.escape(ZH_TREND_DOWN)}</span>"
        f"<span class=\"move-mix\">{html.escape(ZH_COMPOSITE)}</span>"
        f"<span class=\"move-preview\">{html.escape(ZH_PREVIEW_MOVEMENT)}</span>"
        f"<span class=\"move-activation\">{html.escape(ZH_TREND_ACTIVATION)}</span>"
        "</div>"
        f"{_wrap_interactive_chart(_svg_l0_movement_chart(level0_layer, level1_layer))}"
        f"{_movement_explain_cards(confirmed_movements, ZH_CONFIRMED_MOVEMENT)}"
        f"{_movement_explain_cards(preview_movements, ZH_PREVIEW_MOVEMENT)}"
        f"{_records_table(confirmed_movements, ZH_CONFIRMED_MOVEMENT, limit=20)}"
        f"{_records_table(preview_movements, ZH_PREVIEW_MOVEMENT, limit=20)}"
        "</section>"
    )


def _movement_explain_cards(items: list[dict[str, Any]], title: str) -> str:
    if not items:
        return f"<h4>{html.escape(f'{title}{ZH_MOVEMENT_EXPLAIN}')}</h4><div class=\"empty\">{html.escape(ZH_NONE)}</div>"
    cards: list[str] = [f"<h4>{html.escape(f'{title}{ZH_MOVEMENT_EXPLAIN}')}</h4>", '<div class="movement-explain-grid">']
    for item in items:
        source_begin_idx = item.get("source_begin_idx")
        source_end_idx = item.get("source_end_idx")
        movement_type = _movement_type_label(item.get("movement_type"))
        end_label = _movement_end_label(item.get("end_reason"), item.get("end_bsp_type"))
        center_text = _movement_center_text(item)
        reason_text = _movement_reason_summary(item)
        cards.append(
            "<div class=\"movement-explain-card\">"
            f"<div class=\"movement-explain-title\">seg {html.escape(str(source_begin_idx))} - {html.escape(str(source_end_idx))} {html.escape(movement_type)}</div>"
            f"<div class=\"movement-explain-line\">{html.escape(center_text)}</div>"
            f"<div class=\"movement-explain-line\">{html.escape(f'结束标记：{end_label}')}</div>"
            f"<div class=\"movement-explain-line\">{html.escape(f'划分依据：{reason_text}')}</div>"
            "</div>"
        )
    cards.append("</div>")
    return "".join(cards)


def _svg_chart(
    layer: dict[str, Any],
    width: int = 1100,
    height: int = 360,
    *,
    center_label_map: Mapping[int, str] | None = None,
    compact: bool = False,
) -> str:
    data = dict(layer.get("data") or {})
    confirmed_segments = list(data.get("confirmed_segments") or [])
    preview_segments = list(data.get("preview_segments") or [])
    confirmed_zs = list(data.get("confirmed_zs") or [])
    preview_zs = list(data.get("preview_zs") or [])
    segments = sorted([*confirmed_segments, *preview_segments], key=lambda item: int(item.get("idx", 0)))
    zones = sorted([*confirmed_zs, *preview_zs], key=lambda item: int(item.get("idx", 0)))

    if not segments:
        return f'<div class="empty">{html.escape(ZH_EMPTY_SEG)}</div>'
    base_stroke_width = _base_segment_stroke_width(len(segments), compact=compact)

    margin_left = 72
    margin_right = 24
    margin_top = 24
    margin_bottom = 44
    plot_w = width - margin_left - margin_right
    plot_h = height - margin_top - margin_bottom

    x_min = min(int(item.get("begin_idx", 0)) for item in segments)
    x_max = max(int(item.get("end_idx", 0)) for item in segments)
    if x_max <= x_min:
        x_max = x_min + 1

    y_min = min(float(item.get("low", item.get("p1", 0))) for item in segments)
    y_max = max(float(item.get("high", item.get("p2", 0))) for item in segments)
    if zones:
        y_min = min(y_min, min(float(item.get("zd", y_min)) for item in zones))
        y_max = max(y_max, max(float(item.get("zg", y_max)) for item in zones))
    if y_max <= y_min:
        y_max = y_min + 1.0
    pad = (y_max - y_min) * 0.05
    y_min -= pad
    y_max += pad

    def px_x(raw: float) -> float:
        return margin_left + (float(raw) - x_min) / (x_max - x_min) * plot_w

    def px_y(raw: float) -> float:
        return margin_top + (y_max - float(raw)) / (y_max - y_min) * plot_h

    parts: list[str] = []
    aria = f"{layer.get('level_id', '')} {ZH_CHART}"
    parts.append(
        f'<svg viewBox="0 0 {width} {height}" class="chart-svg" role="img" aria-label="{html.escape(aria)}">'
    )
    parts.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff" rx="12" ry="12"></rect>')

    for i in range(6):
        y = margin_top + plot_h * i / 5
        price = y_max - (y - margin_top) / plot_h * (y_max - y_min)
        parts.append(f'<line x1="{margin_left}" y1="{y:.2f}" x2="{width - margin_right}" y2="{y:.2f}" class="grid-line"></line>')
        parts.append(
            f'<text x="{margin_left - 10}" y="{y + 4:.2f}" text-anchor="end" class="axis-text">{html.escape(_fmt_num(price))}</text>'
        )

    for frac in [0, 0.25, 0.5, 0.75, 1.0]:
        raw_x = x_min + (x_max - x_min) * frac
        x = px_x(raw_x)
        parts.append(f'<line x1="{x:.2f}" y1="{margin_top}" x2="{x:.2f}" y2="{height - margin_bottom}" class="grid-line"></line>')

    for item in zones:
        x1 = px_x(item.get("begin_idx", 0))
        x2 = px_x(item.get("end_idx", 0))
        y1 = px_y(item.get("zg", 0))
        y2 = px_y(item.get("zd", 0))
        classes = "zs-box" if item in confirmed_zs else "zs-box preview"
        parts.append(
            f'<rect x="{min(x1, x2):.2f}" y="{min(y1, y2):.2f}" width="{abs(x2 - x1):.2f}" height="{abs(y2 - y1):.2f}" class="{classes}"></rect>'
        )
        idx = int(item.get("idx", 0))
        if not compact:
            label_prefix = (center_label_map or {}).get(idx, f"{ZH_ZONE}#{idx}")
            label_x = min(x1, x2) + abs(x2 - x1) / 2
            label_y = min(y1, y2) - 6
            parts.append(
                f'<text x="{label_x:.2f}" y="{label_y:.2f}" text-anchor="middle" class="zone-text">{html.escape(str(label_prefix))}</text>'
            )

    for item in segments:
        x1 = px_x(item.get("begin_idx", 0))
        x2 = px_x(item.get("end_idx", 0))
        y1 = px_y(item.get("p1", 0))
        y2 = px_y(item.get("p2", 0))
        seg_class = "seg-up" if str(item.get("dir", "")).upper() == "UP" else "seg-down"
        if not bool(item.get("is_sure", False)):
            seg_class += " preview"
        parts.append(
            f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" class="{seg_class}" data-stroke-scale="1" data-base-stroke-width="{base_stroke_width:.2f}"></line>'
        )
        if not compact:
            parts.append(f'<circle cx="{x1:.2f}" cy="{y1:.2f}" r="2.0" class="point"></circle>')
            parts.append(f'<circle cx="{x2:.2f}" cy="{y2:.2f}" r="2.0" class="point"></circle>')
        mid_x = (x1 + x2) / 2
        mid_y = (y1 + y2) / 2
        if not compact:
            structure_label = _structure_type_label(item.get("structure_type"))
            parts.append(
                f'<text x="{mid_x:.2f}" y="{mid_y - 8:.2f}" text-anchor="middle" class="seg-text">{html.escape(str(item.get("idx", "")))}</text>'
            )
            if structure_label != ZH_NONE:
                parts.append(
                    f'<text x="{mid_x:.2f}" y="{mid_y + 5:.2f}" text-anchor="middle" class="seg-structure-text">{html.escape(structure_label)}</text>'
                )

    if not compact:
        first = segments[0]
        last = segments[-1]
        mid = segments[len(segments) // 2]
        x_labels = [
            (px_x(first.get("begin_idx", 0)), str(first.get("t1", ""))),
            (px_x(mid.get("begin_idx", 0)), str(mid.get("t1", ""))),
            (px_x(last.get("end_idx", 0)), str(last.get("t2", ""))),
        ]
        for x, label in x_labels:
            parts.append(
                f'<text x="{x:.2f}" y="{height - 16}" text-anchor="middle" class="axis-text">{html.escape(label)}</text>'
            )

    chart_title = f"{layer.get('level_id', '')} {ZH_CHART}"
    parts.append(f'<text x="{width / 2:.2f}" y="18" text-anchor="middle" class="chart-title">{html.escape(chart_title)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _dict_rows(obj: dict[str, Any] | None) -> str:
    if not obj:
        return f'<div class="empty">{html.escape(ZH_NONE)}</div>'
    rows = []
    for key, value in obj.items():
        rows.append(
            "<tr>"
            f"<th>{html.escape(str(key))}</th>"
            f"<td>{html.escape(str(value))}</td>"
            "</tr>"
        )
    return '<table class="kv-table">' + "".join(rows) + "</table>"


def _records_table(items: list[dict[str, Any]], title: str, limit: int = 10) -> str:
    if not items:
        return f"<h4>{html.escape(title)}</h4><div class=\"empty\">{html.escape(ZH_NONE)}</div>"
    visible = items[-limit:]
    columns: list[str] = []
    for item in visible:
        for key in item.keys():
            if key not in columns:
                columns.append(key)
    head = "".join(f"<th>{html.escape(str(col))}</th>" for col in columns)
    body = []
    for item in visible:
        tds = "".join(f"<td>{html.escape(str(item.get(col, '')))}</td>" for col in columns)
        body.append(f"<tr>{tds}</tr>")
    return (
        f"<h4>{html.escape(title)}</h4>"
        "<div class=\"table-wrap\"><table class=\"data-table\">"
        f"<thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
    )


def render_html_report(payload: dict[str, Any], title: str | None = None, *, compact: bool = False) -> str:
    info = dict(payload.get("info") or {})
    layers = list(payload.get("layers") or [])
    symbol = str(info.get("symbol", ZH_UNKNOWN_SYMBOL) or ZH_UNKNOWN_SYMBOL)
    base_level_raw = str(info.get("base_level", "") or "")
    base_level_title = _display_base_level(base_level_raw)
    base_level_meta = _display_base_level_meta(base_level_raw)
    report_title = title or f"{symbol} {base_level_title}{ZH_REPORT}".strip()
    movement_section = _render_l0_movement_section(layers, compact=compact)
    movement_projection = _find_l0_movement_projection_layers(layers)
    center_label_map = _build_center_display_map(movement_projection[1].get("data", {}).get("meta") if movement_projection else None)

    cards: list[str] = []
    sections: list[str] = []
    for layer in layers:
        stats = dict(layer.get("stats") or {})
        stop_reason = layer.get("stop_reason") or "-"
        if not compact:
            cards.append(
                "<div class=\"summary-card\">"
                f"<h3>{html.escape(str(layer.get('level_id', '')))}</h3>"
                f"<div class=\"muted\">{html.escape(ZH_STOP_REASON)}{html.escape(str(stop_reason))}</div>"
                "<ul>"
                f"<li>{html.escape(ZH_CONFIRMED_SEG)}: {html.escape(str(stats.get('confirmed_segment_count', 0)))}</li>"
                f"<li>{html.escape(ZH_PREVIEW_SEG)}: {html.escape(str(stats.get('preview_segment_count', 0)))}</li>"
                f"<li>{html.escape(ZH_CONFIRMED_ZS)}: {html.escape(str(stats.get('confirmed_zs_count', 0)))}</li>"
                f"<li>{html.escape(ZH_PREVIEW_ZS)}: {html.escape(str(stats.get('preview_zs_count', 0)))}</li>"
                "</ul>"
                "</div>"
            )

        data = dict(layer.get("data") or {})
        if compact:
            sections.append(
                "<section class=\"layer-section compact-layer\">"
                f"<h2>{html.escape(str(layer.get('level_id', '')))}</h2>"
                f"{_wrap_interactive_chart(_svg_chart(layer, center_label_map=center_label_map if int(layer.get('depth', -1)) == 0 else None, compact=True))}"
                "</section>"
            )
        else:
            sections.append(
                "<section class=\"layer-section\">"
                f"<h2>{html.escape(str(layer.get('level_id', '')))}</h2>"
                f"{_wrap_interactive_chart(_svg_chart(layer, center_label_map=center_label_map if int(layer.get('depth', -1)) == 0 else None))}"
                "<div class=\"detail-grid\">"
                f"<div><h3>{html.escape(ZH_STATS)}</h3>{_dict_rows(stats)}</div>"
                f"<div><h3>{html.escape(ZH_ACTIVE_SEG)}</h3>{_dict_rows(data.get('active_segment'))}</div>"
                f"<div><h3>{html.escape(ZH_ACTIVE_ZS)}</h3>{_dict_rows(data.get('active_zs'))}</div>"
                "</div>"
                f"{_records_table(list(data.get('confirmed_segments') or []), ZH_CONFIRMED_SEG)}"
                f"{_records_table(list(data.get('preview_segments') or []), ZH_PREVIEW_SEG)}"
                f"{_records_table(list(data.get('confirmed_zs') or []), ZH_CONFIRMED_ZS)}"
                f"{_records_table(list(data.get('preview_zs') or []), ZH_PREVIEW_ZS)}"
                "</section>"
            )

    description = "" if compact else ZH_DESCRIPTION.format(symbol=f"<code>{html.escape(symbol)}</code>")
    parts = [
        "<!doctype html>",
        "<html lang=\"zh-CN\">",
        "<head>",
        "  <meta charset=\"utf-8\">",
        f"  <title>{html.escape(report_title)}</title>",
        "  <style>",
        "    body { font-family: 'Microsoft YaHei', 'Segoe UI', Arial, sans-serif; margin: 24px; color: #1f2937; background: #f8fafc; }",
        "    h1, h2, h3, h4 { margin: 0 0 12px; }",
        "    p { line-height: 1.65; }",
        "    .muted { color: #64748b; margin-bottom: 8px; }",
        "    .summary-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px; margin: 16px 0 24px; }",
        "    .summary-card, .layer-section { background: white; border: 1px solid #e2e8f0; border-radius: 12px; padding: 16px; box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06); }",
        "    .layer-section { margin: 18px 0; }",
        "    .compact-layer { padding-top: 12px; padding-bottom: 12px; }",
        "    .detail-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 16px; margin: 16px 0; }",
        "    .data-table, .kv-table { border-collapse: collapse; width: 100%; font-size: 13px; }",
        "    th, td { border: 1px solid #e5e7eb; padding: 6px 8px; text-align: left; vertical-align: top; }",
        "    th { background: #f1f5f9; }",
        "    .kv-table th { width: 180px; }",
        "    .table-wrap { overflow-x: auto; margin-bottom: 14px; }",
        "    .empty { color: #94a3b8; padding: 8px 0; }",
        "    code { background: #eef2ff; padding: 2px 6px; border-radius: 6px; }",
        "    .legend { display: flex; gap: 16px; flex-wrap: wrap; margin: 8px 0 4px; color: #475569; }",
        "    .legend span::before { content: ''; display: inline-block; width: 18px; height: 3px; margin-right: 8px; vertical-align: middle; border-radius: 999px; }",
        "    .legend .up::before { background: #16a34a; }",
        "    .legend .down::before { background: #dc2626; }",
        "    .legend .preview::before { background: #7c3aed; }",
        "    .legend .zone::before { background: rgba(245, 158, 11, 0.65); height: 10px; }",
        "    .chart-svg { width: 100%; height: auto; display: block; background: #fff; border: 1px solid #e5e7eb; border-radius: 12px; margin: 12px 0 16px; }",
        "    .chart-shell { position: relative; }",
        "    .chart-controls { position: absolute; top: 14px; right: 14px; z-index: 2; display: flex; gap: 6px; align-items: center; padding: 6px 8px; background: rgba(255,255,255,0.88); border: 1px solid rgba(226,232,240,0.9); border-radius: 999px; box-shadow: 0 1px 3px rgba(15,23,42,0.10); backdrop-filter: blur(4px); }",
        "    .chart-controls button { border: 1px solid #cbd5e1; background: #fff; color: #0f172a; width: 28px; height: 28px; border-radius: 999px; cursor: pointer; font-size: 16px; line-height: 1; padding: 0; }",
        "    .chart-controls button:hover { background: #eef2ff; border-color: #a5b4fc; }",
        "    .chart-hint { font-size: 12px; color: #64748b; margin-left: 2px; white-space: nowrap; }",
        "    .grid-line { stroke: #e2e8f0; stroke-width: 1; }",
        "    .axis-text { fill: #64748b; font-size: 12px; }",
        "    .chart-title { fill: #0f172a; font-size: 14px; font-weight: 600; }",
        "    .seg-up { stroke: #16a34a; stroke-width: 2.2; }",
        "    .seg-down { stroke: #dc2626; stroke-width: 2.2; }",
        "    .preview { stroke-dasharray: 7 5; opacity: 0.85; }",
        "    .zs-box { fill: rgba(245, 158, 11, 0.18); stroke: #f59e0b; stroke-width: 1.5; }",
        "    .zs-box.preview { fill: rgba(99, 102, 241, 0.12); stroke: #6366f1; stroke-dasharray: 6 4; }",
        "    .point { fill: #0f172a; }",
        "    .seg-text { fill: #334155; font-size: 11px; }",
        "    .seg-structure-text { fill: #0f766e; font-size: 10px; font-weight: 700; }",
        "    .zone-text { fill: #b45309; font-size: 11px; }",
        "    .movement-svg .movement-label { font-size: 12px; font-weight: 700; }",
        "    .movement-svg .movement-center-text { font-size: 10px; font-weight: 600; opacity: 0.95; }",
        "    .movement-svg .movement-end-line { stroke-width: 1.1; opacity: 0.9; }",
        "    .movement-svg .movement-end-text { font-size: 11px; font-weight: 700; }",
        "    .movement-svg .overlap-cluster-box { rx: 10px; ry: 10px; }",
        "    .movement-svg .overlap-cluster-text { font-size: 11px; font-weight: 700; }",
        "    .movement-svg .trend-activation-line { stroke: #7c3aed; stroke-width: 0.95; stroke-dasharray: 3 3; opacity: 0.95; }",
        "    .movement-svg .trend-activation-text { fill: #6d28d9; font-size: 11px; font-weight: 700; }",
        "    .movement-explain-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; margin: 12px 0 18px; }",
        "    .movement-explain-card { background: #ffffff; border: 1px solid #dbeafe; border-radius: 12px; padding: 12px 14px; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04); }",
        "    .movement-explain-title { font-size: 14px; font-weight: 700; color: #0f172a; margin-bottom: 8px; }",
        "    .movement-explain-line { font-size: 12px; color: #334155; margin: 4px 0; line-height: 1.5; }",
        "    .movement-legend .move-pz::before { background: rgba(14, 165, 233, 0.7); }",
        "    .movement-legend .move-up::before { background: rgba(22, 163, 74, 0.7); }",
        "    .movement-legend .move-down::before { background: rgba(220, 38, 38, 0.7); }",
        "    .movement-legend .move-mix::before { background: rgba(71, 85, 105, 0.7); }",
        "    .movement-legend .move-preview::before { background: rgba(124, 58, 237, 0.6); }",
        "    .movement-legend .move-activation::before { background: rgba(124, 58, 237, 0.95); }",
        "  </style>",
        "</head>",
        "<body>",
        f"  <h1>{html.escape(report_title)}</h1>",
        f"  <div class=\"muted\">{html.escape(ZH_GENERATED_AT)}{html.escape(str(info.get('update_time', '')))} {ZH_META_SEP} {html.escape(ZH_BASE_LEVEL)}{html.escape(base_level_meta)} {ZH_META_SEP} {html.escape(ZH_MAX_DEPTH)}{html.escape(str(info.get('max_depth', '')))}</div>",
        f"  {f'<p>{description}</p>' if description else ''}",
        "" if compact else f"  <div class=\"legend\"><span class=\"up\">{html.escape(ZH_UP_SEG)}</span><span class=\"down\">{html.escape(ZH_DOWN_SEG)}</span><span class=\"preview\">{html.escape(ZH_PREVIEW_STRUCT)}</span><span class=\"zone\">{html.escape(ZH_ZONE_RANGE)}</span></div>",
        "" if compact else f"  <div class=\"legend movement-legend\"><span class=\"move-pz\">{html.escape(ZH_STRUCTURE_CENTER)}</span><span class=\"move-mix\">{html.escape(ZH_STRUCTURE_EXPANSION)}</span><span class=\"move-preview\">{html.escape(ZH_STRUCTURE_CONNECTOR)}</span></div>",
        "" if compact else f"  <div class=\"summary-grid\">{''.join(cards)}</div>",
        f"  {movement_section}" if movement_section else "",
        f"  {''.join(sections)}",
        _interactive_chart_script(),
        "</body>",
        "</html>",
    ]
    return "\n".join(parts)


def write_html_report(
    payload: dict[str, Any],
    output_path: str | Path,
    title: str | None = None,
    *,
    compact: bool = False,
) -> Path:
    html_text = render_html_report(payload=payload, title=title, compact=compact)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_text, encoding="utf-8")
    return path


def write_html_report_from_json(
    input_json: str | Path,
    output_path: str | Path,
    title: str | None = None,
    *,
    compact: bool = False,
) -> Path:
    payload = json.loads(Path(input_json).read_text(encoding="utf-8"))
    return write_html_report(payload=payload, output_path=output_path, title=title, compact=compact)
