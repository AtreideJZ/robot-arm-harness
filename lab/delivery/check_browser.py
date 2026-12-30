"""Offline Playwright verification for a standalone showcase index.html.

Usage:
    python delivery/check_browser.py <path-to-index.html> <new-output-dir> [--executable-path PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ALLOWED_SCHEMES = ("file:", "data:", "blob:", "about:")


def _candidate_executables() -> list[str]:
    roots = []
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        roots.append(Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"]))
    roots.append(Path.home() / "AppData" / "Local" / "ms-playwright")
    roots.append(Path.home() / ".cache" / "ms-playwright")
    found = []
    for root in roots:
        if not root.is_dir():
            continue
        for pattern in (
            "chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe",
            "chromium-*/chrome-win/chrome.exe",
            "chromium_headless_shell-*/chrome-linux/headless_shell",
            "chromium-*/chrome-linux/chrome",
        ):
            found.extend(str(p) for p in root.glob(pattern) if p.is_file())
    return sorted(found, reverse=True)


def _launch_browser(p, executable_path: str | None):
    if executable_path:
        return p.chromium.launch(executable_path=executable_path, headless=True), executable_path
    try:
        return p.chromium.launch(headless=True), None
    except Exception as exc:
        if "Executable doesn't exist" not in str(exc):
            raise
        for cand in _candidate_executables():
            try:
                return p.chromium.launch(executable_path=cand, headless=True), cand
            except Exception:
                continue
        raise


def _player_image_state(frame) -> dict:
    return frame.evaluate(
        """() => {
            const imgs = Array.from(document.querySelectorAll('img'));
            return {
                total: imgs.length,
                decoded: imgs.filter(i => i.complete && i.naturalWidth > 0).length,
                sizes: imgs.slice(0, 6).map(i => [i.naturalWidth, i.naturalHeight])
            };
        }"""
    )


def _goto_player_step(frame, step: int) -> dict:
    info = {"step": step}
    # Prefer key-step buttons when present (they jump by observation step label).
    clicked = frame.evaluate(
        """(target) => {
            const box = document.getElementById('keySteps');
            if (box) {
                const btns = Array.from(box.querySelectorAll('button'));
                const re = new RegExp('(^|\\\\s)' + target + '(\\\\s|$)');
                const b = btns.find(x => re.test(x.textContent.trim()) || x.textContent.trim().startsWith(String(target) + ' '));
                if (b) { b.click(); return true; }
            }
            return false;
        }""",
        step,
    )
    info["method"] = "keySteps" if clicked else "slider"
    if not clicked:
        frame.evaluate(
            """(target) => {
                const s = document.getElementById('slider') || document.querySelector('input[type=range]');
                if (!s) throw new Error('player slider not found');
                s.value = String(target);
                s.dispatchEvent(new Event('input', {bubbles: true}));
                s.dispatchEvent(new Event('change', {bubbles: true}));
            }""",
            step,
        )
    frame.wait_for_timeout(350)
    state = frame.evaluate(
        """(target) => {
            const pos = document.getElementById('posNum');
            const slider = document.getElementById('slider');
            return {
                posText: pos ? pos.textContent.trim() : null,
                sliderValue: slider ? slider.value : null,
                lanesText: (document.getElementById('lanes') || document.body).innerText.slice(0, 400)
            };
        }""",
        step,
    )
    info.update(state)
    pos_ok = state["posText"] == str(step) if state["posText"] is not None else state["sliderValue"] == str(step)
    info["pos_ok"] = bool(pos_ok)
    imgs = _player_image_state(frame)
    info["images"] = imgs
    info["ok"] = bool(info["pos_ok"] and imgs["total"] > 0 and imgs["decoded"] == imgs["total"])
    return info


def run_check(html_path: Path, out_dir: Path, executable_path: str | None = None) -> dict:
    from playwright.sync_api import sync_playwright

    html_path = Path(html_path)
    out_dir = Path(out_dir)
    if not html_path.is_file():
        raise FileNotFoundError(f"HTML file not found: {html_path}")
    if out_dir.exists():
        raise FileExistsError(f"output directory already exists (must be new): {out_dir}")

    report = {
        "passed": False,
        "source_html": str(html_path.resolve()),
        "checks": {},
        "external_requests": [],
        "page_errors": [],
        "console_errors": [],
        "executable_path": None,
    }
    tmp_dir = Path(tempfile.mkdtemp(prefix="showcase-offline-check-"))
    try:
        _require_empty_dir(tmp_dir)
        isolated_html = tmp_dir / "index.html"
        shutil.copy2(html_path, isolated_html)
        _require_empty_dir_except(tmp_dir, isolated_html)
        file_url = isolated_html.resolve().as_uri()

        out_dir.mkdir(parents=True, exist_ok=False)
        with sync_playwright() as p:
            browser, used_exe = _launch_browser(p, executable_path)
            report["executable_path"] = used_exe
            try:
                ctx = browser.new_context(offline=True, viewport={"width": 1280, "height": 900})
                page = ctx.new_page()

                def on_request(req):
                    u = req.url
                    if not u.startswith(ALLOWED_SCHEMES):
                        report["external_requests"].append({"url": u[:300], "type": req.resource_type})

                page.on("request", on_request)
                page.on("pageerror", lambda err: report["page_errors"].append(str(err)))
                page.on("console", lambda msg: report["console_errors"].append(msg.text) if msg.type == "error" else None)

                page.goto(file_url, wait_until="load", timeout=60000)
                page.wait_for_timeout(600)

                checks = report["checks"]
                checks["title"] = page.title()
                checks["offline_context"] = True
                checks["isolated_directory_file_count"] = 1

                total_cells = page.locator("#matrix button.cell").count()
                fail_cells = page.locator("#matrix button.cell.miss").count()
                checks["matrix_desktop"] = {"cells": total_cells, "failures": fail_cells}

                default_pressed = page.locator('#matrix button.cell[aria-pressed="true"]').get_attribute("data-seed")
                checks["default_selected_seed"] = default_pressed
                page.click('#matrix button.cell[data-seed="7800707"]')
                detail_0707 = page.locator("#case-detail").inner_text()
                page.click('#matrix button.cell[data-seed="7801062"]')
                detail_1062 = page.locator("#case-detail").inner_text()
                pressed_1062 = page.locator('#matrix button.cell[data-seed="7801062"]').get_attribute("aria-pressed")
                checks["matrix_interaction"] = {
                    "after_7800707_contains_seed": "7800707" in detail_0707,
                    "selected_7801062_contains": {
                        "seed": "7801062" in detail_1062,
                        "step_66": "66" in detail_1062,
                        "drift": "10.074" in detail_1062,
                    },
                    "pressed": pressed_1062,
                }

                v38_text = page.locator("#v38-decision").inner_text()
                v39_text = page.locator("#v39-decision").inner_text()
                v41_section = page.locator("#tour-4").inner_text()
                ce_text = page.locator("#counterexample").inner_text()
                body_text = page.locator("body").inner_text()
                checks["decisions"] = {
                    "v38_keep_original": "keep_original" in v38_text and "final_runs" in v38_text and "0" in v38_text,
                    "v39_accept_opt_in": "accept_candidate_opt_in" in v39_text,
                    "v41_curve_and_tie": ("94 → 109 → 120" in v41_section and "tie" in v41_section),
                    "counterexample": ("13400126" in ce_text and "10.059" in ce_text),
                    "three_evidence_modes": all(k in body_text for k in ("现场运行", "历史回放", "存档复算")),
                    "no_combined_claim": "从未一起启用并验收" in body_text,
                }

                page.click('.ev-btn[data-ev="release_38"]')
                page.wait_for_timeout(100)
                dlg_open = page.evaluate("document.getElementById('ev-dialog').open")
                dlg_text = page.locator("#ev-body").inner_text()
                page.click("#ev-dialog-close")
                dlg_closed = not page.evaluate("document.getElementById('ev-dialog').open")
                checks["evidence_dialog"] = {
                    "opened": bool(dlg_open),
                    "nonempty": "keep_original" in dlg_text,
                    "closed": bool(dlg_closed),
                }

                srcdoc_len = page.evaluate("document.getElementById('pair-player').getAttribute('srcdoc').length")
                handle = page.query_selector("#pair-player")
                frame = handle.content_frame()
                frame.wait_for_selector("img", state="attached", timeout=30000)
                frame.wait_for_function(
                    "Array.from(document.querySelectorAll('img')).every(i => i.complete && i.naturalWidth > 0)",
                    timeout=30000,
                )
                initial_imgs = _player_image_state(frame)
                lanes_text = frame.evaluate(
                    "(document.getElementById('lanes') || document.body).innerText"
                )
                mode_badge = frame.evaluate(
                    "(document.getElementById('modeBadge') || {textContent: ''}).textContent"
                )
                step_64 = _goto_player_step(frame, 64)
                step_75 = _goto_player_step(frame, 75)

                # Exercise the parent-page jump buttons as well (fall back recorded, not hidden).
                parent_jump_ok = {}
                for st in (64, 75):
                    page.click(f'[data-player-step="{st}"]')
                    page.wait_for_timeout(350)
                    pv = frame.evaluate(
                        "(document.getElementById('posNum') || {textContent: ''}).textContent.trim()"
                    )
                    parent_jump_ok[str(st)] = (pv == str(st))

                checks["embedded_replay"] = {
                    "srcdoc_length": srcdoc_len,
                    "mode_badge": mode_badge,
                    "initial_images": initial_imgs,
                    "dual_lane_labels": ("原版" in lanes_text and "候选" in lanes_text),
                    "step_64": step_64,
                    "step_75": step_75,
                    "parent_buttons_jumped": parent_jump_ok,
                }

                desktop_overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                checks["desktop_overflow_px"] = desktop_overflow

                # Narrow / mobile viewport pass on the same isolated copy.
                page.set_viewport_size({"width": 390, "height": 844})
                page.goto(file_url, wait_until="load", timeout=60000)
                page.wait_for_timeout(600)
                mobile_overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                mobile_cells = page.locator("#matrix button.cell").count()
                mobile_fails = page.locator("#matrix button.cell.miss").count()
                box = page.locator("#pair-player").bounding_box()
                page.click('#matrix button.cell[data-seed="7801062"]')
                mobile_detail_ok = "7801062" in page.locator("#case-detail").inner_text()
                checks["mobile_390"] = {
                    "overflow_px": mobile_overflow,
                    "cells": mobile_cells,
                    "failures": mobile_fails,
                    "player_width": box["width"] if box else None,
                    "matrix_clickable": mobile_detail_ok,
                }
                ctx.close()
            finally:
                browser.close()
    except Exception as exc:
        report["fatal_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    checks = report["checks"]
    ok = not report.get("fatal_error")
    criteria = [
        bool(checks.get("title") and "机械臂 Harness 如何从失败轨迹中改进自己" in checks.get("title", "")),
        checks.get("matrix_desktop", {}).get("cells") == 80,
        checks.get("matrix_desktop", {}).get("failures") == 4,
        checks.get("default_selected_seed") == "7801062",
        checks.get("matrix_interaction", {}).get("after_7800707_contains_seed") is True,
        all(checks.get("matrix_interaction", {}).get("selected_7801062_contains", {}).values())
        and checks.get("matrix_interaction", {}).get("pressed") == "true",
        all(checks.get("decisions", {}).values()),
        checks.get("evidence_dialog", {}).get("opened") is True
        and checks.get("evidence_dialog", {}).get("nonempty") is True
        and checks.get("evidence_dialog", {}).get("closed") is True,
        checks.get("embedded_replay", {}).get("srcdoc_length", 0) > 10000,
        checks.get("embedded_replay", {}).get("initial_images", {}).get("total", 0) > 0
        and checks.get("embedded_replay", {}).get("initial_images", {}).get("decoded")
        == checks.get("embedded_replay", {}).get("initial_images", {}).get("total"),
        checks.get("embedded_replay", {}).get("dual_lane_labels") is True,
        checks.get("embedded_replay", {}).get("step_64", {}).get("ok") is True,
        checks.get("embedded_replay", {}).get("step_75", {}).get("ok") is True,
        checks.get("desktop_overflow_px", 999) <= 1,
        checks.get("mobile_390", {}).get("overflow_px", 999) <= 1,
        checks.get("mobile_390", {}).get("cells") == 80
        and checks.get("mobile_390", {}).get("failures") == 4,
        (checks.get("mobile_390", {}).get("player_width") or 999) <= 390,
        checks.get("mobile_390", {}).get("matrix_clickable") is True,
        len(report["external_requests"]) == 0,
        len(report["page_errors"]) == 0,
    ]
    report["criteria_count"] = len(criteria)
    report["criteria_passed"] = sum(1 for c in criteria if c)
    report["passed"] = bool(ok and all(criteria))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "browser.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def _require_empty_dir(d: Path) -> None:
    if any(d.iterdir()):
        raise RuntimeError(f"temporary directory is not empty: {d}")


def _require_empty_dir_except(d: Path, only: Path) -> None:
    entries = list(d.iterdir())
    if len(entries) != 1 or entries[0] != only:
        raise RuntimeError(f"unexpected extra files in temporary directory: {entries}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline browser check for self-contained showcase HTML.")
    parser.add_argument("html", help="Path to standalone index.html")
    parser.add_argument("out", help="New output directory for browser.json (must not exist)")
    parser.add_argument("--executable-path", default=None, help="Optional Chromium executable path")
    args = parser.parse_args(argv)
    report = run_check(Path(args.html), Path(args.out), executable_path=args.executable_path)
    print(json.dumps({"passed": report["passed"], "criteria": f"{report.get('criteria_passed')}/{report.get('criteria_count')}",
                      "external_requests": len(report["external_requests"]),
                      "page_errors": len(report["page_errors"]),
                      "out": str(Path(args.out) / "browser.json")}, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
