# CLAUDE.md

## Working rules

- **NEVER push, open/comment on PRs or issues, or post anything externally**
  Local commits and branches are fine; the user publishes. A hook blocks such commands: give the
  user the exact command instead.
- A question, "discuss" or "explain" is not a go-ahead: answer it, don't edit code.
- Reproduce a failure/identified security bug before fixing it.
  For before/after numbers, name the baseline (upstream,
  the user's uncommitted draft, or your result).
- Report review findings as a readable list (not JSON), separating real bugs from design
  questions. Check the docs before calling documented behavior a bug.
- Give the exact path or command for every deliverable; don't leave it only in a scratchpad.

## Build

Dev build, from a clean checkout:

```sh
./autogen.sh
./configure --enable-unittests --enable-warnings --enable-dpdk --enable-ebpf --enable-nfqueue SPHINX_BUILD=no
make -j$(nproc)
```

- `--enable-debug-validation` (`DEBUG_VALIDATE_*` checks) and `--enable-unittests` are mutually
  exclusive; configure fails on both. `SCLogDebug()` needs `--enable-debug`, then
  `SC_LOG_LEVEL=Debug` (`SC_LOG_OP_FILTER=<regex>` narrows it).
- A full build takes several minutes. **Rebuild (autogen to make) after every branch switch or rebase.**
  `./src/suricata -V` shows the commit seen by the last `./configure`, not the last build.
- Checkouts are often perf builds (`-O3`, no unit tests): check `--build-info` and
  `grep -m1 '\$ ./configure' config.log` before relying on `-u`; ask before reconfiguring.
- Suricata runs on Linux, FreeBSD, OpenBSD, macOS and Windows: guard OS-specific code, keep a fallback.
- Every EVE output change MUST update `etc/schema.json` (sorted:
  `./scripts/schema-sort.py --in-place etc/schema.json`) and the userguide.

## Tests

Prefer unit tests where the area already has them, otherwise Suricata-Verify (SV); big features
may warrant both. Firewall features: SV almost exclusively.

```sh
./src/suricata -u -U '<pcre>'           # C unit tests; -U filters names
./src/suricata --list-unittests
cd rust && cargo test [module::file::tests::name]
```

**Suricata-Verify** is a separate repo next to this one, named after this directory plus
`-verify` (`suricata-dev` → `../suricata-dev-verify`). Run it from the Suricata root, as it
uses `./src/suricata` and `./suricata.yaml` from the cwd.

If that directory does not exist, create it instead of skipping SV: as a worktree when another
`*-verify` checkout sits next to this one, as a clone otherwise. Remote names follow the Suricata
checkout (`git remote -v`).

```sh
git -C ../<other-sv> worktree add --detach ../<sv> <oisf-remote>/master
git clone -o <oisf-remote> https://github.com/OISF/suricata-verify.git ../<sv>
```

```sh
python3 ../<sv>/run.py -q <name> [<name>...]   # SUBSTRING match, not regex; no name = all ~3000
python3 ../<sv>/run.py --exact <name>
python3 ../<sv>/run.py --debug-failed <name>   # print stdout/stderr of failures
sudo -E ../<sv>/live/run.py [--exact] <name>   # live capture, for what pcaps can't cover
```

- If PASSED, FAILED and SKIPPED are all 0, nothing matched: that is not a pass.
- Before blaming your change for SV failures, rule out version skew: SV should be on the matching
  branch or current upstream, and the Suricata branch not older than SV.

Writing, changing or backporting an SV test: use the writing-sv-tests skill.

## Commits and pre-push checks (mirror CI)

- One logical change per commit, and each commit must build: CI builds every commit
  (`git rebase -x 'make -j$(nproc)' <base>`). Keep a fix minimal, tests included,
  split independent fixes, and fold follow-ups into the commit they belong to
  (`git commit --fixup=<sha>`, then `git rebase --autosquash --autostash $(git merge-base <base> HEAD)`).
- A commit message, a test README and the PR text describe the final diff, and go stale with
  every fixup, squash, split or dropped test. After reworking a series, in Suricata and in SV,
  re-read each against `git show <sha>`: nothing left from an earlier revision (a removed check,
  a renamed event or option, a case that moved to another commit), nothing the diff does not do.
- Stage explicit paths, never `git add -A` / `git add .`: checkouts hold untracked personal files
- clang-format applies to changed lines only; never reformat surrounding code. Use the script:
  it picks clang-format-17 like CI (the system one is newer and formats differently). It diffs
  against `origin/main` (`origin/main-8.0.x` on 8.0.x), so name the base when the remote differs:
  ```sh
  SURICATA_BRANCH=github/main ./scripts/clang-format.sh check-branch    # github/main-8.0.x for backports
  SURICATA_BRANCH=github/main ./scripts/clang-format.sh rewrite-branch  # fix inside each commit
  ```
- Rust: `cd rust && cargo fmt`.
- Before reporting a change as done, run the pre-push-checks skill: it mirrors the CI checks.
  CI jobs it can't mirror (ASAN, scan-build, BSD builds, SV live): the running-local-ci skill.

## Correctness rules

- State cached for a scope in a thread, flow or packet context (a pointer, id or flag set at the
  top of a loop body or function) is cleared on every exit of that scope: one helper called at
  each `return`/`goto`/`break`, or a single exit. A reset at the normal end of the scope alone is
  a bug waiting for the next early exit. Grep the exits before claiming "valid while X is set".
- Replacing a lookup by id with a cached pointer turns a stale id (wrong result) into a stale
  pointer (use-after-free): prove the pointer outlives every reader, including readers outside
  the scope that set it (packet, IP-only, frame and firewall rules, post-match, alert finalize).
- Firewall mode adds early exits to detection that IDS/IPS never take (e.g. the `return`s and
  `goto next_tx_fw` in `DetectRunTx`). A detection change is not done until those paths were read
  and the firewall SV suite (`run.py -q ruletype-firewall`) was run.
- `#ifdef` selects what is built, not what runs. Code under `HAVE_<feature>` in shared code
  (decode, flow, stream, detect, output) runs for every capture method and runmode of a binary
  built with that feature: gate it at runtime on the feature being in use (a flag or callback
  the feature itself set), and check the feature compiled in but unused, and compiled out.
- A callback or union on a shared object (`Packet::BypassPacketsFlow`, `ReleasePacket`, the
  capture vars union with `plugin_v`, flow storage, thread module slots) is a contract with
  every implementer. Before changing when it is called or with which packets (tunnel, defrag,
  pseudo), or writing one union member from shared code, read every implementer under `src/`,
  `plugins/` and `examples/plugins/`, and expect out-of-tree ones. `plugins/napatech` and
  `plugins/pfring` are built neither by CI nor on the dev hosts: reading is their only check.
- What plugins and library users compile against (`src/suricata-plugin.h`, the headers
  `make install-headers` installs, `rust/sys`), and what is shared with artifacts built or
  stored separately (eBPF objects and pinned maps, saved datasets, the unix socket protocol),
  is API/ABI. A changed struct layout or size, enum value, flag bit, signature or callback
  semantics there is a deliberate change: say so in the commit message and the upgrade guide on
  `main`; do not make it on 8.0.x.
- A green targeted test proves only the paths it exercises. For lifetime, locking or mode-specific
  changes, build an adversarial reproducer (several flows on one thread with `--runmode single`,
  short flow timeouts so objects get freed, the changed keyword from every rule type that can
  reach it) and run it under valgrind or ASAN, on head and on the base. A bug the base already has
  gets its own commit and ticket (and a note on 8.0.x relevance); it is not hidden in the fix.

## Code style

- Concise code; comments only where they add what the code does not say.
- Readability over compactness or maximal reuse.
- Always use curly braces, even around a single-statement `if`.
- Use Suricata-native helper functions/wrappers, instead of using native function calls when applicable, e.g.,
  use the `threads.h` wrappers (`SCMutex*`, `SCCond*`, `SCSpin*`), not raw pthread calls.
- Scaffold new modules with `scripts/setup-app-layer.py`, `scripts/setup-simple-detect.sh` or
  `scripts/setup-decoder.sh` instead of copying an existing one.

## Docs

Docs ship in the same commit as the code; re-check them at the end of every change.
Build like CI: `cd doc/userguide && python3 -m sphinx -W -q -b html . <scratchpad>/docbuild`.

- Write for a security/network practitioner (rule writer or person deploying Suricata on live network) using Suricata: what it does, how to configure it, what it outputs.
  Leave out implementation details, design rationale, history ("previously", "now") and progress notes unless they affect a user's decision.
- Concise and non-repetitive, one source of truth; pull code/config in verbatim with
  `literalinclude` where it helps.
- When relevant, e.g., behavior change, especially for going from version to version,
  add a note to the upgrade guide
- Images: PNG next to the page, via `.. image::` with `:width:`/`:scale:` and a descriptive
  `:alt:`; commit the text source (`.dot`/`.msc`) beside the PNG and render locally, no
  build-time rendering or Sphinx extensions (must also work in the PDF build).

## Review

Every review is done by a NEW `suricata-reviewer` agent; it holds the checklist. That covers
your own change before it is reported as done, and a GitHub PR, GitLab MR, backport or branch
you are asked to review, check or validate ("is the bug fully fixed", "is this backport fine").
Your own reading prepares its input and verifies its findings; it never counts as the review.

- Give it the base ref, the head as a local ref (fetch a PR/MR first), the ticket, the intended
  behavior, the invariants the change relies on (new cached state and the scope that owns it,
  locking assumptions) and decisions from earlier versions' review threads. Not your findings.
- Also give it the text that describes the change, verbatim and never as your summary: the PR/MR
  description saved to a file (`gh pr view <n> -R OISF/suricata --json title,body`,
  `glab mr view <n>`), or the PR text you drafted for your own change; and the SV side, as the
  SV checkout with its base and head refs (for a PR, the one its `SV_BRANCH=` line links). It
  checks them and every commit message against the code; say which of them do not exist.
- Give it built trees of the head and of the base: it shows each blocker and major runtime
  finding with an SV test written in the scratchpad (pcap, ASAN or `--valgrind`, replay, live),
  failing on the head. A missed detection or evasion counts with one misbehaving party; a crafted
  client plus a crafted server is not a finding (crashes and memory errors always are).
- Rerun its tests yourself. Commit the ones you pick on top of the reviewed SV branch, never
  pushed: one per confirmed finding, none that repeats a test of the change, each message naming
  the finding and the head it fails on. For a PR/MR that is a local branch at its SV head (from
  SV's upstream `master` when it has no SV side). Report the branch and the run commands.
- For a PR/MR: read the earlier versions' review threads and the author's replies first, and
  work in a worktree (`.claude/worktrees/review-pr-<N>`, `review-mr-<N>`), not in the user's
  checkout.
- Verify each finding before relaying it: reproduce it or cite the code.
- Relay each finding with its relation to the change, in the first report: caused by the change,
  gap in the goal of the change, pre-existing on a path the change touches, or unrelated. Only
  the first kind is a regression. For a missed detection or an evasion, also say what the
  attacker has to send and what the change itself already does to limit it.
- Agents asked to discuss or assess findings (attacker and defender rounds, fix proposals) get
  the same rules: a claim that a design closes a finding is checked against the nearest
  variations of that finding (other sequence numbers, distinct instead of repeated content,
  another order), by a run on a built tree where one exists. A claim that was only reasoned is
  relayed as "reasoned, not run".
- A report on a change that no `suricata-reviewer` run backs says so in its first line.

## Development process

- Two maintained lines: 9 on `main`, 8.0.x on `main-8.0.x`. Changes land on `main` first and are
  backported only on request.
- Backports: use the backport skill. **NEVER change detection, runtime or configuration behavior
  on 8.0.x unless explicitly asked.**

When the prompt says **ultrathink**, use the suricata-change-workflow skill.
Always update schema and docs when adding new outputs.
Failures and operation should be visible and well debugable from a run-time operator's perspective,
e.g, through engine events or statistics, so corrective actions can be applied.
Help messages can even suggest potential fixes.

### Backports

## Tools and environment

- `gh`; `scdev` (authenticated OISF helper; use it read-only, as `pr create`/`next-rev` and
  `issue create` publish): `scdev issue <id> [--json]` reads a Redmine ticket with comments
  (anonymous Redmine API returns 401). Use `--json` for relations: the text output prints the
  wrong side of incoming ones. Drafting a ticket or the `scdev issue create` command for the
  user, or looking up a Redmine user id: use the filing-redmine-tickets skill.
- The skills, the `suricata-reviewer` agent, the hooks and `.claude/settings.json` live in
  `luk-dev/claude/` and are symlinked into `.claude/` by `luk-dev/setup.sh`: edit them in
  `luk-dev/`.
- A new worktree has no `CLAUDE.md`, `.claude/` or `luk-dev/` (all untracked): a session or
  agent working there gets no rules, skills, reviewer agent or push-blocking hook. Right after
  creating one (`git worktree add`, a worktree tool, an agent with worktree isolation), link
  them from the main checkout, from the new worktree's root:
  ```sh
  "$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"/luk-dev/setup.sh --links-only
  ```
  It only creates symlinks and local git excludes, so `git status` stays clean and edits under
  `luk-dev/` land in the one luk-dev repository. Suricata-Verify worktrees don't need it.
- A tool these instructions name is missing on a host (`gh`, `scdev`, valgrind, rustfmt, bindgen,
  scan-build, tshark, scapy): re-run `./luk-dev/setup.sh` from the Suricata root, it installs them.
- OISF remote names vary per checkout (often `github`, not `origin`): check `git remote -v`.
- HOME is an sshfs mount shared by several hosts; checkouts live on local disk. pip puts Python
  packages in user site-packages, which `python3 -I` and `sudo` (HOME=/root) hide; `setup.sh`
  installs the ones SV needs (yaml, scapy, jsonschema) system-wide.
- `sudo` is passwordless on the dev hosts (live tests, DPDK hugepages); its outputs are root-owned.
- You can use sudo as necessary, install packages, or make changes, albeit try sudoless paths first. Installing a package that helps is better than writing same funcitonality from scratch.

## Definition of "DONE" State

- ALL tests pass -- unit tests, SV tests, live tests, local CI,
- reviewers approve changes,
- code is fully formatted,
- docs updated

## Architecture

- Runmodes: **workers** (each thread runs capture → decode → stream → detect → output) and
  **autofp** (capture/decode threads hand packets to flow-pinned workers). Stages are thread
  modules chained as slots (`tm-threads.c`); management threads (flow manager/recycler, bypass
  manager, stats) run alongside. Modes: IDS, IPS, NSM/TAP (inline, takes no action), firewall.
- Detection: `detect-engine-{build,loader,mpm,prefilter,content-inspection,inspect-buffer}.c`;
  `detect-engine-alert.c` applies verdicts/actions incl. firewall (`HandleFirewallRule`);
  `detect-engine-analyzer.c` writes `--engine-analysis` (`rules.json`, `firewall.json`);
  `detect-parse.c` parses rules and firewall policies; `detect-<keyword>.c` one per keyword.
- YAML: a key defined again later (in the same file or via `include:`) replaces the earlier
  section wholesale, with no deep merge; a dotted key (`a.b.c: v`) overrides only that leaf.

### Rust ↔ C

`rust/src/` holds most newer app-layer parsers and `jsonbuilder.rs`.

- Rust → C: the cbindgen headers in `rust/gen/` are untracked build output. If C doesn't see a
  changed `extern "C"` signature, run `make`.
- C → Rust: bindgen generates the **tracked** `rust/sys/src/sys.rs` from `src/bindgen.h`; after
  changing anything exposed there run `make -C rust update-bindings` (check:
  `make -C rust check-bindgen-bindings`). Needs `cargo install --force cbindgen bindgen-cli` and
  `rustfmt`; re-run `./configure` after installing bindgen, else `HAVE_BINDGEN` stays off.

## Contributing

- Commits follow `git-templates/commit-template.txt`: `<module>: <summary>` title, a body that
  explains why, `Ticket: <redmine id>`. Never mention AI companies or agents in commit messages:
  no `Co-Authored-By` or "Generated with" lines.
- Branches: `<type>/<ticket>-<slug>-vN` (e.g. `bug/8954-action-scope-verify-v2`), backports
  `backport-8.0.x/<type>/<ticket>-<slug>-vN`; bump `vN` on each resubmission. See
  https://docs.suricata.io/en/latest/devguide/contributing/contribution-process.html
- When drafting PR text, link the SV PR via `SV_BRANCH=`. Keep ticket titles neutral: describe
  the issue, don't dramatize its impact.
