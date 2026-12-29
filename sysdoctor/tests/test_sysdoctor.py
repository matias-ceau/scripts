"""Automated tests, written from SPEC-gui.md. They never touch real state, keys or services."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import sysdoctor_core as core

RUNNER = ROOT / "sysdoctor.sh"


def finding(fid: str, **extra: object) -> dict[str, object]:
    return {"id": fid, "summary": f"summary {fid}", "detail": "why", "fix": "effects", "manual": False} | extra


def result(check: str, status: str, *findings: dict[str, object]) -> dict[str, object]:
    return {"check": check, "status": status, "detail": "d", "fixed": None, "findings": list(findings)}


class Env:
    def __init__(self, tmp: Path) -> None:
        self.checks = tmp / "checks"
        self.state = tmp / "state"
        self.bin = tmp / "bin"
        for d in (self.checks, self.state, self.bin):
            d.mkdir()

    def script(self, name: str, body: str) -> None:
        f = self.checks / f"sysdoctor-check-{name}.sh"
        f.write_text("#!/usr/bin/env bash\n" + body)
        f.chmod(0o755)

    def check(self, name: str, status: str, *findings: dict[str, object]) -> None:
        code = {"healthy": 0, "unhealthy": 1, "error": 2}[status]
        self.script(name, f"cat <<'X'\n{json.dumps(result(name, status, *findings))}\nX\nexit {code}\n")

    def stub(self, name: str, body: str) -> None:
        f = self.bin / name
        f.write_text("#!/usr/bin/env bash\n" + body)
        f.chmod(0o755)

    def run(self, *args: str, cmd: Path = RUNNER) -> tuple[int, list[dict], str]:
        p = subprocess.run(
            [str(cmd), *args], check=False, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60
        )
        objs = [json.loads(x) for x in p.stdout.splitlines()] if "--json" in args else []
        return p.returncode, objs, p.stdout + p.stderr


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    e = Env(tmp_path)
    monkeypatch.setenv("SYSDOCTOR_CHECKS_DIR", str(e.checks))
    monkeypatch.setenv("SYSDOCTOR_STATE_DIR", str(e.state))
    monkeypatch.setenv("SYSDOCTOR_NO_DESKTOP", "1")
    monkeypatch.setenv("SYSDOCTOR_TIMEOUT", "2")
    monkeypatch.setenv("PATH", f"{e.bin}:{os.environ['PATH']}")
    return e


# --- runner contract ---------------------------------------------------------


def test_json_keeps_existing_fields_and_adds_findings(env: Env) -> None:
    env.check("a", "unhealthy", finding("a:1"))
    code, [obj], _ = env.run("--json")
    assert code == 1
    assert {"check", "status", "detail", "fixed"} <= obj.keys()
    assert obj["findings"][0]["id"] == "a:1"


@pytest.mark.parametrize("status,code", [("healthy", 0), ("unhealthy", 1), ("error", 2)])
def test_exit_code(env: Env, status: str, code: int) -> None:
    env.check("a", status, *([finding("a:1")] if status == "unhealthy" else []))
    assert env.run("--json")[0] == code
    assert env.run()[0] == code


def test_ignored_finding_does_not_fail_unless_all(env: Env) -> None:
    env.check("a", "unhealthy", finding("a:1"))
    core.ignore("a:1")
    code, [obj], _ = env.run("--json")
    assert code == 0 and obj["status"] == "unhealthy" and obj["findings"][0]["ignored"] is True
    assert env.run("--json", "--all")[0] == 1


def test_partially_ignored_still_fails(env: Env) -> None:
    env.check("a", "unhealthy", finding("a:1"), finding("a:2"))
    core.ignore("a:1")
    assert env.run()[0] == 1


def test_expired_ignore_fails_again(env: Env) -> None:
    env.check("a", "unhealthy", finding("a:1"))
    core.ignore("a:1", until=time.time() - 1)
    assert env.run()[0] == 1


@pytest.mark.parametrize(
    "body", ["echo garbage", "exit 1", "sleep 20", "echo '{}'", 'echo \'{"status":"healthy"}\'; echo x']
)
def test_broken_check_is_error_and_others_still_run(env: Env, body: str) -> None:
    env.script("a", body + "\n")
    env.check("b", "healthy")
    code, objs, _ = env.run("--json")
    assert code == 2
    assert [(o["check"], o["status"]) for o in objs] == [("a", "error"), ("b", "healthy")]


def test_corrupt_ignore_file_hides_nothing(env: Env) -> None:
    env.check("a", "unhealthy", finding("a:1"))
    (env.state / "ignored.json").write_text("{oops")
    assert env.run()[0] == 1
    assert core.load_ignored() == {}


FIXABLE = """
if [[ " $* " == *" --fix "* ]]; then
  echo "$*" >> "$SYSDOCTOR_STATE_DIR/fix.log"
  echo '{"check":"a","status":"healthy","detail":"done","fixed":true,"findings":[]}'; exit 0
fi
"""


def fixable(env: Env, *findings: dict[str, object]) -> Path:
    env.script("a", FIXABLE + f"cat <<'X'\n{json.dumps(result('a', 'unhealthy', *findings))}\nX\nexit 1\n")
    return env.state / "fix.log"


def test_fix_skips_ignored_and_manual_findings(env: Env) -> None:
    log = fixable(env, finding("a:1"), finding("a:2"), finding("a:3", manual=True))
    core.ignore("a:1")
    env.run("--fix", "--json")
    assert "--target a:2" in log.read_text()
    assert "a:1" not in log.read_text() and "a:3" not in log.read_text()


def test_fix_does_not_run_when_nothing_is_eligible(env: Env) -> None:
    log = fixable(env, finding("a:3", manual=True))
    assert env.run("--fix", "--json")[0] == 1
    assert not log.exists()


def test_fix_explicit_target_reaches_manual_finding(env: Env) -> None:
    log = fixable(env, finding("a:3", manual=True))
    assert env.run("--fix", "--json", "--only", "a", "--target", "a:3")[0] == 0
    assert "--target a:3" in log.read_text()


# --- state -------------------------------------------------------------------


def test_scan_alerts_once_then_only_on_change(env: Env) -> None:
    env.check("a", "unhealthy", finding("a:1"))
    assert [f["id"] for f in core.scan().new] == ["a:1"]
    assert core.scan().new == []
    env.check("a", "unhealthy", finding("a:1"), finding("a:2"))
    assert [f["id"] for f in core.scan().new] == ["a:2"]


def test_scan_alerts_on_error_once(env: Env) -> None:
    env.check("a", "error")
    assert len(core.scan().new) == 1
    assert core.scan().new == []


def test_ignored_finding_never_alerts_even_after_returning(env: Env) -> None:
    core.ignore("a:1")
    env.check("a", "unhealthy", finding("a:1"))
    assert core.scan().new == []
    env.check("a", "healthy")
    core.scan()
    env.check("a", "unhealthy", finding("a:1"))
    assert core.scan().new == []


def test_alert_returns_when_ignore_expires(env: Env) -> None:
    env.check("a", "unhealthy", finding("a:1"))
    core.ignore("a:1", until=time.time() + 3600)
    assert core.scan().new == []
    core.ignore("a:1", until=time.time() - 1)
    assert [f["id"] for f in core.scan().new] == ["a:1"]


def test_partial_scan_keeps_other_checks(env: Env) -> None:
    env.check("a", "healthy")
    env.check("b", "unhealthy", finding("b:1"))
    core.scan()
    env.check("a", "unhealthy", finding("a:1"))
    core.scan(only="a")
    assert {r["check"]: r["status"] for r in core.load_last()["results"]} == {"a": "unhealthy", "b": "unhealthy"}


def test_history_records_changes_only(env: Env) -> None:
    env.check("a", "healthy")
    core.scan()
    core.scan()
    env.check("a", "unhealthy", finding("a:1"))
    core.scan()
    assert [h["status"] for h in core.load_history("a")] == ["unhealthy", "healthy"]


def test_unignore(env: Env) -> None:
    core.ignore("a:1")
    core.unignore("a:1")
    assert core.load_ignored() == {}


def test_concurrent_ignores_are_all_kept(env: Env) -> None:
    cli = ROOT / "sysdoctor-state.py"
    ps = [subprocess.Popen([str(cli), "ignore", f"x:{i}"]) for i in range(12)]
    assert all(p.wait(20) == 0 for p in ps)
    assert len(core.load_ignored()) == 12


def test_waybar_output(env: Env) -> None:
    env.check("a", "unhealthy", finding("a:1", summary="disk <full> & sad"))
    core.scan()
    w = core.waybar()
    assert w["class"] == "problem" and "1" in w["text"]
    assert "disk &lt;full&gt; &amp; sad" in w["tooltip"]
    core.ignore("a:1")
    assert core.waybar()["class"] == "healthy"


def test_scan_cli_exit_code(env: Env) -> None:
    cli = ROOT / "sysdoctor-state.py"
    env.check("a", "unhealthy", finding("a:1"))
    assert env.run("scan", "--notify", cmd=cli)[0] == 1
    core.ignore("a:1")
    assert env.run("scan", "--notify", cmd=cli)[0] == 0


def test_view_states(env: Env) -> None:
    assert core.check_state(result("a", "healthy"), {}) == "healthy"
    r = result("a", "unhealthy", finding("a:1"))
    assert core.check_state(r, {}) == "problem"
    assert core.check_state(r, {"a:1": {"until": None}}) == "ignored"
    assert core.check_state(result("a", "error"), {}) == "error"


# --- discuss -----------------------------------------------------------------


def test_chat_prompt_holds_the_context(env: Env) -> None:
    env.check("a", "unhealthy", finding("a:1", detail="the reason", fix="the effects"))
    core.scan()
    prompt = core.chat_prompt("a", "a:1", outcome="fix exploded")
    for part in ("summary a:1", "a:1", "the reason", "the effects", "fix exploded", "unhealthy"):
        assert part in prompt


def test_chat_prompt_for_a_check_that_errored(env: Env) -> None:
    env.check("a", "error")
    core.scan()
    assert "A: d" in core.chat_prompt("a", "a:error")


def test_chat_never_bypasses_permissions(env: Env) -> None:
    cmd = core.chat_command("a", "PROMPT")
    assert cmd[cmd.index("--permission-mode") + 1] == "manual"
    assert cmd[cmd.index("--setting-sources") + 1] == "user"
    assert not any("bypass" in x or "dangerous" in x for x in cmd)
    assert cmd[-1] == "PROMPT"


def test_chat_cli_opens_terminal_then_checks_again(env: Env) -> None:
    env.check("a", "unhealthy", finding("a:1"))
    env.check("b", "healthy")
    core.scan()
    env.stub("claude", "")
    env.stub("kitty", 'printf "%s\\n" "$@" > "$SYSDOCTOR_STATE_DIR/kitty.log"')
    env.check("a", "healthy")
    code, _, out = env.run("chat", "a", "a:1", "--outcome", "it broke", cmd=ROOT / "sysdoctor-state.py")
    assert code == 0, out
    log = (env.state / "kitty.log").read_text()
    assert "summary a:1" in log and "it broke" in log
    assert {r["check"]: r["status"] for r in core.load_last()["results"]} == {"a": "healthy", "b": "healthy"}


def test_only_one_chat_per_finding(env: Env) -> None:
    env.check("a", "unhealthy", finding("a:1"))
    core.scan()
    env.stub("kitty", 'echo x >> "$SYSDOCTOR_STATE_DIR/kitty.log"; sleep 2')
    cmd = [str(ROOT / "sysdoctor-state.py"), "chat", "a", "a:1"]
    codes = [p.wait(20) for p in [subprocess.Popen(cmd) for _ in range(2)]]
    assert sorted(codes) == [0, 1]
    assert (env.state / "kitty.log").read_text() == "x\n"


def test_chat_cli_rejects_unknown_finding(env: Env) -> None:
    env.check("a", "healthy")
    core.scan()
    env.stub("kitty", 'touch "$SYSDOCTOR_STATE_DIR/kitty.log"')
    assert env.run("chat", "a", "a:nope", cmd=ROOT / "sysdoctor-state.py")[0] != 0
    assert not (env.state / "kitty.log").exists()


def test_chat_unavailable_without_claude(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(env.bin))
    env.stub("kitty", "")
    assert core.chat_available() is False
    env.stub("claude", "")
    assert core.chat_available() is True


# --- real checks, with stubbed system commands -------------------------------

SYSTEMCTL = """
echo "$*" >> "$SYSDOCTOR_STATE_DIR/systemctl.log"
case "$*" in
  *--user*list-units*) echo '[{"unit":"sysdoctor-check.service","description":"self"}]' ;;
  *list-units*) [[ -e "$SYSDOCTOR_STATE_DIR/restarted" ]] && echo '[{"unit":"b.service","description":"B"}]' ||
     echo '[{"unit":"a.service","description":"A \\"quoted\\""},{"unit":"b.service","description":"B"}]' ;;
  *restart*a.service) touch "$SYSDOCTOR_STATE_DIR/restarted" ;;
  *show*NRestarts*) echo 0 ;;
  *show*) echo exit-code ;;
esac
"""
SERVICES = ROOT / "checks/sysdoctor-check-services.sh"


def test_services_lists_units_but_not_itself(env: Env) -> None:
    env.stub("systemctl", SYSTEMCTL)
    code, [obj], _ = env.run("--check", "--json", cmd=SERVICES)
    assert code == 1
    assert [f["id"] for f in obj["findings"]] == ["services:system:a.service", "services:system:b.service"]


def test_services_fix_restarts_only_the_target(env: Env) -> None:
    env.stub("systemctl", SYSTEMCTL)
    env.stub("sudo", '[[ $1 == -n ]] && shift; exec "$@"')
    _, [obj], _ = env.run("--fix", "--json", "--target", "services:system:a.service", cmd=SERVICES)
    log = (env.state / "systemctl.log").read_text()
    assert obj["fixed"] is True and obj["status"] == "unhealthy"
    assert "a.service" in log and not any("restart" in x and "b.service" in x for x in log.splitlines())


def test_services_fix_is_not_fooled_by_a_crash_loop(env: Env) -> None:
    # Between two automatic restarts a crashing unit is not listed as failed.
    env.stub(
        "systemctl",
        """
case "$*" in
  *restart*) touch "$SYSDOCTOR_STATE_DIR/restarted" ;;
  *--user*list-units*) echo '[]' ;;
  *list-units*) [[ -e "$SYSDOCTOR_STATE_DIR/restarted" ]] && echo '[]' || echo '[{"unit":"a.service","description":"A"}]' ;;
  *show*NRestarts*) echo 2 ;;
  *show*) echo exit-code ;;
esac
""",
    )
    env.stub("sudo", '[[ $1 == -n ]] && shift; exec "$@"')
    _, [obj], _ = env.run("--fix", "--json", "--target", "services:system:a.service", cmd=SERVICES)
    assert obj["fixed"] is False
    assert [f["id"] for f in obj["findings"]] == ["services:system:a.service"]


def test_services_fix_refuses_unknown_or_missing_target(env: Env) -> None:
    env.stub("systemctl", SYSTEMCTL)
    for args in ([], ["--target", "services:system:sshd.service"]):
        _, [obj], _ = env.run("--fix", "--json", *args, cmd=SERVICES)
        assert obj["fixed"] is False
    assert "restart" not in (env.state / "systemctl.log").read_text()


def test_dismissed_password_prompt_is_cancelled(env: Env) -> None:
    env.stub("systemctl", SYSTEMCTL)
    env.stub("sudo", "exit 1")
    env.stub("pkexec", "exit 126")
    _, [obj], _ = env.run("--fix", "--json", "--target", "services:system:a.service", cmd=SERVICES)
    assert obj["fixed"] is False and "cancelled" in obj["detail"]


def test_dns_fix_in_fake_root(env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "run/systemd/resolve").mkdir(parents=True)
    (root / "run/systemd/resolve/stub-resolv.conf").write_text("nameserver 127.0.0.53\n")
    (root / "etc/resolv.conf").write_text("nameserver 1.1.1.1\n")
    monkeypatch.setenv("SYSDOCTOR_TEST_ROOT", str(root))
    env.stub("sudo", '[[ $1 == -n ]] && shift; exec "$@"')
    env.stub("systemctl", 'echo "$*" >> "$SYSDOCTOR_STATE_DIR/systemctl.log"')
    env.stub(
        "resolvectl",
        '[[ -L "$SYSDOCTOR_TEST_ROOT/etc/resolv.conf" ]] && m=stub || m=foreign\necho "  resolv.conf mode: $m"',
    )
    dns = ROOT / "checks/sysdoctor-check-dns.sh"
    code, [obj], _ = env.run("--check", "--json", cmd=dns)
    assert code == 1 and obj["findings"][0]["id"] == "dns:resolv-mode"
    code, [obj], _ = env.run("--fix", "--json", cmd=dns)
    assert code == 0 and obj["fixed"] is True
    assert "dns=systemd-resolved" in (root / "etc/NetworkManager/conf.d/dns.conf").read_text()
    assert (env.state / "systemctl.log").read_text() == "restart NetworkManager.service\n"


def test_gpg_expired_subkey_with_valid_replacement(env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "g"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("GNUPGHOME", str(home))
    gpg = ["gpg", "--batch", "--quiet", "--passphrase", "", "--pinentry-mode", "loopback"]
    old = ["--faked-system-time", "20250101T000000!"]
    subprocess.run([*gpg, *old, "--quick-gen-key", "t <t@example.invalid>", "ed25519", "sign", "never"], check=True)
    listing = subprocess.run([*gpg, "-K", "--with-colons"], capture_output=True, text=True, check=True).stdout
    fpr = next(x.split(":")[9] for x in listing.splitlines() if x.startswith("fpr"))
    subprocess.run([*gpg, *old, "--quick-add-key", fpr, "cv25519", "encr", "10d"], check=True)
    subprocess.run([*gpg, "--quick-add-key", fpr, "cv25519", "encr", "2y"], check=True)
    try:
        check = ROOT / "checks/sysdoctor-check-gpg.sh"
        code, [obj], _ = env.run("--check", "--json", cmd=check)
        [f] = obj["findings"]
        assert code == 1 and f["id"].startswith("gpg:") and f["id"].endswith(":expired")
        assert "still valid" in f["detail"]
        code, [obj], out = env.run("--fix", "--json", "--target", f["id"], cmd=check)
        assert code == 0 and obj["fixed"] is True, out
    finally:
        subprocess.run(["gpgconf", "--kill", "gpg-agent"], check=False)
