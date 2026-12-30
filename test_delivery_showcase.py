import hashlib
import json
import shutil
import sys
import tempfile
import types
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from delivery import showcase

FAKE_PLAYER = (
    '<!doctype html><html lang="zh-CN"><body><div id="fake-pair-player">MOCK_PAIR_PLAYER</div>'
    '<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">'
    + "<!-- padding " + "x" * 400 + " --></body></html>"
)


def fake_pair_module():
    mod = types.ModuleType("delivery.pair")
    mod.PAIR_SEEDS = (9800275, 9800037)

    def build_payload(mode="archive", seeds=(9800275, 9800037)):
        if mode != "archive":
            raise AssertionError(f"unexpected mode {mode}")
        return {"mode": mode, "seeds": list(seeds)}

    def render_player(payload):
        return FAKE_PLAYER.replace("MOCK_PAIR_PLAYER", f"MOCK_PAIR_PLAYER_{payload['seeds'][0]}")

    mod.build_payload = build_payload
    mod.render_player = render_player
    return mod


class _IframeParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.iframes = []
        self.buttons = []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if tag == "iframe":
            self.iframes.append(d)
        elif tag == "button":
            self.buttons.append(d)


def parse_iframes(text):
    p = _IframeParser()
    p.feed(text)
    return p


class ShowcaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base_data = showcase.build_data()

    def test_recomputed_numbers_from_raw_evidence(self):
        d = self.base_data
        m = d["matrix"]
        self.assertEqual((m["total"], m["successes"], m["failures"], m["all_pass_tasks"]), (80, 76, 4, 8))
        self.assertEqual(set(m["failed_seeds"]), {7800707, 7801011, 7801062, 7801571})
        self.assertEqual(len(m["cells"]), 80)
        c7801062 = next(c for c in m["cells"] if c["seed"] == 7801062)
        self.assertFalse(c7801062["success"])
        self.assertEqual(c7801062["steps"], 66)
        self.assertAlmostEqual(c7801062["drift_mm"], 10.0743, places=3)
        self.assertEqual(c7801062["rejected_action"], "release")
        self.assertTrue(c7801062["checkpoint_compliant"] and c7801062["carried_in_air"])
        self.assertTrue(c7801062["followup"]["diagnostic_success"])
        self.assertEqual(c7801062["cand_steps"], 75)

        v38 = d["v38"]
        self.assertEqual(v38["decision"], "keep_original")
        self.assertFalse(v38["accepted"])
        self.assertEqual(v38["final_runs"], 0)
        self.assertEqual((v38["train"]["current"], v38["train"]["candidate"]), (76, 80))
        self.assertEqual((v38["validation"]["current"], v38["validation"]["candidate"]), (80, 80))
        self.assertEqual(v38["train"]["extra_steps"], 44)
        self.assertEqual((v38["safety"]["current_late_missed"], v38["safety"]["candidate_late_missed"]), (259, 58))

        v39 = d["v39"]
        f = v39["final"]
        self.assertEqual((f["current"], f["candidate"], f["gained"], f["lost"], f["extra_steps"]), (69, 80, 11, 0, 124))
        self.assertEqual(v39["action"], "accept_candidate_opt_in")
        self.assertTrue(v39["accepted"])
        self.assertEqual(v39["comparison"]["ordinary"]["baseline_failures"], 0)
        self.assertEqual(v39["comparison"]["targeted"]["baseline_failures"], 11)
        self.assertEqual(v39["comparison"]["targeted"]["episodes"], 160)
        self.assertAlmostEqual(v39["rule"]["threshold"], 0.048660727894975234, places=20)
        self.assertEqual(v39["demo_case"]["current_steps"], 64)
        self.assertEqual(v39["demo_case"]["candidate_steps"], 75)
        self.assertAlmostEqual(v39["demo_case"]["final_error_mm"], 11.52, places=2)

        v41 = d["v41"]
        self.assertEqual([r["ctrl"] for r in v41["cost_rows"]], [94, 109, 109, 120])
        self.assertEqual(v41["winners"], ["tie", "tie"])
        self.assertFalse(v41["defaults_changed"])
        self.assertEqual(v41["shared_starts"], 120)
        self.assertEqual((v41["original_success"], v41["original_controlled"]), (109, 70))
        stop = next(r for r in v41["cost_rows"] if r["key"] == "25.0+stop")
        self.assertEqual((stop["executions"], stop["reads0"], stop["reads38"]), (290, 18600, 11094))
        self.assertEqual(v41["counterexample"]["seed"], 13400126)
        self.assertAlmostEqual(v41["counterexample"]["drift_mm"], 10.059, places=3)
        self.assertEqual(v41["counterexample"]["contacts"], [2, 2, 2, 2, 2])

        lim = d["limits"]
        self.assertEqual((lim["r34"]["candidate"], lim["r34"]["greedy"]), (133, 136))
        self.assertEqual((lim["s352"]["keep_controlled"], lim["s352"]["stop_controlled"], lim["s352"]["close_controlled"]), (0, 0, 0))

    def test_generate_self_contained_manifest_and_copy_phrases(self):
        fake_mod = fake_pair_module()
        expected_player = fake_mod.render_player({"seeds": [9800275]})
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "showcase-out"
            with mock.patch.dict(sys.modules, {"delivery.pair": fake_mod}):
                ret = showcase.generate(out)
            self.assertEqual(ret, out)
            html_path = out / "index.html"
            manifest_path = out / "manifest.json"
            self.assertTrue(html_path.is_file() and manifest_path.is_file())

            raw_html = html_path.read_bytes()
            html_text = raw_html.decode("utf-8")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["html_sha256"], hashlib.sha256(raw_html).hexdigest())
            self.assertEqual(manifest["data_summary"]["matrix"]["successes"], 76)
            self.assertEqual(manifest["data_summary"]["matrix"]["failures"], 4)
            self.assertEqual(manifest["data_summary"]["v39"]["final_current"], 69)
            self.assertEqual(manifest["data_summary"]["v39"]["gained"], 11)
            self.assertEqual(manifest["data_summary"]["v39"]["lost"], 0)
            self.assertEqual(manifest["data_summary"]["v39"]["extra_steps"], 124)
            self.assertEqual(manifest["data_summary"]["v38"]["final_runs"], 0)

            self.assertEqual(len(manifest["sources"]), len(showcase.SOURCE_PATHS))
            for entry in manifest["sources"]:
                rel = entry["path"]
                self.assertFalse(Path(rel).is_absolute())
                self.assertNotIn("..", Path(rel).parts)
                actual_sha = hashlib.sha256((showcase.ROOT / rel).read_bytes()).hexdigest()
                self.assertEqual(entry["sha256"], actual_sha)

            parser = parse_iframes(html_text)
            self.assertEqual(len(parser.iframes), 1)
            srcdoc = parser.iframes[0]["srcdoc"]
            self.assertEqual(srcdoc, expected_player)

            cell_btns = [b for b in parser.buttons if "cell" in (b.get("class") or "").split()]
            miss_btns = [b for b in parser.buttons if "miss" in (b.get("class") or "").split()]
            self.assertEqual(len(cell_btns), 80)
            self.assertEqual(len(miss_btns), 4)
            pressed = [b for b in cell_btns if b.get("aria-pressed") == "true"]
            self.assertEqual(len(pressed), 1)
            self.assertEqual(pressed[0].get("data-seed"), "7801062")

            self.assertIn("<title>机械臂 Harness 如何从失败轨迹中改进自己</title>", html_text)
            for phrase in (
                "<svg", "技能准入", "Monitor 监测", "Gate 门禁", "能力画像", "记录（轨迹档案）", "人决定的范围",
                "keep_original", "final_runs = 0", "最终测试运行 0 次", "80 → 80", "76 → 80",
                "accept_candidate_opt_in", "默认控制器不切换", "west_x_leg_m2", "0.048660727894975234",
                "69 → 80", "+124 步", "94 → 109 → 120", 'winners = ["tie", "tie"]', "共享 120 例",
                "executions", "sensitivity", "13400126", "10.059 mm", "mismatch = false", "没有独立续跑证据",
                "7801062", "不补记正式成绩", "rollback", "3.9 与 4.1 的候选从未一起启用并验收",
                "现场运行", "历史回放", "存档复算",
            ):
                self.assertIn(phrase, html_text, f"missing phrase: {phrase}")

            self.assertNotIn('href="../', html_text)
            self.assertNotIn('src="../', html_text)
            self.assertNotIn('href="http', html_text)
            self.assertNotIn('src="http', html_text)
            self.assertNotIn("<script src=", html_text.lower())
            self.assertNotIn('rel="stylesheet"', html_text.lower())
            js_text = (showcase.HERE / "showcase.js").read_text(encoding="utf-8")
            self.assertNotIn("fetch(", js_text)
            self.assertNotIn("XMLHttpRequest", js_text)

            # Copy index.html alone into an unrelated empty directory: nothing else is needed.
            solo_dir = Path(tmp) / "solo-empty"
            solo_dir.mkdir()
            shutil.copy2(html_path, solo_dir / "index.html")
            self.assertEqual(sorted(p.name for p in solo_dir.iterdir()), ["index.html"])
            solo_text = (solo_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn("srcdoc=", solo_text)
            self.assertIn("showcase-data", solo_text)

    def test_refuses_overwrite_and_never_touches_existing_files(self):
        fake_mod = fake_pair_module()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "existing"
            out.mkdir()
            marker = out / "keep.txt"
            marker.write_text("precious", encoding="utf-8")
            with mock.patch.dict(sys.modules, {"delivery.pair": fake_mod}):
                with self.assertRaises(FileExistsError):
                    showcase.generate(out)
            self.assertEqual(marker.read_text(encoding="utf-8"), "precious")
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["keep.txt"])

    def _make_evidence_copy(self, base: Path) -> Path:
        root = base / "evidence"
        for rel in showcase.SOURCE_PATHS:
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(showcase.ROOT / rel, dst)
        return root

    def test_tampered_evidence_is_rejected_and_creates_no_output(self):
        scenarios = []

        def t_matrix_jsonl(obj):
            rows = obj.splitlines()
            rec = json.loads(rows[0])
            rec["success"] = not rec["success"]
            rows[0] = json.dumps(rec, ensure_ascii=False)
            return "\n".join(rows) + "\n"
        scenarios.append(("3.7 cases flip success", "results/phase3-7-grade/cases.jsonl", t_matrix_jsonl))

        scenarios.append(("3.7 total successes tamper", "results/phase3-7-grade/verification.json",
                          lambda txt: json.dumps({**json.loads(txt), "total": {**json.loads(txt)["total"], "successes": 75}})))

        def t_39_cases(txt):
            rows = [json.loads(l) for l in txt.splitlines() if l.strip()]
            for r in rows:
                if r["candidate"]["success"]:
                    r["candidate"]["success"] = False
                    break
            return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
        scenarios.append(("3.9 per-case candidate success flip", "results/phase3-9-final-grade-v2/cases.jsonl", t_39_cases))

        scenarios.append(("3.9 final gained tamper", "results/phase3-9-final-grade-v2/verification.json",
                          lambda txt: json.dumps({**json.loads(txt), "total": {**json.loads(txt)["total"], "gained": 10}})))

        scenarios.append(("3.9 release action tamper", "results/phase3-9-release-v2/assessment.json",
                          lambda txt: json.dumps({**json.loads(txt), "action": "keep_original"})))

        def t_38_release(txt):
            d = json.loads(txt)
            d["decision"]["final_runs"] = 5
            return json.dumps(d)
        scenarios.append(("3.8 final_runs tamper", "results/phase3-8-release/assessment.json", t_38_release))

        scenarios.append(("4.1 winners tamper", "results/phase4-1/assessment.json",
                          lambda txt: json.dumps({**json.loads(txt), "winners": ["targeted", "targeted"]})))

        def t_41_final_cases(txt):
            rows = [json.loads(l) for l in txt.splitlines() if l.strip()]
            rows[0]["metrics"]["25.0+stop"]["controlled"] = False
            return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
        scenarios.append(("4.1 controlled flip in final cases", "results/phase4-1/final/cases.jsonl", t_41_final_cases))

        scenarios.append(("3.4 rollback removed", "results/phase3-4-release/assessment.json",
                          lambda txt: json.dumps({**json.loads(txt), "events": []})))

        fake_mod = fake_pair_module()
        for label, rel, transform in scenarios:
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory() as tmp:
                    tmp_path = Path(tmp)
                    ev_root = self._make_evidence_copy(tmp_path / label)
                    target = ev_root / rel
                    target.write_text(transform(target.read_text(encoding="utf-8")), encoding="utf-8")
                    out = tmp_path / "out-should-not-exist"
                    with mock.patch.dict(sys.modules, {"delivery.pair": fake_mod}):
                        with self.assertRaises((ValueError, KeyError)):
                            showcase.generate(out, evidence_root=ev_root)
                    self.assertFalse(out.exists(), f"{label} left an output directory behind")

    def test_real_delivery_pair_embeds_exact_rendered_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "real-pair-showcase"
            showcase.generate(out)
            raw = (out / "index.html").read_bytes()
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["html_sha256"], hashlib.sha256(raw).hexdigest())
            parser = parse_iframes(raw.decode("utf-8"))
            self.assertEqual(len(parser.iframes), 1)
            srcdoc = parser.iframes[0]["srcdoc"]
            self.assertGreater(len(srcdoc), 100_000)
            self.assertEqual(hashlib.sha256(srcdoc.encode("utf-8")).hexdigest(), manifest["player"]["player_html_sha256"])
            self.assertIn(9800275, manifest["player"]["seeds"])
            self.assertEqual(srcdoc.lower().count("<script src="), 0)


if __name__ == "__main__":
    unittest.main()
