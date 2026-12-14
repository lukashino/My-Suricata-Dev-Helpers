#!/usr/bin/env python3
# Stop hook: before a turn ends, check that a PR/MR review asked for in this session is backed by
# a `suricata-reviewer` agent dispatched after the request. If not, block the stop once per
# reviewed change and tell the model to dispatch one, or to say in its answer that no reviewer
# run backs the report. It never blocks twice for the same change and fails open on any error.
# Own changes are not checked here: commits are too ambiguous in a transcript (scratch
# repositories, fixups after the review); CLAUDE.md and the change workflow cover those.
# Tests: test_require_reviewer.py

import json
import os
import re
import sys
import tempfile

REVIEWER = "suricata-reviewer"

# a request to review someone's Suricata change: a PR/MR link plus a review verb in one prompt
CHANGE_LINK = re.compile(r"github\.com/OISF/suricata/pull/\d+"
                         r"|gitlab\.oisf\.net/[\w./-]*?/suricata/-/merge_requests/\d+", re.I)
REVIEW_VERB = re.compile(r"\b(review|validate|verify|check)\b", re.I)
# the user waives the review for this session
WAIVER = re.compile(r"\b(no|skip|without)\s+(the\s+)?(review|reviewer)\b", re.I)

REASON = (
    "Blocked once by the luk-dev hook: this session was asked to review {what} and no "
    "`suricata-reviewer` agent was dispatched since. Dispatch a NEW one now (base ref, head as a "
    "local ref, ticket, intended behavior, the PR/MR description verbatim in a file, the SV "
    "checkout with its base and head; not your findings), verify what it reports, then "
    "answer. If the request was not a review of the change, say in the first line of your answer "
    "that no reviewer run backs it.")


def prompt_text(entry):
    """Text of a prompt the user typed, '' for tool results, meta and injected entries."""
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isSidechain"):
        return ""
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
            return ""
        content = "\n".join(c.get("text", "") for c in content
                            if isinstance(c, dict) and c.get("type") == "text")
    if not isinstance(content, str):
        return ""
    content = re.sub(r"<system-reminder>.*?</system-reminder>", "", content, flags=re.S).strip()
    if content.startswith(("<", "Base directory for this skill", "[SYSTEM NOTIFICATION")):
        return ""
    return content


reviewed = set()


def tool_uses(entry):
    if entry.get("type") != "assistant" or entry.get("isSidechain"):
        return []
    content = (entry.get("message") or {}).get("content")
    if not isinstance(content, list):
        return []
    return [c for c in content if isinstance(c, dict) and c.get("type") == "tool_use"]


def pending(lines):
    """The first PR/MR link the user asked to review that no reviewer dispatch follows, or None."""
    waiting = []
    for line in lines:
        # cheap prefilter: transcripts hold many large entries that are neither
        if '"type":"user"' not in line and '"tool_use"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        text = prompt_text(entry)
        if text:
            if WAIVER.search(text):
                return None
            if REVIEW_VERB.search(text):
                for link in CHANGE_LINK.findall(text):
                    link = link.lower()
                    if link not in waiting and link not in reviewed:
                        waiting.append(link)
            continue
        for use in tool_uses(entry):
            if use.get("name") in ("Agent", "Task") and \
                    (use.get("input") or {}).get("subagent_type") == REVIEWER:
                # a later prompt about a change already reviewed is a follow-up, not a new review
                reviewed.update(waiting)
                waiting = []
    return waiting[0] if waiting else None


def already_nudged(session_id, trigger_id):
    """True when this trigger was reported before; records it otherwise."""
    state_dir = os.path.join(tempfile.gettempdir(), "claude-require-reviewer-%d" % os.getuid())
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    path = os.path.join(state_dir, re.sub(r"[^A-Za-z0-9_-]", "_", session_id or "unknown"))
    try:
        with open(path) as f:
            if f.read().strip() == trigger_id:
                return True
    except OSError:
        pass
    with open(path, "w") as f:
        f.write(trigger_id)
    return False


def main():
    try:
        data = json.load(sys.stdin)
        if data.get("stop_hook_active"):
            return 0
        with open(data["transcript_path"], errors="replace") as f:
            trigger = pending(f)
        if trigger is None:
            return 0
        if already_nudged(data.get("session_id", ""), trigger):
            return 0
        json.dump({"decision": "block", "reason": REASON.format(what=trigger)}, sys.stdout)
    except Exception:
        # never keep a session from stopping because of this hook
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
