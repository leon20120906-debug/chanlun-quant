from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from scripts.audit import generate_l0_center_independence_review_html as generator


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def payload() -> dict:
    return generator._build_payload()


def test_nine_case_payload_is_signed_and_complete(payload):
    assert payload["schema_version"] == generator.PAYLOAD_SCHEMA
    assert payload["export_schema_version"] == generator.EXPORT_SCHEMA
    assert payload["domain"] == list(generator.DOMAIN)
    assert len(payload["cases"]) == 9
    assert {
        tuple(case["main_range"])
        for case in payload["cases"]
    } == set(generator.SAMPLE_RANGES)
    assert len(payload["case_immutable_manifest"]) == 9
    assert payload["source"]["review_sha256"] == (
        "366f16f2b0bac4365d9d31339268374cd4ba82c50191e19d1fd40a43ff0b1dd6"
    )
    assert payload["source"]["review_sha256"] == generator.ANNOTATION_REVIEW_SHA256
    assert payload["case_immutable_manifest_sha256"] == (
        "163d9b9409f2fd2a9d111560b0be7d4fd6b6e3a7cb582467160d905f68499055"
    )
    assert payload["case_immutable_manifest_sha256"] == generator.SAMPLE_MANIFEST_SHA256
    assert payload["case_immutable_manifest_sha256"] == generator._manifest_hash(
        payload["case_immutable_manifest"]
    )

    review_path = generator.REVIEW_PATH
    html_path = generator.ANNOTATION_SOURCE_HTML
    review = json.loads(review_path.read_text(encoding="utf-8"))
    assert payload["source"]["review_sha256"] == hashlib.sha256(
        review_path.read_bytes()
    ).hexdigest()
    assert payload["source"]["html_sha256"] == hashlib.sha256(
        html_path.read_bytes()
    ).hexdigest()
    assert payload["source"]["html_sha256"] == review["source"]["html_sha256"]
    assert payload["source"]["review_fingerprint"] == review["source"]["fingerprint"]

    for case in payload["cases"]:
        assert len(case["centers"]) == 2
        assert case["segments"]
        assert case["context_range"][0] <= case["main_range"][0]
        assert case["main_range"][1] <= case["context_range"][1]
        assert all("p1" in row and "p2" in row for row in case["segments"])
        for center in case["centers"]:
            assert center["member_global_indices"]
            assert set(center) >= {"dd", "gg", "dd_gg", "member_global_indices"}
        assert set(case["connector_global_indices"]).isdisjoint(
            case["leave_global_indices"]
        )


def test_annotation_export_import_is_strict(payload):
    document = generator.make_annotation_document(payload)
    assert document["schema_version"] == generator.EXPORT_SCHEMA
    assert document["progress"] == {
        "total_cases": 9,
        "reviewed_cases": 0,
        "unreviewed_cases": 9,
        "complete": False,
    }
    assert generator.validate_annotation_document(document, payload) == document

    deleted_case = copy.deepcopy(document)
    deleted_case["cases"].pop()
    with pytest.raises(ValueError, match="9例|集合"):
        generator.validate_annotation_document(deleted_case, payload)

    altered_manifest = copy.deepcopy(document)
    altered_manifest["case_immutable_manifest"][0]["range"][0] -= 1
    with pytest.raises(ValueError, match="manifest"):
        generator.validate_annotation_document(altered_manifest, payload)


def test_rendered_review_has_visual_controls_and_safe_import_contract(payload):
    html = generator.render_html(payload)
    for token in (
        'id="prices"',
        'id="segIds"',
        'id="prevCase"',
        'id="nextCase"',
        'id="zoom"',
        'id="importReview"',
        'id="exportReview"',
        "localStorage",
        "case_immutable_manifest_sha256",
        "Times New Roman",
        "KaiTi",
        "REVIEW_DATA_NOT_USED_AS_PRODUCTION_INPUT",
    ):
        assert token in html
    assert "eval(" not in html
    assert "innerHTML" not in html


def test_frozen_review_and_payload_tampering_is_rejected(payload, tmp_path, monkeypatch):
    review = json.loads(generator.REVIEW_PATH.read_text(encoding="utf-8"))
    review["exported_at"] = "tampered"
    tampered_review_path = tmp_path / "tampered_review.json"
    tampered_review_path.write_text(
        json.dumps(review, ensure_ascii=False), encoding="utf-8"
    )
    monkeypatch.setattr(generator, "REVIEW_PATH", tampered_review_path)
    with pytest.raises(ValueError, match="冻结|snapshot"):
        generator._build_payload()

    tampered_payload = copy.deepcopy(payload)
    tampered_payload["source"]["review_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="review SHA|冻结"):
        generator.render_html(tampered_payload)


@pytest.fixture(scope="module")
def role_payload() -> dict:
    return generator._build_role_payload()


def test_role_v2_payload_has_complete_roles_and_derived_walks(role_payload):
    assert role_payload["schema_version"] == generator.ROLE_PAYLOAD_SCHEMA
    assert role_payload["export_schema_version"] == generator.ROLE_EXPORT_SCHEMA
    assert role_payload["case_immutable_manifest_sha256"] == generator.SAMPLE_MANIFEST_SHA256
    assert len(role_payload["cases"]) == 9
    for case in role_payload["cases"]:
        annotation = case["default_annotation"]
        generator._validate_role_annotation(annotation, case)
        assert annotation["confirmed"] is False
        segment_ids = [row["global_idx"] for row in case["segments"]]
        role_ids = [row["global_idx"] for row in annotation["segment_roles"]]
        assert sorted(role_ids) == sorted(segment_ids)
        assert len(role_ids) == len(set(role_ids))
        assert len(case["detector_centers"]) == 2
        assert annotation["walk_ranges"] == generator._derive_walk_ranges(
            annotation["scope"], annotation["boundary_after_segment_indices"]
        )
        assert all(
            row["role"] in generator.ROLE_VALUES
            for row in annotation["segment_roles"]
        )


def test_role_v2_roundtrip_and_tamper_rejection(role_payload):
    document = generator.make_role_annotation_document(role_payload)
    assert document["schema_version"] == generator.ROLE_EXPORT_SCHEMA
    assert document["progress"] == {
        "total_cases": 9,
        "reviewed_cases": 0,
        "unreviewed_cases": 9,
        "complete": False,
    }
    assert generator.validate_role_annotation_document(document, role_payload) == document

    confirmed = copy.deepcopy(document["cases"][0])
    confirmed["manual_centers"] = []
    for row in confirmed["segment_roles"]:
        row["role"] = "other"
        row["center_id"] = None
    confirmed["confirmed"] = True
    confirmed_document = generator.make_role_annotation_document(
        role_payload,
        rows=[confirmed],
    )
    assert confirmed_document["progress"]["reviewed_cases"] == 1

    edited = copy.deepcopy(confirmed)
    edited["confirmed"] = False
    edited_document = generator.make_role_annotation_document(role_payload, rows=[edited])
    assert edited_document["progress"]["reviewed_cases"] == 0

    missing_confirmation = copy.deepcopy(document)
    del missing_confirmation["cases"][0]["confirmed"]
    with pytest.raises(ValueError, match="字段|confirmed"):
        generator.validate_role_annotation_document(missing_confirmation, role_payload)

    changed = copy.deepcopy(document)
    changed["cases"][0]["boundary_after_segment_indices"] = [
        changed["cases"][0]["scope"][0]
    ]
    with pytest.raises(ValueError, match="walk_ranges|边界"):
        generator.validate_role_annotation_document(changed, role_payload)

    duplicated_seg = copy.deepcopy(document)
    duplicated_seg["cases"][0]["segment_roles"][0]["global_idx"] = duplicated_seg[
        "cases"
    ][0]["segment_roles"][1]["global_idx"]
    with pytest.raises(ValueError, match="segment_roles|segment role"):
        generator.validate_role_annotation_document(duplicated_seg, role_payload)

    altered_payload = copy.deepcopy(role_payload)
    altered_payload["case_immutable_manifest_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="manifest"):
        generator.make_role_annotation_document(altered_payload)


def test_role_v2_html_has_editing_contract(role_payload):
    html = generator.render_role_html(role_payload)
    for token in (
        "chan_l0_center_independence_role_review_v2",
        "chan_l0_center_independence_role_annotations_v2",
        'id="centerSelect"',
        'id="addCenter"',
        'id="deleteCenter"',
        'id="scopeStart"',
        'id="scopeEnd"',
        'id="addBoundary"',
        'id="confirmCase"',
        'data-role="center_member"',
        'data-role="center_extension"',
        'data-role="connector"',
        'data-role="leave"',
        'data-role="other"',
        'data-role="uncertain"',
        'data-role="unmarked"',
        "localStorage",
        "Shift+点击",
        "Times New Roman",
        "KaiTi",
        generator.ANNOTATION_REVIEW_SHA256,
        generator.SAMPLE_MANIFEST_SHA256,
        "function touch(annotation){annotation.confirmed=false",
        "当前已确认；任何编辑都会自动取消确认",
    ):
        assert token in html
    assert "innerHTML" not in html
    assert "eval(" not in html
