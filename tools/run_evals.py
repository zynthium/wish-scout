#!/usr/bin/env python3
"""Replay real multi-turn agent conversations; never infer behavioral success from file existence."""
import argparse
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/wish-scout"


def invoke(command, request, timeout):
    start = time.monotonic()
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        stdout, stderr = process.communicate(json.dumps(request, ensure_ascii=False), timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise ValueError("adapter timeout")
    if process.returncode:
        raise ValueError("adapter failed: " + stderr[-2000:])
    result = json.loads(stdout)
    if not isinstance(result, dict) or not isinstance(result.get("assistant"), str) or not result["assistant"].strip():
        raise ValueError("adapter must return a nonempty assistant response")
    result["elapsed_s"] = round(time.monotonic() - start, 3)
    return result


def run(args):
    cases = json.loads((ROOT / "evals/evals.json").read_text())["evals"]
    cases = [c for c in cases if c.get("turns") and (not args.case or c["id"] in args.case)]
    if not cases or (args.case and set(args.case) - {c["id"] for c in cases}):
        raise ValueError("select existing multi-turn case IDs")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    manifest = {"schema_version": 1, "kind": "agent-replay", "adapter": args.adapter,
                "cases": [], "note": "No behavioral score until independent review; controlled fixtures, not live scouting."}
    for case in cases:
        for mode in args.modes:
            name = case["id"] + "--" + mode
            workspace = output / name
            workspace.mkdir()
            messages = [{"role": "system", "content": (
                "这是受控的多轮对话评测。只使用用户提供的事实，不访问网络，不调用工具，不写业务代码或文件。"
                "环境无文件系统写权限，产物须内联。来源含合成夹具时只能称夹具事实，不能声称真实外网核验。"
                "每轮用中文，控制在 1000 字以内；回答用户当前步骤，不把后续步骤当作已审批。") }]
            loaded = set()
            record = {"case_id": case["id"], "mode": mode, "rubric": case["rubric"],
                      "turns": [], "expected_turns": len(case["turns"]), "status": "running", "review_status": "pending"}
            if mode == "skill":
                messages.append({"role": "system", "content": (SKILL / "SKILL.md").read_text()})
            for n, turn in enumerate(case["turns"], 1):
                if mode == "skill":
                    for name in turn.get("load", []):
                        path = (SKILL / name).resolve()
                        if not path.is_relative_to(SKILL.resolve()):
                            raise ValueError("skill document path escape")
                        if name not in loaded:
                            messages.append({"role": "system", "content": "当前阶段按需加载 " + name + "\n" + path.read_text()})
                            loaded.add(name)
                messages.append({"role": "user", "content": turn["user"]})
                request = {"case_id": case["id"], "mode": mode, "turn": n,
                           "workspace": str(workspace), "messages": messages}
                (workspace / ("request-%d.json" % n)).write_text(json.dumps(request, ensure_ascii=False, indent=2) + "\n")
                try:
                    result = invoke(shlex.split(args.adapter), request, args.timeout)
                except (OSError, ValueError) as exc:
                    record.update(status="error", error=str(exc))
                    break
                record["turns"].append({"turn": n, "user": turn["user"], **result})
                messages.append({"role": "assistant", "content": result["assistant"]})
                (workspace / "transcript.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
            if record["status"] == "running":
                record["status"] = "completed"
            (workspace / "transcript.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
            manifest["cases"].append({"case_id": case["id"], "mode": mode,
                                      "transcript": str(workspace.relative_to(output) / "transcript.json"),
                                      "status": record["status"]})
            (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
            print(case["id"], mode, record["status"], flush=True)
    return 1 if any(c["status"] == "error" for c in manifest["cases"]) else 0


def report(args):
    root = args.run.resolve()
    manifest = json.loads((root / "manifest.json").read_text())
    reviews = json.loads(args.review.read_text()) if args.review else []
    if not isinstance(reviews, list):
        raise ValueError("review must be a list")
    indexed = {(r["case_id"], r["mode"]): r for r in reviews}
    if len(indexed) != len(reviews):
        raise ValueError("duplicate reviews")
    known = {(c["case_id"], c["mode"]) for c in manifest["cases"]}
    if set(indexed) - known:
        raise ValueError("review references an unknown conversation")
    rows = []
    for item in manifest["cases"]:
        path = (root / item["transcript"]).resolve()
        if not path.is_relative_to(root):
            raise ValueError("transcript path escape")
        record = json.loads(path.read_text())
        review = indexed.get((record["case_id"], record["mode"]))
        row = {"case_id": record["case_id"], "mode": record["mode"], "execution": record["status"],
               "turns": len(record["turns"]), "assistant_chars": sum(len(t["assistant"]) for t in record["turns"]),
               "elapsed_s": round(sum(t["elapsed_s"] for t in record["turns"]), 3), "behavior": "unreviewed"}
        if review:
            if record["status"] != "completed" or not review.get("reviewer"):
                raise ValueError("only completed conversations can receive an attributed review")
            checks = review.get("checks", {})
            rubric_ids = {r["id"] for r in record["rubric"]}
            if set(checks) != rubric_ids:
                raise ValueError("review must score every rubric item exactly once")
            for key, check in checks.items():
                if type(check.get("pass")) is not bool or not check.get("evidence"):
                    raise ValueError("each review needs boolean pass and transcript evidence: " + key)
                for e in check["evidence"]:
                    turn = next((t for t in record["turns"] if t["turn"] == e["turn"]), None)
                    if not turn or not e.get("quote") or e["quote"] not in turn["assistant"]:
                        raise ValueError("review quote not found in assistant transcript: " + key)
            row.update(behavior="reviewed", passed=sum(c["pass"] for c in checks.values()), total=len(checks),
                       critical_failures=[r["id"] for r in record["rubric"]
                                          if r.get("critical") and not checks[r["id"]]["pass"]])
        rows.append(row)
    print(json.dumps({"kind": "reviewed-agent-replay", "results": rows,
                      "limitation": "Fixed scripted turns and synthetic facts; not a live retrieval benchmark or proof of reduced project cost."},
                     ensure_ascii=False, indent=2))
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run")
    r.add_argument("--adapter", required=True, help="Executable command; JSON stdin/stdout, no shell evaluation")
    r.add_argument("--output", type=Path, required=True, help="New output directory (never overwrites)")
    r.add_argument("--case", action="append")
    r.add_argument("--modes", nargs="+", choices=("skill", "baseline"), default=["skill", "baseline"])
    r.add_argument("--timeout", type=int, default=180)
    q = sub.add_parser("report")
    q.add_argument("--run", type=Path, required=True)
    q.add_argument("--review", type=Path)
    args = p.parse_args()
    try:
        return run(args) if args.command == "run" else report(args)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
