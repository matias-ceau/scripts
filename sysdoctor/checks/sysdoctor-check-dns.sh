#!/usr/bin/env bash
#INFO:#@SYS@=2026-08= "detect/fix NetworkManager vs systemd-resolved resolv.conf conflicts"
# shellcheck disable=SC2034 # SD_* variables are read by lib/common.sh
set -euo pipefail

SELF="$(readlink -f "${BASH_SOURCE[0]}")"
source "$(dirname "$SELF")/../lib/common.sh"
sd_parse_args "$@"

readonly TEST_ROOT="${SYSDOCTOR_TEST_ROOT:-}" # tests only
readonly NM_CONF="$TEST_ROOT/etc/NetworkManager/conf.d/dns.conf"
readonly RESOLV="$TEST_ROOT/etc/resolv.conf"
readonly STUB="$TEST_ROOT/run/systemd/resolve/stub-resolv.conf"

detect() {
    local mode
    mode=$(resolvectl status 2>/dev/null | awk -F': ' '/resolv.conf mode:/ && !m {m=$2} END {print m}') || true
    [[ "$mode" != "stub" ]] || return 0
    SD_DETAIL="resolv.conf mode: ${mode:-unknown} (expected stub)"
    sd_finding "dns:resolv-mode" "DNS bypasses systemd-resolved (mode: ${mode:-unknown})" \
        "NetworkManager writes /etc/resolv.conf itself, so name resolution becomes unreliable and Tailscale names may stop working." \
        "Configures NetworkManager to use systemd-resolved, relinks /etc/resolv.conf and restarts NetworkManager. The network, Tailscale included, drops for a few seconds. Needs administrator rights."
}

# One root call only, so a graphical prompt asks for the password once.
remediate() {
    # shellcheck disable=SC2016 # expanded by the inner shell
    sd_root bash -c '
        set -euo pipefail
        conf=$1 resolv=$2 stub=$3 changed=0
        if ! grep -qx "dns=systemd-resolved" "$conf" 2>/dev/null; then
            mkdir -p "$(dirname "$conf")"
            printf "[main]\ndns=systemd-resolved\n" >"$conf"
            changed=1
        fi
        if [[ "$(readlink -f "$resolv" 2>/dev/null)" != "$stub" ]]; then
            ln -sf "$stub" "$resolv"
            changed=1
        fi
        if [[ "$changed" -eq 1 ]]; then
            systemctl restart NetworkManager.service
            sleep 2
        fi
    ' sysdoctor-dns "$NM_CONF" "$RESOLV" "$STUB"
}

command -v resolvectl >/dev/null || sd_finish dns error "resolvectl not found"
sd_main dns "resolv.conf mode: stub"
