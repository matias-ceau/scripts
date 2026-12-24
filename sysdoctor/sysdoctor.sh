#!/usr/bin/env bash
#INFO:#@SYS@=2026-08= "run sysdoctor checks: DNS, PipeWire/WirePlumber autostart, GPG expiry, failed services"
set -euo pipefail

SELF="$(readlink -f "${BASH_SOURCE[0]}")"
ROOT="$(dirname "$SELF")"
source "$ROOT/lib/common.sh"

CHECKS_DIR="${SYSDOCTOR_CHECKS_DIR:-$ROOT/checks}"
IGNORED_FILE="${SYSDOCTOR_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/sysdoctor}/ignored.json"
TIMEOUT="${SYSDOCTOR_TIMEOUT:-30}"

ONLY=""
ALL=0
ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --only)
            [[ $# -ge 2 ]] || { sd_log error "--only needs a value"; exit "$SD_ERROR"; }
            ONLY="$2"
            shift
            ;;
        --only=*) ONLY="${1#--only=}" ;;
        --all) ALL=1 ;;
        *) ARGS+=("$1") ;;
    esac
    shift
done
sd_parse_args "${ARGS[@]}"
VERBOSE=()
[[ "$SD_VERBOSE" -eq 0 ]] || VERBOSE=(-v)

declare -a checks_to_run=()
if [[ -n "$ONLY" ]]; then
    IFS=',' read -ra names <<<"$ONLY"
    for n in "${names[@]}"; do
        f="$CHECKS_DIR/sysdoctor-check-$n.sh"
        [[ -x "$f" ]] || { sd_log error "unknown check: $n (no $f)"; exit "$SD_ERROR"; }
        checks_to_run+=("$f")
    done
else
    checks_to_run=("$CHECKS_DIR"/sysdoctor-check-*.sh)
fi

IGNORED='{}'
if [[ "$ALL" -eq 0 && -f "$IGNORED_FILE" ]]; then
    IGNORED=$(jq -ce 'if type == "object" then . else error end' "$IGNORED_FILE" 2>/dev/null) || {
        printf 'sysdoctor: ignoring unreadable %s\n' "$IGNORED_FILE" >&2
        IGNORED='{}'
    }
fi

# run_check <name> <command...> — prints exactly one valid result object, whatever the check does.
run_check() {
    local name="$1" out rc=0 why
    shift
    out=$("$@") || rc=$?
    if jq -se 'length == 1 and (.[0] | type == "object"
            and (.status | IN("healthy", "unhealthy", "error")))' <<<"$out" >/dev/null 2>&1; then
        jq -c --arg name "$name" '.check = $name | .findings //= []' <<<"$out"
        return 0
    fi
    why="check returned invalid output (exit code $rc)"
    [[ "$rc" -ne 124 ]] || why="check timed out after ${TIMEOUT}s"
    jq -nc --arg name "$name" --arg why "$why" \
        '{check: $name, status: "error", detail: $why, fixed: null, findings: []}'
}

# Adds .ignored to each finding, and .acknowledged when an unhealthy check has nothing else.
annotate() {
    jq -c --argjson ignored "$IGNORED" --argjson now "$(date +%s)" '
        .findings |= map(. as $f | .ignored =
            ($ignored | has($f.id) and (.[$f.id].until == null or .[$f.id].until > $now)))
        | .acknowledged = (.status == "unhealthy" and (.findings | length > 0 and all(.ignored)))'
}

max_status=0
healthy_count=0
for f in "${checks_to_run[@]}"; do
    name=$(basename "$f" .sh)
    name=${name#sysdoctor-check-}
    result=$(run_check "$name" timeout "$TIMEOUT" "$f" --check --json "${VERBOSE[@]}" </dev/null | annotate)

    if [[ "$SD_MODE" == fix ]]; then
        targets=()
        if [[ ${#SD_TARGETS[@]} -gt 0 ]]; then
            for t in "${SD_TARGETS[@]}"; do targets+=(--target "$t"); done
        else
            while IFS= read -r t; do
                [[ -z "$t" ]] || targets+=(--target "$t")
            done < <(jq -r '.findings[] | select((.ignored or .manual) | not) | .id' <<<"$result")
        fi
        if [[ "$(jq -r .status <<<"$result")" == unhealthy && ${#targets[@]} -gt 0 ]]; then
            # No timeout: a fix may be waiting for a password.
            result=$(run_check "$name" "$f" --fix --json "${VERBOSE[@]}" "${targets[@]}" | annotate)
        else
            result=$(jq -c '.fixed = false' <<<"$result")
        fi
    fi

    IFS=$'\t' read -r status acknowledged < <(jq -r '[.status, .acknowledged] | @tsv' <<<"$result")
    code=$SD_ERROR
    case "$status" in
        healthy) code=$SD_HEALTHY ;;
        unhealthy) if [[ "$acknowledged" == true ]]; then code=$SD_HEALTHY; else code=$SD_UNHEALTHY; fi ;;
    esac
    [[ "$code" -ne "$SD_HEALTHY" ]] || healthy_count=$((healthy_count + 1))
    ((code <= max_status)) || max_status=$code

    if [[ "$SD_JSON" -eq 1 ]]; then
        printf '%s\n' "$result"
        continue
    fi
    if [[ "$acknowledged" == true ]]; then
        printf '[%s] %-9s %s\n' "$(printf IGNORED | sd_color blue)" "$name" "$(jq -r .detail <<<"$result")"
    else
        sd_report "$name" "$status" "$(jq -r .detail <<<"$result")" || true
    fi
    jq -r '.findings[] | "    - \(.summary)\(if .ignored then " (ignored)" else "" end)"' <<<"$result"
done

if [[ "$SD_JSON" -eq 0 ]]; then
    printf '%s/%s checks healthy\n' "$healthy_count" "${#checks_to_run[@]}" >&2
fi

exit "$max_status"
