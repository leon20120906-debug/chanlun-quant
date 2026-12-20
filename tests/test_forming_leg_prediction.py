"""Focused contracts for causal forming C source selection."""

import sys
import unittest
from unittest.mock import patch
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
for directory in ("delivery/src", "rust_core/src", "tools", "scripts"):
    sys.path.insert(0, str(PROJECT / directory))

from chan_bsp.online.predictive_observation_view import _legal_forming_suffix, _respect_return_owner


PRICES = [
    (4554.91, 4525.15),
    (4525.15, 4546.84),
    (4546.84, 4464.46),
    (4464.46, 4513.57),
    (4513.57, 4485.92),
    (4485.92, 4512.07),
    (4512.07, 4480.94),
    (4480.94, 4487.88),
    (4487.88, 4477.02),
    (4477.02, 4496.03),
    (4496.03, 4479.31),
    (4479.31, 4508.39),
    (4508.39, 4455.83),
]


def row(idx, p1, p2, *, sure=True):
    offset = idx - 60
    return {
        "idx": idx,
        "t1": f"2026-05-20 {offset:02d}:00:00",
        "t2": f"2026-05-20 {offset + 1:02d}:00:00",
        "p1": p1,
        "p2": p2,
        "low": min(p1, p2),
        "high": max(p1, p2),
        "direction": "up" if p2 > p1 else "down",
        "is_sure": sure,
        "source_root_l0_segment_indices": [idx],
    }


def case(*, mirror=False):
    rows = [
        row(60 + offset, p1, p2, sure=offset < len(PRICES) - 1)
        for offset, (p1, p2) in enumerate(PRICES)
    ]
    if mirror:
        rows = [
            row(
                item["idx"],
                10000.0 - item["p1"],
                10000.0 - item["p2"],
                sure=item["is_sure"],
            )
            for item in rows
        ]
    anchor = {
        "idx": 9,
        "t1": "2026-05-19 09:00:00",
        "t2": rows[0]["t1"],
        "p1": rows[0]["p1"] - (1 if rows[0]["direction"] == "down" else -1),
        "p2": rows[0]["p1"],
        "low": min(rows[0]["p1"], rows[0]["p1"] - 1),
        "high": max(rows[0]["p1"], rows[0]["p1"] - 1),
        "direction": "up" if rows[0]["direction"] == "down" else "down",
        "is_sure": True,
        "source_root_l0_segment_indices": [59],
    }
    owner = {
        "segment_indices": [item["idx"] for item in rows],
        "direction": rows[0]["direction"],
    }
    return [anchor], owner, {item["idx"]: item for item in rows}


class FormingSuffixContracts(unittest.TestCase):
    def test_full_legal_suffix_is_not_rejected_for_incomplete_whole_role(self):
        upper, owner, atoms = case()
        audit = {}
        selected, errors = _legal_forming_suffix(upper, owner, atoms, audit)
        self.assertEqual(errors, [])
        self.assertEqual([item["idx"] for item in selected], list(range(60, 73)))
        self.assertEqual(audit["evidence_class"], "legal_forming_not_complete")
        self.assertEqual(audit["tentative_source_indices"], [72])
        self.assertIn(
            "center_segment_count_gte_9",
            audit["completion_only_blockers"],
        )
        self.assertTrue(
            audit["whole_role_diagnostic"][
                "required_nine_member_upgrade_observed"
            ]
        )
        self.assertEqual(
            audit["whole_role_diagnostic"]["nine_member_status"],
            "observation_only_not_completion_certificate",
        )

    def test_mirrored_forming_suffix_uses_the_same_contract(self):
        upper, owner, atoms = case(mirror=True)
        audit = {}
        selected, errors = _legal_forming_suffix(upper, owner, atoms, audit)
        self.assertEqual(errors, [])
        self.assertEqual([item["idx"] for item in selected], list(range(60, 73)))
        self.assertEqual(audit["selected_c_root_indices"], list(range(60, 73)))

    def test_tentative_then_confirmed_is_a_hard_causal_contradiction(self):
        upper, owner, atoms = case()
        atoms[65]["is_sure"] = False
        audit = {}
        selected, errors = _legal_forming_suffix(upper, owner, atoms, audit)
        self.assertEqual(selected, [])
        self.assertIn("lower_confirmation_state_reversed", errors)
        self.assertEqual(audit["evidence_class"], "hard_rule_blocked")

    def test_directional_origin_violation_remains_blocked(self):
        rows = [
            row(60, 100.0, 90.0),
            row(61, 90.0, 110.0),
            row(62, 110.0, 95.0, sure=False),
        ]
        upper = [{
            "idx": 9,
            "t1": "2026-05-19 09:00:00",
            "t2": rows[0]["t1"],
            "p1": 80.0,
            "p2": 100.0,
            "low": 80.0,
            "high": 100.0,
            "direction": "up",
            "is_sure": True,
            "source_root_l0_segment_indices": [59],
        }]
        owner = {"segment_indices": [60, 61, 62], "direction": "down"}
        audit = {}
        selected, errors = _legal_forming_suffix(
            upper,
            owner,
            {item["idx"]: item for item in rows},
            audit,
        )
        self.assertEqual(selected, [])
        self.assertIn("lower:main_origin_not_directional_extreme", errors)
        self.assertIn(
            "main_origin_not_directional_extreme",
            audit["hard_blockers"],
        )

    def test_one_or_two_atoms_are_valid_forming_evidence(self):
        upper, owner, atoms = case()
        owner["segment_indices"] = [60, 61]
        atoms = {idx: atoms[idx] for idx in owner["segment_indices"]}
        atoms[61]["is_sure"] = False
        audit = {}
        selected, errors = _legal_forming_suffix(upper, owner, atoms, audit)
        self.assertEqual(errors, [])
        self.assertEqual([item["idx"] for item in selected], [60, 61])
        self.assertEqual(audit["evidence_class"], "legal_forming_not_complete")
        self.assertIn(
            "insufficient_confirmed_structure",
            audit["completion_only_blockers"],
        )

    def test_first_lower_root_must_immediately_follow_upper_root(self):
        upper, owner, atoms = case()
        atoms[60]["source_root_l0_segment_indices"] = [61]
        for idx in range(61, 73):
            atoms[idx]["source_root_l0_segment_indices"] = [idx + 1]
        audit = {}
        selected, errors = _legal_forming_suffix(upper, owner, atoms, audit)
        self.assertEqual(selected, [])
        self.assertIn("lower_roots_not_exact", errors)

    def test_hidden_protected_hard_witness_is_not_completion_only(self):
        upper, owner, atoms = case()
        proof = {
            "valid": True,
            "formal_eligible": False,
            "protected_structure_violations": ["center_dd_gg_overlap"],
            "candidate_selection": {},
        }
        with patch(
            "chan_bsp.online.predictive_observation_view._parse",
            return_value=([], ["no_legal_role_interpretation"], proof),
        ):
            audit = {}
            selected, errors = _legal_forming_suffix(upper, owner, atoms, audit)
        self.assertEqual(selected, [])
        self.assertIn("lower:protected:center_dd_gg_overlap", errors)
        self.assertIn(
            "protected:center_dd_gg_overlap",
            audit["hard_blockers"],
        )
        self.assertEqual(audit["evidence_class"], "hard_rule_blocked")

    def test_third_return_respects_only_its_actual_hard_owner(self):
        atom = row(60, 100.0, 90.0)
        report = {"segments": [atom], "final_units": [
            {"segment_indices": [60], "reverse_origin_witness": {"segment": 60}}
        ]}
        proof = {"return_root_indices": [60], "physical_bar_origin": atom["t1"],
                 "physical_bar_through": atom["t2"]}
        third = {"observation": {"source_extraction": proof}}
        self.assertEqual(_respect_return_owner(report, third)["evaluation"]["reasons"],
                         ["return_lower_owner_hard_witness"])
        proof["return_root_indices"] = [61]
        self.assertIs(_respect_return_owner(report, third), third)
        proof.update(return_root_indices=[], physical_bar_origin=atom["t2"])
        self.assertIs(_respect_return_owner(report, third), third)


if __name__ == "__main__":
    unittest.main()
