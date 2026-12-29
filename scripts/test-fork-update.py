"""Release CLI checks for disposable CI runners. --tap runs a real, already-current upgrade.

No model, API key, or user prompts are sent. A future cache entry exercises
the update picker, but the updater must re-read the actual public Tap before
running Homebrew. This test never overrides the update URL or Homebrew path.
"""

import argparse
import datetime
import fcntl
import json
import os
from pathlib import Path
import pty
import re
import select
import signal
import struct
import subprocess
import tempfile
import termios
import time


COMMAND = "brew upgrade --cask WindowsMEMZ/tap/codex"
RELEASES = "https://github.com/WindowsMEMZ/codex/releases"


def check(binary, version, root, tap):
    work = root / "work"
    work.mkdir()
    home = root / "codex-home"
    home.mkdir(mode=0o700)
    env = {k: os.environ[k] for k in ("PATH", "LANG", "USER", "SHELL", "TMPDIR") if k in os.environ}
    env.update(HOME=str(root), CODEX_HOME=str(home), CODEX_SQLITE_HOME=str(home),
               TERM="xterm-256color", HOMEBREW_NO_ANALYTICS="1", HOMEBREW_NO_AUTO_UPDATE="1")
    # Homebrew keeps its trust database and installed cache in the CI user's home.
    if tap:
        assert os.environ.get("GITHUB_ACTIONS") == "true", "run --tap on a disposable runner"
        env["HOME"] = os.environ["HOME"]

    def cli(*args):
        return subprocess.run([binary, *args], cwd=work, env=env, text=True, timeout=120,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    assert f"codex-cli {version}" in cli("--version").stdout.splitlines()
    assert cli("--help").returncode == 0
    if not tap:
        env["CODEX_MANAGED_BY_NPM"] = "1"
        result = cli("update")
        assert result.returncode and RELEASES in result.stdout, result.stdout
        assert "WindowsMEMZ/tap/codex" in result.stdout and "npm install" not in result.stdout
        print("PASS non-Tap manual guidance, no package manager or daemon update")
        return

    config = home / "config.toml"
    cache = home / "windowsmemz-tap-version.json"

    def metadata(latest):
        return dict(channel="tap", latest_version=latest, dismissed_version=None,
                    last_checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat())

    official = home / "version.json"
    official.write_text(json.dumps(dict(latest_version="999.1.0",
                                        last_checked_at=metadata(version)["last_checked_at"])))
    old = official.read_bytes()

    def session(latest, enabled, accept):
        config.write_text(f"""
cli_auth_credentials_store = "file"
analytics.enabled = false
check_for_update_on_startup = {str(enabled).lower()}
model_provider = "local"
model = "gpt-5.5"
notice.model_migrations."gpt-5.5" = "gpt-6-sol"
chatgpt_base_url = "http://127.0.0.1:1/backend-api"
otel.metrics_exporter = "none"
[model_providers.local]
name = "local"
base_url = "http://127.0.0.1:1/v1"
requires_openai_auth = false
wire_api = "responses"
[projects.{json.dumps(str(work))}]
trust_level = "trusted"
""")
        if latest:
            cache.write_text(json.dumps(metadata(latest)))
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(work)
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 45, 150, 1200, 720))
            os.execve(binary, [str(binary), "--no-alt-screen"], env)
        screen = bytearray()
        sent = False
        exited = False
        try:
            deadline = time.monotonic() + (150 if accept else 50)
            while time.monotonic() < deadline:
                if select.select([fd], [], [], 0.1)[0]:
                    try:
                        data = os.read(fd, 65536)
                    except OSError:
                        break
                    if not data:
                        break
                    screen.extend(data)
                    if b"\x1b[6n" in data:
                        os.write(fd, b"\x1b[1;1R")
                    if b"\x1b[c" in data:
                        os.write(fd, b"\x1b[?1;2c")
                text = re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", screen).decode(errors="replace")
                if accept and not sent and COMMAND in text and "Skip until next version" in text:
                    assert RELEASES in text and version in text and latest in text, text[-2000:]
                    time.sleep(0.6)
                    os.write(fd, b"\r")
                    sent = True
                if not accept and "OpenAI Codex" in text and (latest or cache.exists()):
                    time.sleep(0.5)
                    break
            output = screen.decode(errors="replace")
            assert "openai/codex/releases" not in output and "999.1.0" not in output
            if accept:
                assert sent and f"Updating Codex via `{COMMAND}`" in output, output[-2000:]
                assert f"WindowsMEMZ Codex {version} is up to date." in output, output[-2000:]
                _, status = os.waitpid(pid, 0)
                exited = True
                assert os.waitstatus_to_exitcode(status) == 0
            else:
                assert "OpenAI Codex" in text and "Update available" not in text, text[-1200:]
                assert json.loads(cache.read_text())["latest_version"] == (latest or version)
            assert official.read_bytes() == old
            print(f"PASS PTY cache={latest or 'live Tap'} enabled={enabled} accept={accept}", flush=True)
        finally:
            if not exited:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)
            os.close(fd)

    session(None, True, False)
    session(version, True, False)
    session("999.0.0-wmemz.10", False, False)
    session("999.0.0-wmemz.10", True, True)
    result = cli("update")
    assert result.returncode == 0 and COMMAND in result.stdout and "up to date" in result.stdout, result.stdout
    print(f"PASS codex update invoked {COMMAND} on the verified installation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("version")
    parser.add_argument("--tap", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        check(args.binary.absolute(), args.version, Path(temp).resolve(), args.tap)
