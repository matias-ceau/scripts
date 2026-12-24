#!/usr/bin/env bash
#INFO:#@SYS@=2026-12= "detect failed systemd units, restart a chosen one"
# shellcheck disable=SC2034 # SD_* variables are read by lib/common.sh
set -euo pipefail

SELF="$(readlink -f "${BASH_SOURCE[0]}")"
source "$(dirname "$SELF")/../lib/common.sh"
sd_parse_args "$@"

# sysdoctor's own unit fails whenever a check is unhealthy: reporting it would be circular.
readonly SELF_UNIT="sysdoctor-check.service"

detect() {
    local scope unit desc reason units flag fix journal n=0
    for scope in system user; do
        flag="--$scope"
        units=$(systemctl "$flag" list-units --failed -o json) ||
            sd_finish services error "cannot query the $scope service manager"
        while IFS=$'\t' read -r unit desc; do
            [[ -n "$unit" && "$unit" != "$SELF_UNIT" ]] || continue
            n=$((n + 1))
            reason=$(systemctl "$flag" show -p Result --value -- "$unit" 2>/dev/null) || reason=unknown
            fix="Restarts $unit only."
            journal="journalctl -b -u $unit"
            if [[ "$scope" == system ]]; then
                fix+=" Needs administrator rights."
            else
                journal="journalctl --user -b -u $unit"
            fi
            sd_finding "services:$scope:$unit" "$unit ($scope) has failed" \
                "$desc. Reason given by systemd: $reason. Logs: $journal" "$fix" true
        done < <(jq -r '.[] | [.unit, .description] | @tsv' <<<"$units")
    done
    [[ "$n" -eq 0 ]] || SD_DETAIL="$n failed unit(s)"
}

# Never restarts everything: only units named with --target.
remediate() {
    local id scope unit
    if [[ ${#SD_TARGETS[@]} -eq 0 ]]; then
        SD_FIX_NOTE="choose a unit with --target services:<system|user>:<unit>"
        return 0
    fi
    for id in "${SD_FINDING_IDS[@]}"; do
        sd_targeted "$id" || continue
        IFS=: read -r _ scope unit <<<"$id"
        if [[ "$scope" == system ]]; then
            sd_root systemctl restart -- "$unit" >&2 || true
        else
            systemctl --user restart -- "$unit" >&2 || true
        fi
    done
    sleep 1 # let a unit that dies right after starting be seen as failed
}

command -v systemctl >/dev/null || sd_finish services error "systemctl not found"
sd_main services "no failed unit"
