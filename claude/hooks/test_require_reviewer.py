#!/usr/bin/env python3
# Run: python3 luk-dev/claude/hooks/test_require_reviewer.py

import json
import os
import subprocess
import sys
import tempfile
import uuid

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "require-reviewer.py")


def user(text, **extra):
    return dict({"type": "user", "uuid": str(uuid.uuid4()), "message": {"content": text}}, **extra)


def bash(command, cwd="/home/x/suricata"):
    return {"type": "assistant", "cwd": cwd, "message": {"content": [
        {"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex, "name": "Bash",
         "input": {"command": command}}]}}


def agent(subagent_type):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex, "name": "Agent",
         "input": {"subagent_type": subagent_type, "prompt": "x"}}]}}


def tool_result():
    return {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}}


PR = "Can you review https://github.com/OISF/suricata/pull/16835 ?"
MR = "validate https://gitlab.oisf.net/dev/suricata/-/merge_requests/1469/ against the ticket"

# name, transcript, expected word in the block reason (None: stop allowed)
CASES = [
    ("plain question", [user("how does flow bypass work?")], None),
    ("PR review, no reviewer", [user(PR), bash("gh pr view 16835"), tool_result()], "pull/16835"),
    ("MR review, no reviewer", [user(MR), bash("glab mr view 1469")], "review"),
    ("PR review, general agent only", [user(PR), agent("general-purpose")], "review"),
    ("PR review with reviewer", [user(PR), agent("suricata-reviewer")], None),
    ("PR link without a review verb", [user("summarize https://github.com/OISF/suricata/pull/1")],
     None),
    ("review verb without a link", [user("review my notes on bypass")], None),
    ("second review after a reviewed first one",
     [user(PR), agent("suricata-reviewer"), user(MR), bash("glab mr view 1469")], "1469"),
    ("follow-up on a reviewed PR is not a new review",
     [user(PR), agent("suricata-reviewer"),
      user("check the second comment on https://github.com/OISF/suricata/pull/16835 again")],
     None),
    ("SV merge request", [user("review https://gitlab.oisf.net/dev/suricata-verify/-/merge_requests/3")],
     None),
    ("own commits are not checked", [user("fix 9001"), bash("git commit -m 'flow: fix'")], None),
    ("user waives the review", [user(PR + " quick look only, no review agent, skip review")],
     None),
    ("meta and injected entries are not prompts",
     [user(PR, isMeta=True), user("<task-notification>" + PR + "</task-notification>"),
      user("Base directory for this skill: x\n" + PR)], None),
    ("subagent entries are ignored",
     [user(PR), dict(agent("suricata-reviewer"), isSidechain=True)], "review"),
]


def run(lines, session, stop_hook_active=False):
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
        for entry in lines:
            f.write(json.dumps(entry, separators=(",", ":")) + "\n")
        f.write("not json\n")
        path = f.name
    try:
        proc = subprocess.run(
            [sys.executable, HOOK], capture_output=True, text=True, timeout=20,
            input=json.dumps({"session_id": session, "transcript_path": path,
                              "stop_hook_active": stop_hook_active}))
    finally:
        os.unlink(path)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout) if proc.stdout else None


def main():
    failed = 0
    for name, lines, expect in CASES:
        out = run(lines, "test-" + uuid.uuid4().hex)
        ok = (out is None) if expect is None else (
            out is not None and out.get("decision") == "block" and expect in out["reason"])
        if not ok:
            failed += 1
            print("FAIL: %s: got %r" % (name, out))

    # one nudge per trigger, and none while a stop hook is already active
    session = "test-" + uuid.uuid4().hex
    lines = [user(PR)]
    first, second = run(lines, session), run(lines, session)
    if first is None or second is not None:
        failed += 1
        print("FAIL: nudge once per trigger: %r then %r" % (first, second))
    if run(lines, "test-" + uuid.uuid4().hex, stop_hook_active=True) is not None:
        failed += 1
        print("FAIL: stop_hook_active must not block")

    # fails open
    proc = subprocess.run([sys.executable, HOOK], capture_output=True, text=True,
                          input=json.dumps({"transcript_path": "/nonexistent"}))
    if proc.returncode != 0 or proc.stdout:
        failed += 1
        print("FAIL: missing transcript must not block")

    print("%d cases, %d failed" % (len(CASES) + 3, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
