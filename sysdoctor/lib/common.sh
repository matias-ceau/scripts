#!/usr/bin/env bash
# Shared helpers for sysdoctor checks. Sourced only, never executed directly.
set -euo pipefail

# Exit codes, shared contract across the runner and every check.
readonly SD_HEALTHY=0
readonly SD_UNHEALTHY=1
readonly SD_ERROR=2

SD_JSON=0
SD_VERBOSE=0
SD_TARGETS=()     # finding ids passed with --target; empty means "all"
SD_FINDINGS=()    # JSON objects, filled by sd_finding
SD_FINDING_IDS=() # same order as SD_FINDINGS
SD_DETAIL=""      # one-line summary set by a check's detect function
SD_FIX_NOTE=""    # optional text appended to the report after a fix
SD_CANCELLED=0    # set when the password prompt was dismissed

command -v jq >/dev/null || {
    echo "sysdoctor: jq not found" >&2
    exit "$SD_ERROR"
}

sd_color() {
    [[ -t 1 && "$SD_JSON" -eq 0 ]] || { cat; return; }
    case "$1" in
        green) printf '\033[32m%s\033[0m' "$(cat)" ;;
        red) printf '\033[31m%s\033[0m' "$(cat)" ;;
        yellow) printf '\033[33m%s\033[0m' "$(cat)" ;;
        blue) printf '\033[34m%s\033[0m' "$(cat)" ;;
        *) cat ;;
    esac
}

sd_log() {
    local level="$1" msg="$2" color
    if [[ "$SD_JSON" -eq 1 ]]; then
        [[ "$SD_VERBOSE" -eq 1 ]] && printf '%s\n' "$msg" >&2
        return 0
    fi
    case "$level" in
        info) color=green ;;
        warn) color=yellow ;;
        error) color=red ;;
        debug) [[ "$SD_VERBOSE" -eq 1 ]] || return 0; color=blue ;;
    esac
    printf '%s\n' "$msg" | sd_color "$color" >&2
    printf '\n' >&2
}

# sd_report <check> <status: healthy|unhealthy|error> <detail> [fixed: true|false|null]
sd_report() {
    local check="$1" status="$2" detail="$3" fixed="${4:-null}"
    if [[ "$SD_JSON" -eq 1 ]]; then
        printf '%s\n' "${SD_FINDINGS[@]}" | jq -sc --arg check "$check" --arg status "$status" \
            --arg detail "$detail" --argjson fixed "$fixed" \
            '{check: $check, status: $status, detail: $detail, fixed: $fixed, findings: .}'
    else
        local badge
        case "$status" in
            healthy) badge=$(printf 'OK' | sd_color green) ;;
            unhealthy) badge=$(printf 'UNHEALTHY' | sd_color yellow) ;;
            error) badge=$(printf 'ERROR' | sd_color red) ;;
        esac
        printf '[%s] %-9s %s\n' "$badge" "$check" "$detail"
    fi
    case "$status" in
        healthy) return "$SD_HEALTHY" ;;
        unhealthy) return "$SD_UNHEALTHY" ;;
        error) return "$SD_ERROR" ;;
    esac
}

# sd_emit_lines <array-name> — printf '%s\n' "${arr[@]}" but safe on an empty array
# (that idiom alone emits one phantom blank line, since the %s directive still applies
# once with zero arguments — a mapfile reader on the other end would see 1 empty element
# instead of 0).
sd_emit_lines() {
    local -n _sd_arr="$1"
    [[ ${#_sd_arr[@]} -gt 0 ]] && printf '%s\n' "${_sd_arr[@]}"
    return 0
}

# sd_finish <check> <status> <detail> [fixed] — reports then exits with the matching code.
sd_finish() {
    sd_report "$@" || exit $?
    exit 0
}

# sd_parse_args reads --check/--fix/--json/-v/--target from "$@".
sd_parse_args() {
    SD_MODE="check"
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --check) SD_MODE="check" ;;
            --fix) SD_MODE="fix" ;;
            --json) SD_JSON=1 ;;
            -v | --verbose) SD_VERBOSE=1 ;;
            --target)
                [[ $# -ge 2 ]] || { echo "sysdoctor: --target needs a finding id" >&2; exit "$SD_ERROR"; }
                SD_TARGETS+=("$2")
                shift
                ;;
        esac
        shift
    done
}

# sd_finding <id> <summary> <detail> <fix effects> [manual: true|false]
# id must be stable: it is what gets ignored. manual findings are only fixed when targeted.
sd_finding() {
    SD_FINDING_IDS+=("$1")
    SD_FINDINGS+=("$(jq -nc --arg id "$1" --arg summary "$2" --arg detail "$3" --arg fix "$4" \
        --argjson manual "${5:-false}" \
        '{id: $id, summary: $summary, detail: $detail, fix: $fix, manual: $manual}')")
}

# sd_targeted <id> — true if --fix should act on this finding.
sd_targeted() {
    local t
    [[ ${#SD_TARGETS[@]} -gt 0 ]] || return 0
    for t in "${SD_TARGETS[@]}"; do
        [[ "$t" == "$1" ]] && return 0
    done
    return 1
}

# sd_root <command...> — run as root, with a graphical password prompt when there is no terminal.
sd_root() {
    local rc=0
    if [[ -t 0 ]]; then
        sudo "$@" || rc=$?
    elif sudo -n true 2>/dev/null; then
        sudo -n "$@" || rc=$?
    else
        pkexec "$@" || rc=$?
        [[ "$rc" -ne 126 ]] || SD_CANCELLED=1
    fi
    return "$rc"
}

# sd_main <check> <healthy detail> — shared detect/fix/verify flow. The caller defines
# `detect` (calls sd_finding, sets SD_DETAIL) and `remediate` (honours sd_targeted).
sd_main() {
    local check="$1" healthy="$2" id present=0 remaining=0
    detect
    if [[ ${#SD_FINDINGS[@]} -eq 0 ]]; then
        sd_finish "$check" healthy "$healthy" "$([[ "$SD_MODE" == fix ]] && echo false || echo null)"
    fi
    [[ "$SD_MODE" == fix ]] || sd_finish "$check" unhealthy "$SD_DETAIL"

    for id in "${SD_FINDING_IDS[@]}"; do
        sd_targeted "$id" && present=1
    done
    [[ "$present" -eq 1 ]] || sd_finish "$check" unhealthy "nothing to fix: target not found; $SD_DETAIL" false

    local before="$SD_DETAIL"
    remediate || true
    SD_FINDINGS=() SD_FINDING_IDS=() SD_DETAIL=""
    detect
    for id in "${SD_FINDING_IDS[@]}"; do
        sd_targeted "$id" && remaining=1
    done
    if [[ "$SD_CANCELLED" -eq 1 && "$remaining" -eq 1 ]]; then
        sd_finish "$check" unhealthy "fix cancelled at the password prompt" false
    elif [[ "$remaining" -eq 1 ]]; then
        sd_finish "$check" error "remediation incomplete: $SD_DETAIL${SD_FIX_NOTE:+ — $SD_FIX_NOTE}" false
    elif [[ ${#SD_FINDINGS[@]} -gt 0 ]]; then
        sd_finish "$check" unhealthy "target fixed, others remain: $SD_DETAIL${SD_FIX_NOTE:+ — $SD_FIX_NOTE}" true
    fi
    sd_finish "$check" healthy "remediated: $before${SD_FIX_NOTE:+ — $SD_FIX_NOTE}" true
}
