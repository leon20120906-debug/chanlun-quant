from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MQL_DIR = ROOT / "mql"
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from install_chan_ea import find_metaeditor  # noqa:E402


DEFAULT_TARGETS = [
    "DrawChanSegments.mq5",
    "DrawChanCenters.mq5",
    "DrawChanSignals.mq5",
    "DrawChanBspSignals.mq5",
    "DrawChanEaSignal.mq5",
    "DrawChanSidepathL0L4.mq5",
    "DrawChanSidepathCentersL0L4.mq5",
    "DrawChanLinesv1.mq5",
    "ChanAutoTraderEA.mq5",
]


def _read_log(path: Path) -> str:
    if not path.exists():
        return ""
    data = path.read_bytes()
    for encoding in ("utf-16", "utf-8-sig", "utf-8"):
        try:
            return data.decode(encoding, errors="ignore")
        except UnicodeError:
            continue
    return data.decode("latin1", errors="ignore")


def compile_target(*, metaeditor: Path, target: Path, log_path: Path) -> tuple[bool, str]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(
        [str(metaeditor), f"/compile:{target}", f"/log:{log_path}"],
        cwd=str(target.parent),
        check=False,
    )
    log_text = _read_log(log_path)
    ok = "Result: 0 errors" in log_text
    summary = ""
    for line in reversed(log_text.splitlines()):
        if "Result:" in line:
            summary = line.strip()
            break
    if not summary:
        summary = f"MetaEditor returncode={completed.returncode}; no result line found"
    return ok, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile Chan MT5 indicators and EA with MetaEditor64.")
    parser.add_argument("--metaeditor", type=str, default="")
    parser.add_argument("--log-dir", type=Path, default=ROOT / "artifacts" / "mq5_compile")
    parser.add_argument("targets", nargs="*", default=DEFAULT_TARGETS)
    args = parser.parse_args(argv)

    metaeditor = find_metaeditor(args.metaeditor)
    if metaeditor is None:
        raise SystemExit("MetaEditor64.exe not found; pass --metaeditor")

    failures: list[str] = []
    for name in args.targets:
        target = Path(name)
        if not target.is_absolute():
            target = MQL_DIR / name
        log_path = args.log_dir / f"{target.name}.log"
        ok, summary = compile_target(metaeditor=metaeditor, target=target, log_path=log_path)
        print(f"{target.name}: {summary}")
        print(f"  log={log_path}")
        if not ok:
            failures.append(target.name)

    if failures:
        print(f"failed={','.join(failures)}")
        return 1
    print("compiled=True")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
