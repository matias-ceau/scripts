#!/usr/bin/env bash
#INFO:#@SYS@=2026-08= "detect/fix expiring or expired GPG keys and subkeys"
# shellcheck disable=SC2034 # SD_* variables are read by lib/common.sh
set -euo pipefail

SELF="$(readlink -f "${BASH_SOURCE[0]}")"
source "$(dirname "$SELF")/../lib/common.sh"
sd_parse_args "$@"

# How far out --fix pushes expiry when a key/subkey is expired or expiring soon.
# gpg's --quick-set-expire wants a bare relative spec ("1y"), not "+1y".
readonly RENEW_TO="1y"
readonly WARN_DAYS=30

# One line per expired/soon-expiring key we hold the secret for, fields separated by \x1f:
# state, key id, fingerprint, primary fingerprint, record type, expiry, kind, user, replacement.
# Revoked keys and subkeys are skipped: extending their expiry is meaningless.
gpg_records() {
    gpg --list-secret-keys --with-colons 2>/dev/null | awk -F: -v now="$(date +%s)" -v days="$WARN_DAYS" '
        BEGIN { OFS = "\x1f" }
        $1=="sec" || $1=="ssb" {
            n++; type[n]=$1; if ($1=="sec") p=n
            prim[n]=p; id[n]=substr($5, length($5)-7); exp_[n]=$7; caps[n]=$12
            rev[n]=($2=="r" || rev[p])
        }
        $1=="fpr" && fpr[n]=="" { fpr[n]=$10 }
        $1=="uid" && user[p]=="" { user[p]=$10; gsub(/\\x3a/, ":", user[p]) }
        END {
            limit = now + days*86400
            for (i=1; i<=n; i++) {
                if (rev[i] || exp_[i]=="" || exp_[i]>=limit) continue
                cap = substr(caps[i], 1, 1); other = ""
                for (j=1; j<=n; j++)
                    if (type[i]=="ssb" && type[j]=="ssb" && j!=i && prim[j]==prim[i] && !rev[j] &&
                        substr(caps[j],1,1)==cap && (exp_[j]=="" || exp_[j]>=limit)) other = id[j]
                kind = type[i]=="sec" ? "Primary key" : cap=="e" ? "Encryption subkey" : cap=="s" ? "Signing subkey" : "Subkey"
                print (exp_[i]<now ? "expired" : "expiring"), id[i], fpr[i], fpr[prim[i]], type[i],
                    strftime("%Y-%m-%d", exp_[i]), kind, user[prim[i]], other
            }
        }'
}

detect() {
    local state id fpr primary type date kind user other why records expired=0 expiring=0
    records=$(gpg_records)
    [[ -n "$records" ]] || return 0
    while IFS=$'\x1f' read -r state id fpr primary type date kind user other; do
        if [[ "$state" == expired ]]; then expired=$((expired + 1)); else expiring=$((expiring + 1)); fi
        if [[ -n "$other" ]]; then
            why="Subkey $other of the same key does the same job and is still valid, so this usually needs no action."
        else
            why="Nothing else on this key does this job: signing or encrypting with it fails once it has expired."
        fi
        sd_finding "gpg:$fpr:$state" "$kind $id of $user $([[ $state == expired ]] && echo expired || echo expires) on $date" \
            "$why" "Extends $id by $RENEW_TO in your local keyring. May ask for your GPG passphrase. Does not publish the key."
    done <<<"$records"
    [[ "$expired" -eq 0 ]] || SD_DETAIL+="$expired expired; "
    [[ "$expiring" -eq 0 ]] || SD_DETAIL+="$expiring expiring within ${WARN_DAYS}d; "
}

# Each key is renewed by its own fingerprint: quick-set-expire's '*' shorthand skips
# subkeys that have already expired.
remediate() {
    local state id fpr primary type rest out records
    records=$(gpg_records)
    while IFS=$'\x1f' read -r state id fpr primary type rest; do
        sd_targeted "gpg:$fpr:$state" || continue
        sd_log debug "extending expiry of $id to $RENEW_TO"
        if [[ "$type" == sec ]]; then
            out=$(gpg --batch --quick-set-expire "$primary" "$RENEW_TO" 2>&1 </dev/null) || true
        else
            out=$(gpg --batch --quick-set-expire "$primary" "$RENEW_TO" "$fpr" 2>&1 </dev/null) || true
        fi
        sd_log debug "$out"
    done <<<"$records"
    SD_FIX_NOTE="publish manually: gpg --send-keys --keyserver keys.openpgp.org <fpr>"
}

command -v gpg >/dev/null || sd_finish gpg error "gpg not found"
sd_main gpg "no key/subkey expired or expiring within ${WARN_DAYS}d"
