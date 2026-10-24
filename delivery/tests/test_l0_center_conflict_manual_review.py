from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.audit import generate_l0_center_conflict_manual_review_html as generator


ROOT = Path(__file__).resolve().parents[2]
OUTPUT_PATH = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_center_conflict_manual_review_62_20260830.html"
)


def _payload_from_html(path: Path) -> dict:
    html = path.read_text(encoding="utf-8")
    match = re.search(
        r'<script id="review-data" type="application/json">(.*?)</script>',
        html,
        re.S,
    )
    assert match, "review-data JSON script is missing"
    return json.loads(match.group(1))


@pytest.fixture()
def generated_review(tmp_path: Path) -> tuple[dict, str]:
    """Build a fresh review document instead of trusting the checked artifact."""

    payload = generator._build_payload()
    html = generator._render(payload)
    path = tmp_path / "review.html"
    path.write_text(html, encoding="utf-8")
    return _payload_from_html(path), html


def _seg_low(row: dict) -> float:
    def endpoint(name: str):
        value = row.get(name)
        return value.get("price") if isinstance(value, dict) else value

    values = [row.get("low"), endpoint("p1"), endpoint("p2")]
    return min(float(value) for value in values if value is not None)


def _seg_high(row: dict) -> float:
    def endpoint(name: str):
        value = row.get(name)
        return value.get("price") if isinstance(value, dict) else value

    values = [row.get("high"), endpoint("p1"), endpoint("p2")]
    return max(float(value) for value in values if value is not None)


def test_l0_center_conflict_manual_review_contract(generated_review):
    payload, _ = generated_review

    assert payload["schema_version"] == "l0_center_conflict_manual_review_v1"
    assert payload["domain"] == [4229, 5717]
    assert payload["context_radius"] == 4
    assert payload["stats"] == {
        "manual_effective_count": 257,
        "hard_compatible_count": 195,
        "hard_conflict_count": 62,
        "case_count": 62,
        "issue_counts": {
            "center_dd_gg_overlap": 55,
            "center_segment_count_gte_9": 8,
        },
        "both_issue_case_count": 1,
        "case_role_counts": {"leave": 26, "connector": 20},
        "conflict_pair_count": 64,
        "conflict_pair_relation_counts": {"adjacent": 42, "separated": 22},
        "conflict_pair_combined_member_counts": {"lt9": 45, "gte9": 19},
        "adjacent_combined_lt9_pair_count": 28,
        "adjacent_combined_lt9_case_count": 26,
        "merged_all_member_common_overlap_empty_pair_count": 64,
    }
    assert payload["source"]["manual_sha256"]
    assert payload["source"]["html_sha256"]
    assert payload["source"]["fingerprint"] == payload["storage_fingerprint"]
    assert payload["progress"]["total_cases"] == 62

    cases = payload["cases"]
    assert len(cases) == 62
    assert len({case["case_id"] for case in cases}) == 62

    all_leaves: set[int] = set()
    all_connectors: set[int] = set()
    nine_without_pair = 0
    sample_4532 = None
    for case in cases:
        start, end = case["main_range"]
        context_start, context_end = case["context_range"]
        assert case["center_rescan_range"] == case["main_range"]
        assert 4229 <= start <= end <= 5717
        assert 4229 <= context_start <= start <= end <= context_end <= 5717
        assert start - context_start <= 4
        assert context_end - end <= 4

        rows = {int(row["global_idx"]): row for row in case["segments"]}
        assert set(rows) == set(range(context_start, context_end + 1))
        main_indices = set(case["main_segment_indices"])
        assert main_indices == set(range(start, end + 1))

        member_union: set[int] = set()
        center_connector_union: set[int] = set()
        center_leave_union: set[int] = set()
        for center in case["centers"]:
            members = {int(index) for index in center["member_global_indices"]}
            assert members == set(center["explicit_member_global_indices"])
            assert members
            assert members <= main_indices
            assert member_union.isdisjoint(members)
            member_union.update(members)
            member_rows = [rows[index] for index in members]
            assert center["dd"] == min(_seg_low(row) for row in member_rows)
            assert center["gg"] == max(_seg_high(row) for row in member_rows)
            assert center["count"] == center["segment_count"] == len(members)
            center_connectors = set(center["connector_global_indices"])
            center_leaves = set(center["leave_global_indices"])
            assert center_connectors.isdisjoint(center_leaves)
            assert center_connectors.isdisjoint(members)
            assert center_leaves.isdisjoint(members)
            center_connector_union.update(center_connectors)
            center_leave_union.update(center_leaves)
            if center["count"] >= 9 and not case["conflict_pairs"]:
                nine_without_pair += 1

        connectors = set(case["connector_global_indices"])
        leaves = set(case["leave_global_indices"])
        assert connectors == center_connector_union
        assert leaves == center_leave_union
        assert connectors.isdisjoint(leaves)
        assert connectors.isdisjoint(member_union)
        assert leaves.isdisjoint(member_union)
        assert set(case["ddgg_input_global_indices"]) == member_union
        assert set(case["display_roles"]["center_member_global_indices"]) == member_union
        assert case["display_roles"]["source"] == "frozen_manual_review_centers"
        assert case["mechanical_display_roles"]["source"] == "mechanical_display_units"
        for center in case["centers"]:
            assert "member_global_indices" in center
            assert "connector_global_indices" in center
            assert "leave_global_indices" in center
        for pair in case["conflict_pairs"]:
            assert pair["relation"] in {"adjacent", "separated"}
            assert pair["member_gap_count"] == len(pair["gap_global_indices"])
            assert pair["combined_member_count"] == len(
                set(
                    case["centers"][pair["center_ids"][0]]["member_global_indices"]
                )
                | set(
                    case["centers"][pair["center_ids"][1]]["member_global_indices"]
                )
            )
            assert pair["combined_member_gte9"] == (
                pair["combined_member_count"] >= 9
            )
            assert pair["combined_all_member_common_overlap"] == "empty"
            assert pair["auxiliary_not_production_merge_rule"] is True
            assert pair["fixed_zd_zg_relation"] in {
                "overlap",
                "touch",
                "left_above",
                "right_above",
            }
            assert pair["right_member_fixed_touch_count"] == sum(
                member["touches_left_fixed_band"]
                for member in pair["right_member_fixed_touch"]
            )
            assert pair["right_member_fixed_touch_all"] == bool(
                pair["right_member_fixed_touch"]
                and pair["right_member_fixed_touch_count"]
                == len(pair["right_member_fixed_touch"])
            )
            for member in pair["right_member_fixed_touch"]:
                assert isinstance(member["touches_left_fixed_zd"], bool)
                assert isinstance(member["touches_left_fixed_zg"], bool)
                assert isinstance(member["touches_left_fixed_band"], bool)
        all_leaves.update(leaves)
        all_connectors.update(connectors)

        if case["case_id"] == "manual-58-4529-4535":
            sample_4532 = case

    assert len(all_leaves) == 26
    assert len(all_connectors) == 20
    assert nine_without_pair > 0
    assert sample_4532 is not None
    assert 4532 in sample_4532["leave_global_indices"]
    assert 4532 not in sample_4532["connector_global_indices"]

    synthetic_issues = generator._conflict_details(
        [
            {"center_id": 0, "start_seg_idx": 1, "end_seg_idx": 3, "segment_count": 3, "dd": 10.0, "gg": 20.0},
            {"center_id": 1, "start_seg_idx": 4, "end_seg_idx": 6, "segment_count": 3, "dd": 20.0, "gg": 30.0},
            {"center_id": 2, "start_seg_idx": 7, "end_seg_idx": 9, "segment_count": 3, "dd": 15.0, "gg": 25.0},
        ]
    )
    assert any(issue["overlap_dd"] == issue["overlap_gg"] for issue in synthetic_issues)
    assert any(issue["overlap_dd"] < issue["overlap_gg"] for issue in synthetic_issues)


def test_l0_center_conflict_review_export_and_safe_ui_contract(generated_review):
    _, html = generated_review

    for element_id in (
        "viewport",
        "chart",
        "zoom",
        "prices",
        "segIds",
        "caseFilter",
        "caseJump",
        "labelCount",
        "priceLabelCount",
        "segLabelCount",
        "progress",
    ):
        assert f'id="{element_id}"' in html
    assert re.search(r'id="prices"[^>]*checked', html)
    assert re.search(r'id="segIds"[^>]*checked', html)
    for token in (
        "chan_l0_center_conflict_manual_review_v1",
        "revised_boundary_after_segment_indices",
        "original_issues",
        "conflict_pairs",
        "revised_boundary_mode",
        "exported_at",
        "validateReviewObject",
        "仅看未复核",
        "C点击seg end多边界",
        "优先：相邻且合并<9",
        "merged core empty只排除全部成员共同相交的简单合并，不证明不能固定核心延伸",
        "auxiliary_not_production_merge_rule",
        "localStorage",
        "JSON.parse",
        "textContent",
        "Times New Roman",
        "KaiTi",
    ):
        assert token in html
    assert "eval(" not in html
    assert "innerHTML" not in html
    assert ".map(Number)" not in html
    assert "filter(Number.isInteger)" not in html
    assert "caseJump" in html and "Enter" in html
    assert "addEventListener('input'" in html
    assert "addEventListener('change'" in html


def test_l0_center_conflict_review_js_roundtrip_and_domain_guard(generated_review, tmp_path):
    _, html = generated_review
    node = shutil.which("node")
    assert node, "Node.js is required for the real validator roundtrip test"
    html_path = tmp_path / "roundtrip.html"
    html_path.write_text(html, encoding="utf-8")
    node_script = r'''
const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync(process.argv[1], 'utf8');
const payload = JSON.parse(html.match(/<script id="review-data" type="application\/json">([\s\S]*?)<\/script>/)[1]);
const script = html.match(/<script>\r?\n([\s\S]*?)<\/script>/)[1];
const start = script.indexOf('/* REVIEW_VALIDATOR_START */');
const end = script.indexOf('/* REVIEW_VALIDATOR_END */');
if (start < 0 || end < 0) throw new Error('validator markers missing');
const validatorSource = script.slice(start + '/* REVIEW_VALIDATOR_START */'.length, end);
const context = { console };
vm.createContext(context);
vm.runInContext(`const data=${JSON.stringify(payload)};const cases=data.cases||[];const caseById=new Map(cases.map(item=>[item.case_id,item]));const REVIEW_SCHEMA='chan_l0_center_conflict_manual_review_v1';${validatorSource};globalThis.validator={validateReviewObject,makeReviewCase,sourceSignature};`, context);
const rows = payload.cases.map(item => context.validator.makeReviewCase(item));
const reviewed = rows.filter(row => row.choice !== null).length;
const exported = {schema_version:'chan_l0_center_conflict_manual_review_v1',source:context.validator.sourceSignature(),progress:{total_cases:rows.length,reviewed_cases:reviewed,unreviewed_cases:rows.length-reviewed,complete:reviewed===rows.length},exported_at:'2026-08-30T00:00:00.000Z',cases:rows};
const roundTrip = JSON.parse(JSON.stringify(exported));
context.validator.validateReviewObject(roundTrip);
const storageRoundTrip = JSON.parse(JSON.stringify(roundTrip));
context.validator.validateReviewObject(storageRoundTrip);
const tampered = JSON.parse(JSON.stringify(roundTrip));
tampered.source.domain[1] = tampered.source.domain[1] - 1;
let rejected = false;
try { context.validator.validateReviewObject(tampered); } catch (_) { rejected = true; }
if (!rejected) throw new Error('tampered source.domain was accepted');
console.log('roundtrip-ok');
'''
    result = subprocess.run(
        [node, "-e", node_script, str(html_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "roundtrip-ok" in result.stdout


def test_l0_center_conflict_priority_filter_contract(generated_review, tmp_path):
    payload, html = generated_review
    node = shutil.which("node")
    assert node, "Node.js is required for the priority-filter behavior test"
    html_path = tmp_path / "priority-filter.html"
    html_path.write_text(html, encoding="utf-8")
    node_script = r'''
const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync(process.argv[1], 'utf8');
const payload = JSON.parse(html.match(/<script id="review-data" type="application\/json">([\s\S]*?)<\/script>/)[1]);
const script = html.match(/<script>\r?\n([\s\S]*?)<\/script>/)[1];
const start = script.indexOf('function currentList()');
const end = script.indexOf('function currentCase()');
if (start < 0 || end < 0) throw new Error('currentList source missing');
const reviewById = new Map(payload.cases.map(item => [item.case_id, {choice:null}]));
const context = { cases: payload.cases, reviewById, $: () => ({value:'priority_adjacent_combined_lt9'}), reviewFor: item => reviewById.get(item.case_id) };
vm.createContext(context);
vm.runInContext(`${script.slice(start, end)};globalThis.priorityCases=currentList();`, context);
if (context.priorityCases.length !== payload.stats.adjacent_combined_lt9_case_count) throw new Error('priority case count mismatch');
const pairCount = context.priorityCases.reduce((total, item) => total + item.conflict_pairs.filter(pair => pair.relation === 'adjacent' && !pair.combined_member_gte9).length, 0);
if (pairCount !== payload.stats.adjacent_combined_lt9_pair_count) throw new Error('priority pair count mismatch');
if (payload.cases.findIndex(item => item.case_id === context.priorityCases[0].case_id) !== 0) throw new Error('priority cases are not ordered first');
console.log('priority-filter-ok');
'''
    result = subprocess.run(
        [node, "-e", node_script, str(html_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "priority-filter-ok" in result.stdout


def test_l0_center_conflict_unreviewed_empty_state_is_reachable(generated_review, tmp_path):
    _, html = generated_review
    node = shutil.which("node")
    assert node, "Node.js is required for the empty-filter behavior test"
    html_path = tmp_path / "empty-state.html"
    html_path.write_text(html, encoding="utf-8")
    node_script = r'''
const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync(process.argv[1], 'utf8');
const payload = JSON.parse(html.match(/<script id="review-data" type="application\/json">([\s\S]*?)<\/script>/)[1]);
const script = html.match(/<script>\r?\n([\s\S]*?)<\/script>/)[1];
if (!script.includes('if(!currentCase()){showEmptyState();updateProgress();return}')) throw new Error('render does not route empty list to showEmptyState');
const start = script.indexOf('function currentList()');
const end = script.indexOf('function populateFilter()');
const uiSource = script.slice(start, end);
const reviewById = new Map(payload.cases.map(item => [item.case_id, {choice:'A'}]));
const context = { cases: payload.cases, reviewById, casePosition: 0, $: () => ({value:'unreviewed'}), reviewFor: item => reviewById.get(item.case_id) };
vm.createContext(context);
vm.runInContext(`${uiSource};globalThis.emptyCase=currentCase();`, context);
if (context.emptyCase !== null) throw new Error('empty unreviewed list returned a fallback case');
reviewById.set(payload.cases[0].case_id, {choice:null});
vm.runInContext('globalThis.availableCase=currentCase();', context);
if (!context.availableCase || context.availableCase.case_id !== payload.cases[0].case_id) throw new Error('unreviewed case was not returned');
console.log('empty-state-ok');
'''
    result = subprocess.run(
        [node, "-e", node_script, str(html_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "empty-state-ok" in result.stdout
