# sysdoctor GUI: SPEC (approved 2026-12-24)

## Problem

The daily notification only says "one or more checks failed". It does not name the check, the
cause or the consequence, and offers no action except opening a terminal. A finding that needs
no action cannot be acknowledged, so the same alert returns every day and stops being read.

## User-visible behavior

### Waybar indicator
- Icon with the number of unacknowledged problems; discreet when everything is healthy.
- Tooltip lists the problems. Click opens the window.

### Window (`sysdoctor-gui`)
- One row per check: status, plain-language summary, time of last run.
- Expanding a row shows each finding (e.g. the exact GPG subkey), why it matters, and what
  "Fix" will do.
- Actions: **Re-check** (one or all), **Fix**, **Ignore** (optionally until a date), **Un-ignore**.
- "Fix" always shows a confirmation listing its effects (e.g. "restarts NetworkManager, drops
  the network briefly"), then the re-verified result.
- History of status changes per check.

### Notifications
- Sent only when a problem is new or changes, not every day.
- Name the problem, and clicking opens the window on it.

### Discuss (approved 2026-12-29)
- "Discuss…" on every problem, and in the dialog shown when a fix did not work, opens Claude Code
  in a kitty window. Its first message holds the finding, what "Fix" would do, the check's recent
  history and, after a failed fix, the fix output.
- Claude is asked to find the cause first, present the options, and change nothing unasked.
- The session always starts with `--permission-mode manual`, whatever the user's default is: it
  opens with one click, reads logs (untrusted text) and may touch system services. Only user settings
  are loaded, because the repo's own settings pre-approve commands such as `rm`.
- When the chat closes, the check runs again, even if the sysdoctor window was closed meanwhile.
- It starts in the scripts repo: in the home folder Claude Code asks for trust every time.
- One chat at a time per finding. The button is hidden if `claude` or `kitty` is missing.
- Nothing is sent to Anthropic before the button is clicked.

## Architecture

- The bash checks stay the single source of truth. The GUI contains no diagnostic logic: it
  runs `sysdoctor.sh --json` and renders the output. The CLI keeps working as today.
- JSON gains a `findings` array: `{id, summary, detail}`. `id` is stable
  (e.g. `gpg:<subkey-fpr>:expired`) so it can be ignored. Existing fields are unchanged.
- State in `~/.local/state/sysdoctor/`: `last.json`, `history.jsonl`, `ignored.json`.
- Exit codes ignore acknowledged findings, so the systemd unit no longer fails because of them.
  `--all` includes them.
- GUI: Python, GTK4 + libadwaita, system interpreter. `python-gobject`, `gtk4` and `libadwaita`
  are already installed; no new dependency. Checks run asynchronously.
- The DNS fix uses `sudo`, which has no terminal in a GUI. It will use `pkexec` when there is no
  TTY, so a running polkit agent is required.

## New check

- `services`: failed system and user systemd units. Read-only; "Fix" offers a restart of the
  chosen unit only.

## Edge cases

- Check missing, crashing, timing out (30 s) or emitting invalid JSON: shown as `error`, the
  other checks are still displayed.
- Fix cancelled at the password prompt: state unchanged, reported as cancelled.
- An ignored finding that disappears and later returns with the same id stays ignored until its
  date; a different finding always alerts.
- Timer and GUI running together: state files are written atomically under a lock.

## Non-goals

- No automatic fixes, no permanent daemon, no metrics dashboard (CPU, temperatures, graphs).
- No remote machines in this version.
- No publishing of GPG keys.

## Tests

- JSON contract and ignore logic: automated, with fake checks and a temporary state directory.
- GPG findings: isolated `GNUPGHOME`, as in the existing test.
- GUI: logic separated from widgets and unit-tested; the window is verified with a screenshot.
- The live DNS test is not run without explicit approval.
