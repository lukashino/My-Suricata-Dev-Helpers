#!/usr/bin/env python3
# PreToolUse hook for Bash: deny commands that publish outside this machine
# (git push, write subcommands of gh and scdev). Read-only commands pass.
# Tests: test_block_external.py

import json
import os
import re
import shlex
import sys

SHELLS = {"sh", "bash", "zsh", "dash"}
SHELL_OPTS_WITH_ARG = {"-o", "+o", "-O", "+O"}
HEREDOC = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
# a heredoc body is data unless a shell (or ssh) on that line reads it as commands
HEREDOC_READERS = re.compile(r"(^|[\s;&|(])(bash|sh|zsh|dash|ssh)(\s|$)")
SEPARATORS = set(";&|()\n")
PUNCTUATION = ";&|()<>\n"
# shlex returns a run of punctuation as one token (">&" in 2>&1, ")>" in (a)>f): split it into
# redirection operators and separator runs
OPERATORS = re.compile(r"&>>?|[<>]&|>>|>\||<<<?|<>|[<>]|[;&|()\n]+")

GIT_BLOCKED = {"push", "send-email"}
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env",
                     "--super-prefix"}

# gh: group -> read-only actions (None: every action is read-only)
GH_READ = {
    "pr": {"view", "list", "diff", "checks", "status", "checkout"},
    "issue": {"view", "list", "status"},
    "repo": {"view", "list", "clone"},
    "run": {"view", "list", "watch", "download"},
    "workflow": {"view", "list"},
    "release": {"view", "list", "download"},
    "gist": {"view", "list"},
    "label": {"list"},
    "cache": {"list"},
    "auth": {"status"},
    "search": None,
    "browse": None,
    "status": None,
    "help": None,
    "version": None,
}
GH_API_WRITE_FLAGS = {"-f", "-F", "--field", "--raw-field", "--input"}
# every built-in gh command: a `gh` word that is an argument is checked only when one follows it
GH_COMMANDS = set(GH_READ) | {"agent-task", "alias", "api", "attestation", "codespace",
                              "completion", "config", "copilot", "extension", "gpg-key", "org",
                              "preview", "project", "ruleset", "secret", "ssh-key", "variable"}

# scdev: nested read-only command tree (None: anything below is read-only)
SCDEV_READ = {
    "issue": "ISSUE",
    "issues": None,
    "check": None,
    "roadmap": None,
    "reports": None,
    "completions": None,
    "tree": None,
    "config": None,
    "help": None,
    "pr": {"list": None},
    "redmine": {"versions": None, "trackers": None, "statuses": None, "groups": None,
                "roles": None, "users": {"ls": None, "get": None}},
    "gh": {"ghsa": {"ls": None}},
}

# scdev groups that can write, with the word that must follow (None: any): a `scdev` word that
# is an argument is checked only when it starts one of these
SCDEV_WRITE = {"issue": None, "pr": None, "mr": None, "redmine": None, "fd": None,
               "freshdesk": None, "gh": {"ghsa"}}

ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
KEYWORDS = {"if", "then", "elif", "else", "do", "while", "until", "!", "{"}
# commands that run the command following their own options: wrapper -> options taking a value
WRAPPERS = {
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U", "-r", "-t", "--user",
             "--group", "--host", "--prompt", "--chdir", "--chroot"},
    "doas": {"-u", "-C"},
    "env": {"-u", "-C", "--unset", "--chdir"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "-n", "--class", "--classdata"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "time": {"-f", "-o", "--format", "--output"},
    "exec": {"-a"},
    "command": set(),
    "builtin": set(),
    "nohup": set(),
    "setsid": set(),
}
# positional arguments of the wrapper itself, before the command
WRAPPER_ARGS = {"timeout": 1}

REASON = ("Blocked by luk-dev hook: publishing outside this machine (push, PR/issue writes, "
          "ticket edits) is the user's job. Stop and give the user the exact command to run.")


def strip_heredocs(command):
    out = []
    pending = []
    for line in command.split("\n"):
        if pending:
            strip_tabs, delim, keep = pending[0]
            if (line.lstrip("\t") if strip_tabs else line) == delim:
                pending.pop(0)
            elif keep:
                out.append(line)
            continue
        out.append(line)
        keep = bool(HEREDOC_READERS.search(line))
        for m in HEREDOC.finditer(line):
            pending.append((m.group(1) == "-", m.group(3), keep))
    return "\n".join(out)


def segments(command):
    """The words of each simple command, without redirections and their targets."""
    lex = shlex.shlex(command, posix=True, punctuation_chars=PUNCTUATION)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    seg = []
    redirect_target = False
    for tok in lex:
        if not tok or not set(tok) <= set(PUNCTUATION):
            if not redirect_target:
                seg.append(tok)
            redirect_target = False
            continue
        for op in OPERATORS.findall(tok):
            redirect_target = False
            if set(op) <= SEPARATORS:
                if seg:
                    yield seg
                seg = []
            else:
                # shlex splits the fd off (2>&1 -> 2 >& 1); a lone number argument dropped
                # with it is never a subcommand name
                if seg and seg[-1].isdigit():
                    seg.pop()
                redirect_target = True
    if seg:
        yield seg


def positional(args, opts_with_arg=()):
    """Non-option arguments, skipping the values of options that take one."""
    out = []
    skip = False
    for a in args:
        if skip:
            skip = False
        elif a in opts_with_arg:
            skip = True
        elif not a.startswith("-"):
            out.append(a)
    return out


def git_blocked(args):
    sub = positional(args, GIT_OPTS_WITH_ARG)
    return bool(sub) and sub[0] in GIT_BLOCKED


def gh_blocked(args, strict=True):
    pos = positional(args, {"-R", "--repo", "--hostname"})
    if not pos or args[0] in ("--version", "--help", "-h"):
        return False
    group = pos[0]
    if not strict and group not in GH_COMMANDS:
        return False
    if group == "api":
        return gh_api_blocked(args[args.index("api") + 1:])
    if group not in GH_READ:
        return True
    allowed = GH_READ[group]
    if allowed is None or len(pos) < 2 or "--help" in args or "-h" in args:
        return False
    return pos[1] not in allowed


def gh_api_blocked(args):
    method = None
    write = False
    for i, a in enumerate(args):
        if a in ("-X", "--method") and i + 1 < len(args):
            method = args[i + 1].upper()
        elif a.startswith("--method="):
            method = a.split("=", 1)[1].upper()
        elif a.startswith("-X"):
            method = a[2:].upper()
        elif (a in GH_API_WRITE_FLAGS or a.startswith(("--field=", "--raw-field=", "--input="))
              or a[:2] in ("-f", "-F")):
            write = True
    pos = positional(args, {"-X", "--method", "-H", "--header", "-f", "-F", "--field",
                            "--raw-field", "--input", "-q", "--jq", "-t", "--template",
                            "--hostname", "--cache"})
    if pos and pos[0] == "graphql":
        return any(re.search(r"\bmutation\b", a, re.I) for a in args)
    if method is None:
        method = "POST" if write else "GET"
    return method != "GET"


def scdev_blocked(args, strict=True):
    # clap prints help and exits before running any subcommand
    if "--help" in (args[:args.index("--")] if "--" in args else args):
        return False
    pos = positional(args)
    if not strict:
        if not pos or pos[0] not in SCDEV_WRITE:
            return False
        following = SCDEV_WRITE[pos[0]]
        if following is not None and (len(pos) < 2 or pos[1] not in following):
            return False
    node = SCDEV_READ
    for p in pos:
        if node is None:
            return False
        if node == "ISSUE":
            # `scdev issue <id>` reads; `scdev issue [<id>] create` and `issue update <id>` write
            return "create" in pos or "update" in pos
        if p not in node:
            return True
        node = node[p]
    return False


def shell_command_arg(args):
    """The command string of `sh [options] -c CMD`, also for clusters like -lc."""
    has_c = False
    skip = False
    for a in args:
        if skip:
            skip = False
        elif a in SHELL_OPTS_WITH_ARG:
            skip = True
        elif a.startswith("-") and not a.startswith("--"):
            has_c = has_c or "c" in a[1:]
        elif not a.startswith("--"):
            return a if has_c else None
    return None


def command_index(tokens):
    """Index of the word the shell runs: past assignments, keywords and wrappers."""
    i = 0
    while i < len(tokens):
        name = os.path.basename(tokens[i])
        if ASSIGNMENT.match(tokens[i]) or tokens[i] in KEYWORDS:
            i += 1
        elif name in WRAPPERS:
            i += 1
            while i < len(tokens) and tokens[i].startswith("-"):
                if name == "command" and tokens[i] in ("-v", "-V"):
                    # a lookup: the words that follow are names, none is run
                    return i
                i += 2 if tokens[i] in WRAPPERS[name] else 1
            i += WRAPPER_ARGS.get(name, 0)
        else:
            break
    return i


def blocked_tokens(tokens):
    # The command word is held to the allowlists. Later words are mostly arguments
    # (`dnf install gh glab`, `for t in gh scdev git`), but a wrapper not known here may run
    # them (`xargs gh pr create`): those are denied only when they read as a known write.
    cmd = command_index(tokens)
    for i, tok in enumerate(tokens):
        if i < cmd:
            continue
        name = os.path.basename(tok)
        rest = tokens[i + 1:]
        strict = i == cmd
        if name in SHELLS:
            inner = shell_command_arg(rest)
            if inner is not None:
                return blocked(inner)
        if name == "eval":
            return blocked(" ".join(rest))
        if name == "git":
            verdict = git_blocked(rest)
        elif name == "gh":
            verdict = gh_blocked(rest, strict)
        elif name == "scdev":
            verdict = scdev_blocked(rest, strict)
        else:
            continue
        if verdict or strict:
            return verdict
    return False


def blocked(command):
    command = strip_heredocs(command.replace("\\\n", " "))
    return any(blocked_tokens(seg) for seg in segments(command))


# Used when the command cannot be parsed (unbalanced quotes): mirrors the allowlists roughly,
# erring on the side of denying.
FALLBACK = re.compile(
    r"\bgit\b(?![^\n;&|]*\bstash\b)[^\n;&|]*\spush\b"
    r"|\bgh\s+(?!(?:pr|issue|run|repo|release|workflow|gist|label|cache)\s+"
    r"(?:view|list|diff|checks|status|watch|download|clone)\b|search\b|auth\s+status\b"
    r"|browse\b|status\b|-)\S"
    r"|\bscdev\s+(?:pr\s+(?!list\b)|issue\b[^\n;&|]*\b(?:create|update)\b|redmine\s+(?!versions|trackers"
    r"|statuses|groups|roles|users\s+(?:ls|get)\b)|gh\s+(?!ghsa\s+ls\b))")


def main():
    data = json.load(sys.stdin)
    command = data.get("tool_input", {}).get("command", "")
    try:
        deny = blocked(command)
    except Exception:
        # unbalanced quotes etc.: fall back to a conservative pattern
        deny = bool(FALLBACK.search(command))
    if deny:
        json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                          "permissionDecision": "deny",
                                          "permissionDecisionReason": REASON}}, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
