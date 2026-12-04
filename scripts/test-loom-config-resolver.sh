#!/usr/bin/env bash
# Consumer regression from #623. A malformed tracked tier must leave a
# defaults object larger than 128 KiB intact on either resolver read path.
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=.loom/scripts/lib/config-resolver.sh
source "$root/.loom/scripts/lib/config-resolver.sh"

repo=$(mktemp -d)
trap 'rm -rf "$repo"' EXIT
cd "$repo"
git init -q -b main
git config user.name 'Resolver test'
git config user.email 'resolver@example.invalid'
mkdir .loom
echo '{"source":"checkout"}' > .loom/config.json
git add .loom/config.json
git commit -qm 'Valid legacy tier'

export LOOM_CONFIG_DEFAULTS_FILE="$repo/defaults.json"
jq -nc '{x: ("x" * 137969)}' > "$LOOM_CONFIG_DEFAULTS_FILE"
printf '%s\n' '{"x":"overridden"}' '{"extra":true}' > .loom/config.json

assert_defaults_only() {
    loom_resolve_config "$repo" > resolved.json
    if ! cmp -s "$LOOM_CONFIG_DEFAULTS_FILE" resolved.json; then
        echo "$1 failed to preserve the full defaults object" >&2
        exit 1
    fi
    echo "PASS $1"
}

assert_defaults_only 'Working copy'
git commit -qam 'Malformed legacy tier'
git update-ref refs/remotes/origin/main HEAD
git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
git checkout -q --detach HEAD^
assert_defaults_only 'Behind checkout reading origin/HEAD'
