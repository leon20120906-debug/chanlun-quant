"""Check the built local viewer in Chromium and save a PNG evidence capture."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from geometry import require


def check_viewer(page, static_report=None):
    options = page.locator("#symbol-select option").all_text_contents()
    batch = page.locator("#batch-status").inner_text()
    panels = page.locator("#level-plots section")
    checks = []
    if not options:
        expect(page.locator("#dataset-summary")).to_contain_text("还没有可绘图")
        expect(page.locator("#batch-status-table tbody tr")).to_have_count(18)
        expect(panels).to_have_count(0)
        return batch, checks

    if static_report is not None:
        accepted = [row for row in static_report["symbols"] if row["status"] == "independent_passed"]
        require(len(accepted) == len(options) == static_report["acceptedCount"],
                "Browser symbol count differs from saved chart report")
        require([row["symbol"] for row in accepted] == options,
                "Browser symbol order differs from saved chart report")
    else:
        accepted = [None] * len(options)

    for index, symbol in enumerate(options):
        control = page.locator("#symbol-select")
        control.select_option(str(index))
        expect(page.locator("#dataset-heading")).to_contain_text(symbol)
        expect(page.locator("#dataset-summary")).to_contain_text("正式线段")
        expect(panels).to_have_count(5)
        expected = page.evaluate("""async index => {
          const row = JSON.parse(document.querySelector("#verified-dataset-index").textContent)[index];
          const data = JSON.parse(await VerifiedResultsCore.decodeEmbeddedGzip(document.getElementById(row.id).textContent, row));
          const columnIndex = VerifiedResultsCore.columns(data);
          return {counts: data.currentRun.formalLevelCounts, sourceCount: data.sourceCount,
                  confirmedCount: data.sourceRows.filter(row => row[columnIndex.is_sure] === true).length,
                  sourceRowsExactOrder: data.sourceRows.every((row, index) => row[columnIndex.idx] === index + 1 &&
                    typeof row[columnIndex.is_sure] === "boolean"),
                  datasetRevision: data.datasetRevision,
                  lastSourceConfirmed: VerifiedResultsCore.sourceRow(data, data.sourceCount).is_sure,
                  pending: data.levels.map(layer => layer.units.filter(unit => unit.type === "boundary_pending").length)};
        }""", index)
        require(expected["sourceRowsExactOrder"], f"Browser source order or flags changed for {symbol}")
        row = accepted[index]
        if row is not None:
            require(expected["sourceCount"] == row["sourceCount"]
                    and expected["confirmedCount"] == row["confirmedCount"]
                    and expected["datasetRevision"] == row["datasetRevision"]
                    and expected["counts"] == row["currentRun"]["formalLevelCounts"],
                    f"Browser chart differs from saved result for {symbol}")
        require(expected["pending"][-1] == 0, f"L4 contains an invented pending line for {symbol}")
        for level, count in expected["counts"].items():
            expect(page.locator("#dataset-summary")).to_contain_text(f"{level} {count:,}")
        if expected["counts"]["L4"] == 0:
            expect(panels.nth(4)).to_contain_text("尚无 L4 正式投影")
        has_terminal_geometry = panels.nth(4).locator("canvas").evaluate("""canvas => {
          const ctx = canvas.getContext('2d');
          return ctx.getImageData(0, 0, canvas.width, canvas.height).data.some(Boolean);
        }""")
        require(has_terminal_geometry == bool(expected["counts"]["L4"]),
                f"L4 canvas differs from the actual terminal count for {symbol}")
        expect(panels.nth(4).locator(".level-heading")).to_have_text(
            "L4 · 终端投影" + (f'{expected["counts"]["L4"]} 条终端正式投影 · 无本级划分'
                              if expected["counts"]["L4"] else "尚无 L4 正式投影"))

        viewport = page.locator("#viewport-select")
        viewport.select_option("tail")
        start = (expected["sourceCount"] * 4) // 5 + 1
        expect(page.locator("#viewport-status")).to_contain_text(f"{start:,}–{expected['sourceCount']:,}")
        pending = page.locator('button[data-series="pending"]')
        pending.click()
        expect(pending).to_have_attribute("aria-pressed", "false")
        pending.click()
        expect(pending).to_have_attribute("aria-pressed", "true")

        source = page.locator("#source-select")
        source.fill(str(expected["sourceCount"]))
        source.press("Tab")
        tooltip = page.locator("#segment-tooltip")
        expect(tooltip).to_be_visible()
        expect(tooltip).to_contain_text("已确认" if expected["lastSourceConfirmed"] else "未确认")
        expect(tooltip).to_contain_text(f'{expected["sourceCount"]:,}')
        page.keyboard.press("Escape")
        expect(tooltip).to_be_hidden()
        viewport.select_option("all")
        checks.append({"symbol": symbol, **expected, "fiveLayers": True, "tailControl": True,
                       "pendingToggle": True, "rawSourceTooltip": True, "actualTerminalOnly": True})
    page.locator("#symbol-select").select_option("0")
    expect(page.locator("#dataset-heading")).to_contain_text(options[0])
    return batch, checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, required=True)
    parser.add_argument("--png", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--static-report", type=Path, help="Bind the browser data to the generated chart report.")
    parser.add_argument("--empty-l4-png", type=Path, help="Capture the first symbol with a real empty L4.")
    args = parser.parse_args()
    outputs = [args.png, args.report, *([args.empty_l4_png] if args.empty_l4_png else [])]
    require(len(set(outputs)) == len(outputs) and not any(path.exists() for path in outputs),
            "Use distinct fresh QA output paths")
    for path in outputs:
        path.parent.mkdir(parents=True, exist_ok=True)
    html_sha = hashlib.sha256(args.html.read_bytes()).hexdigest()
    static_report = None
    if args.static_report:
        static_report = json.loads(args.static_report.read_text(encoding="utf-8-sig"))
        require(static_report["htmlSha256"] == html_sha, "Static report is for a different chart HTML")
    empty_capture = None
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1, offline=True)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(args.html.resolve().as_uri())
        batch, checks = check_viewer(page, static_report)
        fonts = page.locator("body").evaluate("element => getComputedStyle(element).fontFamily")
        require("Times New Roman" in fonts and "KaiTi" in fonts, "Viewer font family differs")
        require(not page.evaluate("performance.getEntriesByType('resource').length"), "Viewer loaded external resources")
        require(not errors, f"Browser JavaScript errors: {errors}")
        page.screenshot(path=args.png, full_page=True, animations="disabled")
        if args.empty_l4_png:
            examples = [(index, row["symbol"]) for index, row in enumerate(checks) if row["counts"]["L4"] == 0]
            require(examples, "This chart has no independently verified empty L4 example")
            index, symbol = examples[0]
            page.locator("#symbol-select").select_option(str(index))
            expect(page.locator("#dataset-heading")).to_contain_text(symbol)
            expect(page.locator("#level-plots section").nth(4)).to_contain_text("尚无 L4 正式投影")
            page.screenshot(path=args.empty_l4_png, full_page=True, animations="disabled")
            empty_capture = {"symbol": symbol, "path": str(args.empty_l4_png.resolve()),
                             "sha256": hashlib.sha256(args.empty_l4_png.read_bytes()).hexdigest()}
        browser_version = browser.version
        browser.close()
    report = {
        "passed": True, "checkedUtc": datetime.now(timezone.utc).isoformat(), "browser": f"Microsoft Edge {browser_version}",
        "page": str(args.html.resolve()), "htmlSha256": html_sha,
        "png": str(args.png.resolve()), "pngSha256": hashlib.sha256(args.png.read_bytes()).hexdigest(),
        "batchLabel": batch, "symbolsChecked": len(checks), "checks": checks,
        "staticEvidenceBound": static_report is not None, "emptyL4Screenshot": empty_capture,
        "externalResourcesLoaded": 0, "browserErrors": errors,
    }
    with args.report.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
