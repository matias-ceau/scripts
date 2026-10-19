#!/usr/bin/bash
#INFO:#@RUN@=2026-10= "Present an HTML deck: fullscreen on projector + synced control window on laptop (Hyprland)"

# Usage: present-deck.sh [deck.html|URL] [slide-number]
# Puts the screens in extended mode, opens the deck fullscreen on the external monitor and a
# second, synced window on the laptop (decks built by these-2026/presentation/build.py follow
# each other through BroadcastChannel). Other windows opened on the laptop stay private;
# move one to the projector workspace to share it.

set -euo pipefail

DECK="${1:-$HOME/ghq/github.com/matias-ceau/these-2026/presentation/soutenance.html}"
SLIDE="${2:-1}"
INTERNAL="eDP-1"
# Dedicated profile: both windows must share one Chromium instance for the sync to work,
# and it keeps personal tabs/extensions out of the presentation.
PROFILE="${XDG_CACHE_HOME:-$HOME/.cache}/present-deck-chromium"

die() { echo "present-deck: $*" >&2; exit 1; }

if [[ "$DECK" != *://* ]]; then
    [[ -f "$DECK" ]] || die "file not found: $DECK"
    DECK="file://$(realpath "$DECK")"
fi
URL="$DECK#$SLIDE"

hc() { timeout 5 hyprctl "$@"; }

EXTERNAL="$(hc monitors all -j | jq -r --arg i "$INTERNAL" '[.[] | select(.name != $i)][0].name // empty')"
[[ -n "$EXTERNAL" ]] || die "no external monitor detected (plug the projector in first)"

# Extended mode (undoes a previous mirror).
hc keyword monitor "$EXTERNAL,preferred,auto,1" >/dev/null
sleep 1

workspace_of() { hc monitors -j | jq -r --arg m "$1" '.[] | select(.name == $m) | .activeWorkspace.id'; }
chromium_windows() { hc clients -j | jq -r '.[] | select(.class | test("chrom"; "i")) | .address' | sort; }

# Launch one app window and print the address of the window it created.
open_window() {
    local before after new
    before="$(chromium_windows)"
    chromium --user-data-dir="$PROFILE" --ozone-platform=wayland --no-first-run \
        --new-window --app="$URL" >/dev/null 2>&1 &
    disown
    for _ in $(seq 50); do
        sleep 0.2
        after="$(chromium_windows)"
        new="$(comm -13 <(echo "$before") <(echo "$after") | head -n1)"
        [[ -n "$new" ]] && { echo "$new"; return; }
    done
    die "Chromium window did not appear"
}

# 1. Projector: fullscreen copy.
proj="$(open_window)"
hc dispatch movetoworkspacesilent "$(workspace_of "$EXTERNAL"),address:$proj" >/dev/null
# `fullscreen` acts on the active window and toggles, so wait for focus and check the state.
for _ in $(seq 20); do
    hc dispatch focuswindow "address:$proj" >/dev/null
    sleep 0.3
    [[ "$(hc activewindow -j | jq -r .address)" == "$proj" ]] || continue
    state="$(hc clients -j | jq -r --arg a "$proj" '.[] | select(.address == $a) | .fullscreen')"
    if [[ "$state" != "0" ]]; then break; fi
    hc dispatch fullscreen 0 >/dev/null
done

# 2. Laptop: control copy, keeps the keyboard focus. Focus the laptop first so the new window
# does not spawn on the projector workspace and knock the slides out of fullscreen.
hc dispatch focusmonitor "$INTERNAL" >/dev/null
lap="$(open_window)"
hc dispatch movetoworkspacesilent "$(workspace_of "$INTERNAL"),address:$lap" >/dev/null
hc dispatch focuswindow "address:$lap" >/dev/null

echo "Projector: $EXTERNAL (fullscreen) · Laptop: $INTERNAL (control)"
echo "← → in the laptop window move both. Share a window: move it to the $EXTERNAL workspace."
