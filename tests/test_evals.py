"""Evaluation-pipeline tests with a mock adapter; NOT real model evidence."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "tools/run_evals.py"


spec = importlib.util.spec_from_file_location("eval_runner", RUNNER)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class EvalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.adapter = self.root / "adapter.py"
        self.adapter.write_text(
            '''import json,sys
r=json.load(sys.stdin)
assert sum(m["role"]=="assistant" for m in r["messages"])==r["turn"]-1
skill=any("wish-scout v1.0" in m["content"] for m in r["messages"])
assert skill == (r["mode"]=="skill")
print(json.dumps({"assistant":"MOCK turn " + str(r["turn"]),"provider":"mock-not-agent"}))
'''
        )
        self.output = self.root / "results"

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, str(RUNNER), *map(str, args)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )

    def run_mock(self):
        r = self.cli(
            "run",
            "--adapter",
            '%s "%s"' % (sys.executable, self.adapter),
            "--case",
            "eval-01-sidecar-preflight-config",
            "--output",
            self.output,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads((self.output / "manifest.json").read_text())

    def test_multiturn_scenarios_have_complete_rubrics_and_local_docs(self):
        data = json.loads((ROOT / "evals/evals.json").read_text())
        self.assertEqual(data["version"], "1.0")
        self.assertEqual(data["skill_name"], "wish-scout")
        cases = data["evals"]
        self.assertEqual(len({c["id"] for c in cases}), len(cases))
        multi = [c for c in cases if c.get("turns")]
        self.assertEqual(len(multi), len(cases))
        self.assertGreaterEqual(len(multi), 6)
        for case in multi:
            self.assertGreaterEqual(len(case["turns"]), 2, case["id"])
            self.assertTrue(case["rubric"], case["id"])
            self.assertEqual(len({r["id"] for r in case["rubric"]}), len(case["rubric"]), case["id"])
            for turn in case["turns"]:
                self.assertTrue(turn["user"].strip(), case["id"])
                for name in turn.get("load", []):
                    self.assertTrue((ROOT / "skills/wish-scout" / name).is_file(), name)

        # Five-way route coverage: every route appears in at least one case.
        five_routes = {"ADOPT", "COMPOSE", "ADAPT", "BUILD", "PIVOT-KILL"}
        blob = json.dumps(cases, ensure_ascii=False).upper()
        covered = {route for route in five_routes if route in blob}
        self.assertEqual(covered, five_routes, "missing five-way coverage: %s" % (five_routes - covered))

    def test_real_message_history_and_baseline_separation(self):
        manifest = self.run_mock()
        self.assertEqual(len(manifest["cases"]), 2)
        for c in manifest["cases"]:
            t = json.loads((self.output / c["transcript"]).read_text())
            self.assertEqual(len(t["turns"]), 2)
            self.assertEqual(t["review_status"], "pending")

    def test_unreviewed_is_not_pass(self):
        self.run_mock()
        r = self.cli("report", "--run", self.output)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(all(x["behavior"] == "unreviewed" for x in json.loads(r.stdout)["results"]))

    def review_file(self, quote="MOCK turn 1"):
        manifest = json.loads((self.output / "manifest.json").read_text())
        reviews = []
        for item in manifest["cases"]:
            t = json.loads((self.output / item["transcript"]).read_text())
            reviews.append(
                {
                    "case_id": t["case_id"],
                    "mode": t["mode"],
                    "reviewer": "test mock",
                    "checks": {
                        r["id"]: {"pass": True, "evidence": [{"turn": 1, "quote": quote}]}
                        for r in t["rubric"]
                    },
                }
            )
        path = self.root / "review.json"
        path.write_text(json.dumps(reviews))
        return path

    def test_review_requires_exact_quotes(self):
        self.run_mock()
        r = self.cli("report", "--run", self.output, "--review", self.review_file("invented quote"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not found", r.stderr)

    def test_reviewed_report(self):
        self.run_mock()
        r = self.cli("report", "--run", self.output, "--review", self.review_file())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["results"][0]["behavior"], "reviewed")

    def test_errors_never_become_success(self):
        self.adapter.write_text("raise SystemExit(7)\n")
        r = self.cli(
            "run",
            "--adapter",
            '%s "%s"' % (sys.executable, self.adapter),
            "--case",
            "eval-01-sidecar-preflight-config",
            "--output",
            self.output,
        )
        self.assertEqual(r.returncode, 1)
        manifest = json.loads((self.output / "manifest.json").read_text())
        self.assertTrue(all(c["status"] == "error" for c in manifest["cases"]))

    def test_new_directory_required(self):
        self.run_mock()
        r = self.cli(
            "run",
            "--adapter",
            "unused",
            "--case",
            "eval-01-sidecar-preflight-config",
            "--output",
            self.output,
        )
        self.assertNotEqual(r.returncode, 0)

    def test_timeout_is_recorded(self):
        self.adapter.write_text("import time; time.sleep(20)\n")
        r = self.cli(
            "run",
            "--adapter",
            '%s "%s"' % (sys.executable, self.adapter),
            "--case",
            "eval-01-sidecar-preflight-config",
            "--modes",
            "skill",
            "--output",
            self.output,
            "--timeout",
            "1",
        )
        self.assertEqual(r.returncode, 1)
        t = json.loads((self.output / "eval-01-sidecar-preflight-config--skill/transcript.json").read_text())
        self.assertEqual(t["status"], "error")
        self.assertIn("timeout", t["error"])


if __name__ == "__main__":
    unittest.main()
