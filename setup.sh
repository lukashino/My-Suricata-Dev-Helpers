#!/bin/bash
#
# Hook luk-dev into a suricata checkout, set up localci next to it and
# install scdev and the tools CLAUDE.md and the skills rely on. Run from the
# suricata root:
#
#   ./luk-dev/setup.sh
#
# A git worktree (or another checkout) has none of the untracked harness files.
# Link them there, without the tool installation, from the worktree's root:
#
#   <main checkout>/luk-dev/setup.sh --links-only
#
# Safe to re-run.

set -euo pipefail

LINKS_ONLY=0
case "${1:-}" in
    --links-only) LINKS_ONLY=1 ;;
    "") ;;
    *)
        echo "usage: setup.sh [--links-only]" >&2
        exit 2
        ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT="$(pwd -P)"

if [ ! -f "$ROOT/src/suricata.c" ]; then
    echo "error: $ROOT is not a suricata root, run setup.sh from there" >&2
    exit 1
fi

# link <file in luk-dev, "" for luk-dev itself> <path in suricata root>
# Relative when luk-dev sits inside the root, so the checkout can be moved as
# a whole; absolute otherwise, so the root can move independently of luk-dev.
link() {
    local src="$SCRIPT_DIR${1:+/$1}"
    local dst="$ROOT/$2"
    local target
    mkdir -p "$(dirname "$dst")"
    if [[ "$src" == "$ROOT"/* ]]; then
        target="$(realpath --relative-to="$(dirname "$dst")" "$src")"
    else
        target="$src"
    fi

    if [ -L "$dst" ]; then
        if [ "$(readlink "$dst")" = "$target" ]; then
            echo "ok:      $2 -> $target"
            return
        fi
        echo "relink:  $2 -> $target (was -> $(readlink "$dst"))"
        ln -sfn "$target" "$dst"
    elif [ -e "$dst" ]; then
        echo "error: $dst exists and is not a symlink, move it away first" >&2
        exit 1
    else
        ln -s "$target" "$dst"
        echo "linked:  $2 -> $target"
    fi
}

# exclude <pattern>
# Local to this checkout (.git/info/exclude), the tracked .gitignore stays
# untouched. Order matters for negations, they must follow what they negate.
exclude() {
    if grep -qxF -- "$1" "$EXCLUDE"; then
        echo "ok:      exclude $1"
        return
    fi
    # don't glue the pattern onto a last line lacking its newline
    if [ -s "$EXCLUDE" ] && [ -n "$(tail -c1 "$EXCLUDE")" ]; then
        echo >> "$EXCLUDE"
    fi
    echo "$1" >> "$EXCLUDE"
    echo "added:   exclude $1"
}

if git -C "$ROOT" rev-parse --git-dir > /dev/null 2>&1; then
    EXCLUDE="$(git -C "$ROOT" rev-parse --path-format=absolute --git-path info/exclude)"
    mkdir -p "$(dirname "$EXCLUDE")"
    touch "$EXCLUDE"

    exclude '/CLAUDE.md'
    exclude '/.claude/'
    # no trailing slash: in a worktree luk-dev is a symlink, not a directory
    exclude '/luk-dev'
    exclude 'suricata.yaml.*'
    exclude '!suricata.yaml.in'
    exclude '*.bpf'
    exclude '*.pdf'
    exclude '*.code-workspace'
else
    echo "skip:    $ROOT is not a git checkout, no excludes set"
fi

# a worktree or another checkout: luk-dev lives elsewhere, make it reachable as
# ./luk-dev here too, as CLAUDE.md and the skills refer to it by that path
if [ "$SCRIPT_DIR" != "$ROOT/luk-dev" ]; then
    link "" luk-dev
fi
link CLAUDE.md CLAUDE.md
link claude/settings.json .claude/settings.json
for f in "$SCRIPT_DIR"/claude/hooks/*.py; do
    case "${f##*/}" in
        test_*) ;;
        *) link "claude/hooks/${f##*/}" ".claude/hooks/${f##*/}" ;;
    esac
done
for f in "$SCRIPT_DIR"/claude/agents/*.md; do
    link "claude/agents/${f##*/}" ".claude/agents/${f##*/}"
done
for d in "$SCRIPT_DIR"/claude/skills/*/; do
    d="${d%/}"
    link "claude/skills/${d##*/}" ".claude/skills/${d##*/}"
done

# drop links to skills or agents that were removed from luk-dev
for l in "$ROOT"/.claude/agents/* "$ROOT"/.claude/skills/*; do
    if [ -L "$l" ] && [[ "$(readlink "$l")" == *luk-dev/claude/* ]] && [ ! -e "$l" ]; then
        rm "$l"
        echo "pruned:  ${l#"$ROOT"/}"
    fi
done

if [ "$LINKS_ONLY" -eq 1 ]; then
    exit 0
fi

# localci and scdev come from gitlab.oisf.net over SSH. Probe it once, with a
# timeout: a forwarded agent whose client went away hangs instead of failing.
SSH_OPTS='-o BatchMode=yes -o StrictHostKeyChecking=accept-new'
GITLAB_SSH=0
# shellcheck disable=SC2086
if timeout 20 ssh $SSH_OPTS -T git@gitlab.oisf.net > /dev/null 2>&1; then
    GITLAB_SSH=1
else
    echo "warn:    no SSH login to gitlab.oisf.net within 20 s" >&2
fi

# localci, shared by the checkouts next to this one
LOCALCI="$(dirname "$ROOT")/localci"
if [ -e "$LOCALCI/run.py" ]; then
    echo "ok:      localci in $LOCALCI"
elif [ "$GITLAB_SSH" -eq 1 ] && git -c core.sshCommand="ssh $SSH_OPTS" clone -q \
        git@gitlab.oisf.net:jish/localci.git "$LOCALCI"; then
    echo "cloned:  localci into $LOCALCI"
else
    echo "warn:    localci not cloned, it needs git and SSH access to gitlab.oisf.net" >&2
fi

# scdev, the OISF Redmine/GitHub helper. The binary is built per host, as
# cargo's home is on local disk; its config is in HOME, shared by the hosts.
CARGO_DIR="${CARGO_HOME:-$HOME/.cargo}"
SCDEV_CONF="$HOME/.config/scdev.toml"
if ! command -v cargo > /dev/null; then
    echo "warn:    no cargo, scdev not installed" >&2
else
    # a cargo run under sudo leaves root-owned files that fail later installs
    if [ -n "$(find "$CARGO_DIR" ! -user "$(id -u)" -print -quit 2> /dev/null)" ]; then
        sudo chown -R "$(id -u):$(id -g)" "$CARGO_DIR"
        echo "fixed:   $CARGO_DIR is owned by $(id -un) again"
    fi
    # fetches the repository on every run and rebuilds only when it changed
    if [ "$GITLAB_SSH" -eq 1 ] && CARGO_NET_GIT_FETCH_WITH_CLI=true \
            GIT_SSH_COMMAND="ssh $SSH_OPTS" \
            cargo install -q --locked --git ssh://git@gitlab.oisf.net/jish/scdev.git; then
        echo "ok:      $("$CARGO_DIR/bin/scdev" --version) in $CARGO_DIR/bin"
        if ! command -v scdev > /dev/null; then
            echo "warn:    $CARGO_DIR/bin is not in PATH" >&2
        fi
    elif [ -x "$CARGO_DIR/bin/scdev" ]; then
        echo "warn:    scdev not updated, keeping $("$CARGO_DIR/bin/scdev" --version)" >&2
    else
        echo "warn:    scdev not installed" >&2
    fi
fi
if [ -f "$SCDEV_CONF" ] && [ -n "$(find "$SCDEV_CONF" -perm /077)" ]; then
    chmod 600 "$SCDEV_CONF"
    echo "fixed:   $SCDEV_CONF holds an API key, now mode 600"
fi
if [ -z "${REDMINE_API_KEY:-}" ] && ! grep -qs '^api_key' "$SCDEV_CONF"; then
    echo "warn:    scdev has no Redmine API key, run: scdev config" >&2
fi

# Tools CLAUDE.md and the skills rely on, as command:package. The Python
# modules are installed system-wide: sudo, which the SV live tests run under,
# does not see the user site-packages.
TOOLS=(gh:gh rustfmt:rustfmt cargo-clippy:clippy bindgen:bindgen-cli valgrind:valgrind
    scan-build:clang-analyzer tshark:wireshark-cli npx:npm)
PYMODS=(yaml:python3-pyyaml scapy:python3-scapy jsonschema:python3-jsonschema)
if command -v dnf > /dev/null; then
    pkgs=()
    for t in "${TOOLS[@]}"; do
        command -v "${t%%:*}" > /dev/null || pkgs+=("${t#*:}")
    done
    for m in "${PYMODS[@]}"; do
        python3 -I -c "import ${m%%:*}" 2> /dev/null || pkgs+=("${m#*:}")
    done
    # the default nodejs stream is too old for the MCP servers started with npx
    if ! command -v npx > /dev/null; then
        sudo dnf -y -q module enable nodejs:22 || true
    fi
    # strict=0: a package this host's repos lack does not hold back the others
    if [ "${#pkgs[@]}" -gt 0 ] && sudo dnf -y -q --setopt=skip_if_unavailable=True \
            --setopt=strict=0 install "${pkgs[@]}"; then
        echo "ran:     dnf install ${pkgs[*]}"
    fi
fi
for t in "${TOOLS[@]}"; do
    if command -v "${t%%:*}" > /dev/null; then
        echo "ok:      ${t%%:*}"
    else
        echo "warn:    no ${t%%:*} (package ${t#*:})" >&2
    fi
done
for m in "${PYMODS[@]}"; do
    if python3 -I -c "import ${m%%:*}" 2> /dev/null; then
        echo "ok:      python3 module ${m%%:*}"
    else
        echo "warn:    no python3 module ${m%%:*} (package ${m#*:})" >&2
    fi
done
if command -v gh > /dev/null && ! gh auth status > /dev/null 2>&1; then
    echo "warn:    gh is not logged in, run: gh auth login" >&2
fi

# Rootless podman needs a subuid/subgid range for localci's container jobs,
# once per host. A new range starts above all existing ones, so it overlaps
# no other user's.
if command -v podman > /dev/null; then
    me="$(id -un)"
    start="$({ cat /etc/subuid /etc/subgid 2> /dev/null || true; } |
        awk -F: 'NF >= 3 && $2 + $3 > m { m = $2 + $3 } END { print (m > 100000 ? m : 100000) }')"
    added=0
    for f in /etc/subuid /etc/subgid; do
        if grep -qE "^($me|$(id -u)):" "$f" 2> /dev/null; then
            echo "ok:      $f has a range for $me"
        else
            # don't glue the range onto a last line lacking its newline
            if [ -s "$f" ] && [ -n "$(tail -c1 "$f")" ]; then
                echo | sudo tee -a "$f" > /dev/null
            fi
            echo "$me:$start:65536" | sudo tee -a "$f" > /dev/null
            echo "added:   $f $me:$start:65536"
            added=1
        fi
    done
    if [ "$added" -eq 1 ]; then
        # applies the new range; this stops the user's running containers
        podman system migrate
        echo "ran:     podman system migrate"
    fi
else
    echo "warn:    no podman, localci container jobs won't run" >&2
fi

# localci's VM jobs need qemu-system-x86_64, qemu-img and xorriso (cloud-init
# seeds). EL9 ships QEMU only as /usr/libexec/qemu-kvm, which supports the
# options localci uses with KVM, so link it under the upstream name. It has no
# TCG, so on such hosts VM jobs need a working /dev/kvm.
if command -v dnf > /dev/null; then
    pkgs=()
    command -v xorriso > /dev/null || pkgs+=(xorriso)
    command -v qemu-img > /dev/null || pkgs+=(qemu-img)
    if ! command -v qemu-system-x86_64 > /dev/null && [ ! -x /usr/libexec/qemu-kvm ]; then
        pkgs+=(qemu-kvm-core)
    fi
    # skip unreachable third-party repos instead of failing on them
    if [ "${#pkgs[@]}" -gt 0 ] &&
            sudo dnf -y -q --setopt=skip_if_unavailable=True install "${pkgs[@]}"; then
        echo "added:   ${pkgs[*]}"
    fi
fi
if ! command -v qemu-system-x86_64 > /dev/null && [ -x /usr/libexec/qemu-kvm ] &&
        [ ! -e /usr/local/bin/qemu-system-x86_64 ] && [ ! -L /usr/local/bin/qemu-system-x86_64 ]; then
    sudo ln -s /usr/libexec/qemu-kvm /usr/local/bin/qemu-system-x86_64
    echo "linked:  /usr/local/bin/qemu-system-x86_64 -> /usr/libexec/qemu-kvm"
fi
for t in qemu-system-x86_64 qemu-img xorriso; do
    if command -v "$t" > /dev/null; then
        echo "ok:      $t"
    else
        echo "warn:    no $t, localci VM jobs won't run" >&2
    fi
done
