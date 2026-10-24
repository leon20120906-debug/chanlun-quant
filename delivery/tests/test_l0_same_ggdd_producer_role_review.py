from __future__ import annotations

import json

import pytest

from scripts.audit import generate_l0_same_ggdd_producer_role_review_html as review


def test_same_ggdd_role_review_is_frozen_clear_and_strict(tmp_path) -> None:
    payload = review._build_payload()

    assert [case["case_id"] for case in payload["cases"]] == list(
        review.EXPECTED_CASE_IDS
    )
    assert payload["source"]["production_use"] is False
    assert payload["selection"]["manual_data_usage"] == "yellow_boundaries_only"
    assert payload["cases"][0]["main_range"] == [4739, 4751]
    assert payload["cases"][0]["manual_boundary_after_segment_indices"] == []
    assert [
        row["endpoint_global_idx"]
        for row in payload["cases"][0]["mechanical_boundaries"]
    ] == [4745, 4748]
    assert payload["cases"][1]["manual_boundary_after_segment_indices"] == [3442, 3445]

    html = review.render_role_annotation_html(payload)
    assert "保持黄色人工切点" in html
    assert "需要修改人工切点" in html
    assert "黄色人工切点" in html
    assert "蓝色机器切点" in html
    assert 'id="centerList"' in html
    assert "A/B/C" not in html
    assert 'font-family:"Times New Roman",KaiTi,"楷体",serif' in html
    html_path = tmp_path / "review.html"
    html_path.write_text(html, encoding="utf-8")
    assert html_path.stat().st_size > 100_000

    invalid = review.make_role_annotation_document(payload)
    annotation = invalid["cases"][0]
    annotation["manual_centers"] = [
        {
            "center_id": 0,
            "member_global_indices": [4739, 4740],
            "extension_global_indices": [],
        }
    ]
    for row in annotation["segment_roles"]:
        if row["global_idx"] in {4739, 4740}:
            row["role"] = "center_member"
            row["center_id"] = 0
    with pytest.raises(ValueError, match="3到8段"):
        review.validate_role_annotation_document(
            json.loads(json.dumps(invalid)), payload
        )
