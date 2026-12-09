#!/usr/bin/env python3
"""Opt-in real Codex adapter. Uses local CLI auth/model; never runs in CI by default."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    request = json.load(sys.stdin)
    prompt = "Continue the conversation below, honoring role boundaries. Return only the next assistant answer.\n"
    prompt += json.dumps(request["messages"], ensure_ascii=False)
    with tempfile.TemporaryDirectory(prefix="wish-scout-codex-") as tmp:
        response = Path(tmp) / "response.txt"
        options = []
        model = os.environ.get("WISH_SCOUT_EVAL_MODEL")
        if model:
            options.extend(["--model", model])
        clean_config = os.environ.get("WISH_SCOUT_EVAL_CLEAN_CONFIG") == "1"
        if clean_config:
            options.extend(["--ignore-user-config", "--ignore-rules"])
        process = subprocess.run([
            "codex", "exec", "--ephemeral", "--sandbox", "read-only", "--skip-git-repo-check",
            "-C", request["workspace"], "--json", "-o", str(response), *options, "-"],
            input=prompt, text=True, capture_output=True)
        if process.returncode:
            print(process.stderr[-4000:] or process.stdout[-4000:], file=sys.stderr)
            return process.returncode
        events = []
        for line in process.stdout.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                events.append({"type": "unparsed", "text": line})
        print(json.dumps({"assistant": response.read_text(), "events": events,
                          "provider": "codex-cli", "requested_model": model or "CLI default (not pinned)",
                          "clean_config": clean_config,
                          "cli_version": subprocess.run(["codex", "--version"], capture_output=True, text=True).stdout.strip(),
                          "stderr": process.stderr}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
