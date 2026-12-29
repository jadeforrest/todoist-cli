#!/usr/bin/env bash
# Whole-file mutation run (mutmut). Slow pass: run after a merge, not before a
# commit. Config and the mutate list live under [tool.mutmut] in pyproject.toml;
# the baseline is in CLAUDE.md.
#
#   scripts/mutation.sh            # incremental: only re-tests changed functions
#   scripts/mutation.sh --cold     # wipe the cache first (do this before quoting a score)
#   scripts/mutation.sh <names>    # passes mutant names/globs through to `mutmut run`
#
# Output: reports/mutants/ (mutmut's working copy and cache),
#         reports/mutation-results.txt (survivor list), reports/mutation-stats.json.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ "${1:-}" == "--cold" ]]; then
  rm -rf reports/mutants
  shift
fi
mkdir -p reports

# Sandbox: a mutant can break the code that keeps tests away from real data
# (paths.config_dir is itself mutated), so the run never sees it at all. Fake
# HOME and XDG dirs, no Todoist token or gog account, and a `gog` on PATH that
# always fails, so a calendar call that escapes a mock can't reach Google.
# tests/conftest.py additionally refuses any non-loopback socket connection.
sandbox="$(mktemp -d -t todoist-cli-mutation)"
trap 'rm -rf "$sandbox"' EXIT
mkdir -p "$sandbox/home" "$sandbox/bin"
printf '#!/bin/sh\necho "gog is disabled during mutation runs" >&2\nexit 97\n' > "$sandbox/bin/gog"
printf '#!/bin/sh\necho "gog-reauth is disabled during mutation runs" >&2\nexit 97\n' > "$sandbox/bin/gog-reauth"
chmod +x "$sandbox/bin/"*

py="$PWD/.venv/bin"
# mutmut's working copy has no Swift source to build from, so give it this checkout's engine.
engine="$("$py/python" -c 'from todoist_cli import engine; print(engine.find_program())')"
env -u TODOIST_API_TOKEN -u GOG_ACCOUNT \
  HOME="$sandbox/home" \
  XDG_CONFIG_HOME="$sandbox/home/.config" \
  XDG_STATE_HOME="$sandbox/home/.local/state" \
  HYPOTHESIS_PROFILE=mutation \
  TODOIST_ENGINE="$engine" \
  TODOIST_CLI_CONFIG_DIR="$sandbox/home/.config/todoist-cli" \
  PATH="$sandbox/bin:$py:/usr/bin:/bin" \
  "$py/mutmut" run --max-children "${KLOD_JOBS:-6}" "$@" || status=$?

"$py/mutmut" results > reports/mutation-results.txt || true
"$py/mutmut" export-cicd-stats >/dev/null 2>&1 && mv -f reports/mutants/mutmut-cicd-stats.json reports/mutation-stats.json 2>/dev/null || true
echo "Survivors: reports/mutation-results.txt"
exit "${status:-0}"
