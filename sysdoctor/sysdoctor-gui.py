#!/usr/bin/python3
#INFO:#@SYS@=2026-12= "sysdoctor window: see, fix or ignore system problems"
# pyright: reportMissingImports=false, reportAttributeAccessIssue=false
"""GTK front end. System Python on purpose: PyGObject comes from pacman."""

import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import sysdoctor_core as core

ICONS = {
    "healthy": ("object-select-symbolic", "success", "Healthy"),
    "problem": ("dialog-warning-symbolic", "warning", "Needs attention"),
    "ignored": ("notifications-disabled-symbolic", "dim-label", "Ignored"),
    "error": ("dialog-error-symbolic", "error", "Check failed to run"),
}
DAY = 86400


def label(text: str, *css: str) -> Gtk.Label:
    return Gtk.Label(label=text, xalign=0, wrap=True, selectable=False, css_classes=list(css))


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title="sysdoctor", default_width=680, default_height=640)
        self.expanded: set[str] | None = None
        self.focus_finding: str | None = None
        self.rows: dict[str, Adw.ExpanderRow] = {}
        self.chats: set[str] = set()
        self.group: Adw.PreferencesGroup | None = None

        self.subtitle = Adw.WindowTitle(title="sysdoctor")
        self.spinner = Adw.Spinner(visible=False)
        self.recheck = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Re-check everything")
        self.recheck.connect("clicked", lambda _b: self.scan())
        header = Adw.HeaderBar(title_widget=self.subtitle)
        header.pack_start(self.recheck)
        header.pack_start(self.spinner)

        self.page = Adw.PreferencesPage()
        self.toasts = Adw.ToastOverlay(child=self.page)
        view = Adw.ToolbarView(content=self.toasts)
        view.add_top_bar(header)
        self.set_content(view)
        self.render()

    # --- background work ---

    def work(self, job: Callable[[], Any], done: Callable[[Any], None] | None = None) -> None:
        self.busy(True)

        def finish(value: Any, error: Exception | None) -> bool:
            self.busy(False)
            self.render()
            if error:
                self.message("Something went wrong", str(error))
            elif done:
                done(value)
            return GLib.SOURCE_REMOVE

        def run() -> None:
            try:
                value, error = job(), None
            except Exception as e:  # noqa: BLE001 - shown in a dialog
                value, error = None, e
            GLib.idle_add(finish, value, error)

        threading.Thread(target=run, daemon=True).start()

    def busy(self, on: bool) -> None:
        self.spinner.set_visible(on)
        self.recheck.set_sensitive(not on)
        self.page.set_sensitive(not on)

    def scan(self, only: str | None = None) -> None:
        self.work(lambda: core.scan(only))

    # --- rendering ---

    def render(self) -> None:
        last, ignored = core.load_last(), core.load_ignored()
        states = {r["check"]: core.check_state(r, ignored) for r in last["results"]}
        if self.expanded is None:
            opened = {c for c, s in states.items() if s in ("problem", "error")}
        else:
            opened = {c for c, row in self.rows.items() if row.get_expanded()}
        if last["results"]:
            self.expanded = opened
        if self.focus_finding:
            opened.add(self.focus_finding.split(":", 1)[0])
            self.focus_finding = None

        n = len(core.active_findings(last["results"], ignored))
        text = "Everything is healthy" if n == 0 else f"{n} problem{'s' if n > 1 else ''} to look at"
        self.subtitle.set_subtitle(text if last["results"] else "Checking…")

        if self.group:
            self.page.remove(self.group)
        self.group = group = Adw.PreferencesGroup()
        self.rows = {}
        order = {"error": 0, "problem": 1, "ignored": 2, "healthy": 3}
        for r in sorted(last["results"], key=lambda r: (order[states[r["check"]]], r["check"])):
            row = self.check_row(r, states[r["check"]], ignored)
            row.set_expanded(r["check"] in opened)
            self.rows[r["check"]] = row
            group.add(row)
        self.page.add(group)

    def check_row(self, result: core.Json, state: str, ignored: core.Json) -> Adw.ExpanderRow:
        icon, css, words = ICONS[state]
        detail = result["detail"].strip(" ;")
        row = Adw.ExpanderRow(
            title=core.title(result["check"]),
            subtitle=GLib.markup_escape_text(f"{words} · {detail}\nChecked {core.when(result.get('time'))}"),
        )
        row.add_prefix(Gtk.Image(icon_name=icon, css_classes=[css], tooltip_text=words))
        again = Gtk.Button(
            icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"], tooltip_text="Re-check"
        )
        again.connect("clicked", lambda _b: self.scan(result["check"]))
        row.add_suffix(again)
        for f in result["findings"]:
            row.add_row(self.finding_row(result["check"], f, ignored))
        if state == "error":
            broken = core.active_findings([result], {})[0] | {"detail": "The check could not tell whether all is well."}
            row.add_row(self.finding_row(result["check"], broken, ignored, ignorable=False))
        row.add_row(self.history_row(result["check"]))
        return row

    def finding_row(self, check: str, f: core.Json, ignored: core.Json, ignorable: bool = True) -> Gtk.ListBoxRow:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(12)
        box.append(label(f["summary"], "heading"))
        box.append(label(f["detail"]))
        buttons = Gtk.Box(spacing=8, margin_top=6)
        if core.is_ignored(f["id"], ignored):
            until = ignored[f["id"]].get("until")
            box.append(label("Ignored" if until is None else f"Ignored until {core.when(until)}", "dim-label"))
            button = Gtk.Button(label="Un-ignore")
            button.connect("clicked", lambda _b: self.set_ignored(f["id"], False))
            buttons.append(button)
        else:
            if f.get("fix"):
                button = Gtk.Button(label="Fix…")
                button.connect("clicked", lambda _b: self.confirm_fix(check, f))
                buttons.append(button)
            if ignorable:
                buttons.append(self.ignore_button(f["id"]))
        if core.chat_available():
            is_open = f["id"] in self.chats
            button = Gtk.Button(label="Discussion open" if is_open else "Discuss…", sensitive=not is_open)
            button.set_tooltip_text("Open Claude Code on this problem. Sends its details to Anthropic.")
            button.connect("clicked", lambda _b: self.discuss(check, f["id"]))
            buttons.append(button)
        box.append(buttons)
        return Gtk.ListBoxRow(child=box, activatable=False)

    def ignore_button(self, fid: str) -> Gtk.MenuButton:
        popover = Gtk.Popover()

        def choose(until: float | None) -> None:
            popover.popdown()
            self.set_ignored(fid, True, until)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for text, days in (("For 1 week", 7), ("For 30 days", 30), ("Until I un-ignore it", None)):
            b = Gtk.Button(label=text, css_classes=["flat"])
            b.connect("clicked", lambda _b, d=days: choose(None if d is None else time.time() + d * DAY))
            box.append(b)
        calendar = Gtk.Calendar()
        until_date = Gtk.Button(label="Until the selected date")

        def pick(_b: Gtk.Button) -> None:
            y, m, d = calendar.get_date().get_ymd()
            until = GLib.DateTime.new_local(y, m, d, 0, 0, 0).to_unix()
            if until <= time.time():
                self.toasts.add_toast(Adw.Toast(title="Choose a date in the future"))
                return
            choose(until)

        until_date.connect("clicked", pick)
        box.append(calendar)
        box.append(until_date)
        popover.set_child(box)
        return Gtk.MenuButton(label="Ignore", popover=popover)

    def history_row(self, check: str) -> Gtk.ListBoxRow:
        lines = []
        for h in core.load_history(check):
            words = {"healthy": "Healthy", "unhealthy": "Problem found", "error": "Check failed to run"}[h["status"]]
            lines.append("\n    ".join([f"{core.when(h['time'])} · {words}", *(h["findings"] or [h["detail"]])]))
        text = label("\n".join(lines) or "No change recorded yet", "dim-label")
        text.set_margin_top(6)
        expander = Gtk.Expander(label="History", child=text)
        for side in ("top", "bottom", "start", "end"):
            getattr(expander, f"set_margin_{side}")(12)
        return Gtk.ListBoxRow(child=expander, activatable=False)

    # --- actions ---

    def set_ignored(self, fid: str, on: bool, until: float | None = None) -> None:
        if on:
            core.ignore(fid, until)
        else:
            core.unignore(fid)
        self.render()

    def discuss(self, check: str, fid: str, outcome: str | None = None) -> None:
        self.chats.add(fid)
        self.render()
        # Own scope: the chat and the check that follows must outlive this window.
        cmd = ["systemd-run", "--user", "--scope", "--collect", "--quiet", "--"]
        cmd += [str(core.ROOT / "sysdoctor-state.py"), "chat", check, fid]
        cmd += ["--outcome", outcome] if outcome else []

        def finish(error: str) -> bool:
            self.chats.discard(fid)
            self.render()
            if error:
                self.message("The discussion did not open", error)
            return GLib.SOURCE_REMOVE

        def run() -> None:
            p = subprocess.run(cmd, check=False, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            GLib.idle_add(finish, "" if p.returncode == 0 else p.stderr.strip() or f"Exit code {p.returncode}")

        threading.Thread(target=run, daemon=True).start()

    def message(self, heading: str, body: str) -> None:
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("ok", "Close")
        dialog.present(self)

    def confirm_fix(self, check: str, f: core.Json) -> None:
        dialog = Adw.AlertDialog(heading="Fix this problem?", body=f"{f['summary']}\n\n{f['fix']}")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("fix", "Fix")
        dialog.set_response_appearance("fix", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def answered(_d: Adw.AlertDialog, response: str) -> None:
            if response == "fix":
                self.work(lambda: core.fix(check, f["id"]), lambda outcome: self.fixed(check, f["id"], outcome))

        dialog.connect("response", answered)
        dialog.present(self)

    def fixed(self, check: str, fid: str, outcome: core.Json) -> None:
        detail = outcome["detail"].strip(" ;")
        if outcome["fixed"]:
            self.message("Fixed", detail)
            return
        dialog = Adw.AlertDialog(heading="Not fixed", body=detail)
        dialog.add_response("close", "Close")
        if core.chat_available():
            dialog.add_response("discuss", "Discuss…")
        dialog.set_close_response("close")
        dialog.connect("response", lambda _d, r: self.discuss(check, fid, detail) if r == "discuss" else None)
        dialog.present(self)


class App(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id="local.sysdoctor.Gui", flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.add_main_option("finding", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING, "Open on this finding", "ID")

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        options = command_line.get_options_dict().end().unpack()
        window = self.get_active_window()
        if not isinstance(window, Window):
            window = Window(self)
        window.focus_finding = options.get("finding")
        window.present()
        window.scan()
        return 0


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
