#!/usr/bin/env bash
#INFO:#@SYS@=2026-12= "detect failed systemd units, restart a chosen one"
# shellcheck disable=SC2034 # SD_* variables are read by lib/common.sh
set -euo pipefail

SELF="$(readlink -f "${BASH_SOURCE[0]}")"
source "$(dirname "$SELF")/../lib/common.sh"
sd_parse_args "$@"

# sysdoctor's own unit fails whenever a check is unhealthy: reporting it would be circular.
readonly SELF_UNIT="sysdoctor-check.service"

# Units that crashed again after our restart, as "scope:unit". Between two automatic
# restarts systemd does not list them as failed, so they must be remembered.
CRASHING=()

# watch_unit <scope> <unit> — a restart only counts if the unit survives a few seconds.
watch_unit() {
    local restarts
    for _ in 1 2 3 4 5; do
        sleep 1
        restarts=$(systemctl "--$1" show -p NRestarts --value -- "$2" 2>/dev/null) || restarts=0
        if [[ "${restarts:-0}" -gt 0 ]]; then
            CRASHING+=("$1:$2")
            return 0
        fi
    done
}

detect() {
    local scope unit desc reason units flag fix journal n=0
    for scope in system user; do
        flag="--$scope"
        units=$(systemctl "$flag" list-units --failed -o json) ||
            sd_finish services error "cannot query the $scope service manager"
        for unit in "${CRASHING[@]}"; do
            [[ "$unit" == "$scope:"* ]] || continue
            units=$(jq -c --arg unit "${unit#*:}" \
                'if any(.unit == $unit) then . else . + [{unit: $unit, description: "Keeps crashing after a restart"}] end' <<<"$units")
        done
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
        [[ "$SD_CANCELLED" -eq 1 ]] || watch_unit "$scope" "$unit"
    done
}

command -v systemctl >/dev/null || sd_finish services error "systemctl not found"
sd_main services "no failed unit"
