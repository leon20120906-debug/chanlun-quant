"""Compare complete saved classifications for diagnosis, retaining run status.

Unlike the failure-only diagnostic, this entry permits a completed passing run
on either side. It is intended for old failed-contract output versus a fresh
corrected-validator output. No comparison here grants acceptance: both `passed`
and `acceptance_passed` remain false, while original per-run statuses are kept.
The normal passing-run acceptance comparator is not changed.
"""
from compare_failed_outputs_diagnostic import main


if __name__ == '__main__':
    raise SystemExit(main(allow_passed=True))
