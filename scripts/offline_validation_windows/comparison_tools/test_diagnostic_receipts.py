"""Small receipt-only controls; never decodes complete engine outcomes."""
from pathlib import Path
import json
import shutil
import tempfile
import unittest

import compare_failed_outputs_diagnostic as diagnostic


BASE = Path(__file__).resolve().parent.parent
FAILED = BASE / 'runs/10_恒生科技指数_KL_TYPE_K_1M/PERF8/outcome.json.gz'
PASSED = BASE / 'runs/06_澳大利亞指数_KL_TYPE_K_1M/PERF8/outcome.json.gz'
FROZEN = BASE / 'code/unpacked/chan.py_ver9/review/de40_perf8_20261120/acceptance/frozen_source_manifest.json'
HK_INPUT = BASE / 'verified_input/symbols/恒生科技指数_KL_TYPE_K_1M/recursive_l0_input.json'


class DiagnosticReceiptControls(unittest.TestCase):
    def copy_receipts(self, origin, target):
        for name in diagnostic.RECEIPTS:
            if (origin.parent / name).exists():
                shutil.copyfile(origin.parent / name, target / name)

    def mutate(self, root, name, callback):
        path = root / name
        data = json.loads(path.read_text())
        callback(data)
        path.write_text(json.dumps(data))

    def test_actual_failed_status_retained(self):
        docs, hashes = diagnostic.completed_receipts(FAILED, allow_passed=True)
        self.assertIs(docs['summary.json']['passed'], False)
        self.assertIs(docs['contract_validation.json']['passed'], False)
        self.assertIn('failure.json', hashes)

    def test_actual_passing_status_retained(self):
        docs, hashes = diagnostic.completed_receipts(PASSED, allow_passed=True)
        self.assertIs(docs['summary.json']['passed'], True)
        self.assertIs(docs['contract_validation.json']['passed'], True)
        self.assertNotIn('failure.json', hashes)

    def test_failure_only_entry_still_refuses_passing_run(self):
        with self.assertRaises(ValueError):
            diagnostic.failed_receipts(PASSED)

    def test_missing_matching_run_end_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp); self.copy_receipts(PASSED, temp)
            (temp / 'events.jsonl').write_text('')
            with self.assertRaises(ValueError):
                diagnostic.completed_receipts(temp / 'outcome.json.gz', allow_passed=True)

    def test_passing_summary_cannot_hide_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp); self.copy_receipts(PASSED, temp)
            (temp / 'failure.json').write_text('{}')
            with self.assertRaises(ValueError):
                diagnostic.completed_receipts(temp / 'outcome.json.gz', allow_passed=True)

    def test_contract_status_disagreement_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp); self.copy_receipts(PASSED, temp)
            self.mutate(temp, 'contract_validation.json', lambda x: x.update(passed=False))
            with self.assertRaises(ValueError):
                diagnostic.completed_receipts(temp / 'outcome.json.gz', allow_passed=True)

    def test_mutated_rows_and_changed_budget_rejected(self):
        for name, flag in [('source_integrity.json', 'input_rows_unchanged'), ('run_manifest.json', 'no_search_budget_changes')]:
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as temp:
                temp = Path(temp); self.copy_receipts(PASSED, temp)
                self.mutate(temp, name, lambda x: x.update({flag: False}))
                with self.assertRaises(ValueError):
                    diagnostic.completed_receipts(temp / 'outcome.json.gz', allow_passed=True)

    def test_different_actual_input_rejected(self):
        with self.assertRaises(ValueError):
            diagnostic.bind(PASSED, HK_INPUT, FROZEN, allow_passed=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
