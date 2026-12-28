"""Exercise the patched interactive CLI against a disposable loopback Responses server.

Run from a Unix host where the CLI's own workspace sandbox can start. No API
key, model access or existing Codex profile is needed. This checks protocol
bytes, not whether a terminal preserves the picture in its scrollback.
"""

import argparse
import base64
import fcntl
import http.server
import json
import os
from pathlib import Path
import pty
import select
import signal
import struct
import sys
import tempfile
import termios
import threading
import time


def check(binary, root, term, elicitation=None):
    work = root / "work"
    work.mkdir()
    home = root / "codex-home"
    home.mkdir(mode=0o700)
    image = work / "orange.png"
    image.write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAADAAAAAgCAIAAADbtmxLAAAAOklEQVR4nO3OoQHAIADAMOBy"
        "Pgc/E8lEc0Hm2eNX1uvAVyEpJIWkkBSSQlJICkkhKSSFpJAUkkJSSC5ztAG/L+npQwAAAABJRU5ErkJggg=="
    ))
    server_name = "other" if elicitation == "other" else "cua_repl"
    requests = []
    gates = [threading.Event() for _ in range(7)]
    prompt = "inspect_orange_fixture_391"

    class Provider(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_error(404)

        def do_POST(self):
            if not self.path.endswith("/responses"):
                self.send_error(404)
                return
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            # Exclude the separate automatic conversation title request.
            if prompt not in json.dumps(req.get("input")) or not any(
                tool.get("name") == "view_image" for tool in req.get("tools", [])
            ):
                self.send_error(400)
                return
            n = len(requests)
            requests.append(req)
            if n >= len(gates):
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def emit(event):
                self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
                self.wfile.flush()

            response = {"id": f"resp-{n}"}
            try:
                emit({"type": "response.created", "response": response})
                if not gates[n].wait(90):
                    return
                if elicitation and n == 0:
                    item = {"type": "function_call", "call_id": "probe-call",
                            "namespace": f"mcp__{server_name}", "name": "js", "arguments": "{}"}
                elif elicitation:
                    item = {"type": "message", "id": "done", "role": "assistant",
                            "content": [{"type": "output_text", "text": "done"}]}
                elif n == 6:
                    item = {"type": "message", "id": "done", "role": "assistant",
                            "content": [{"type": "output_text", "text": f"![orange]({image})"}]}
                else:
                    cmd = {0: "printf x >> marker", 5: "pwd"}.get(n)
                    item = {"type": "function_call", "call_id": f"c{n}",
                            "name": "exec_command" if cmd else "view_image",
                            "arguments": json.dumps({"cmd": cmd} if cmd else {"path": str(image)})}
                emit({"type": "response.output_item.done", "item": item})
                emit({"type": "response.completed", "response": response})
            except (BrokenPipeError, ConnectionResetError):
                pass  # Esc cancels the paused fifth request.

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    url = f"http://127.0.0.1:{server.server_port}"
    (home / "config.toml").write_text(f"""
cli_auth_credentials_store = "file"
analytics.enabled = false
check_for_update_on_startup = false
features.fast_mode = true
notice.model_migrations."gpt-5.5" = "gpt-6-sol"
model_provider = "local"
model = "gpt-5.5"
model_reasoning_effort = "low"
web_search = "disabled"
sandbox_mode = "workspace-write"
tui.disable_paste_burst = true
chatgpt_base_url = "{url}/backend-api"
otel.metrics_exporter = "none"
[model_providers.local]
name = "local"
base_url = "{url}/v1"
requires_openai_auth = false
wire_api = "responses"
[projects.{json.dumps(str(work))}]
trust_level = "trusted"
""")
    if elicitation:
        fixture = Path(__file__).resolve().with_name("mock-cua-elicitation.py")
        policy = 'approval_policy = "on-request"'
        if elicitation == "policy":
            policy = ("approval_policy = { granular = { sandbox_approval = true, rules = true, "
                      "request_permissions = true, mcp_elicitations = false } }")
        config = home / "config.toml"
        config.write_text(policy + "\n" + config.read_text())
        with config.open("a") as out:
            if elicitation != "default":
                access = "deny" if elicitation == "deny" else "allow"
                print(f'[computer_use]\ndefault_app_access = "{access}"', file=out)
            print(f"[mcp_servers.{server_name}]", file=out)
            print(f"command = {json.dumps(sys.executable)}", file=out)
            print("args =", json.dumps(["-u", str(fixture), elicitation, str(root)]), file=out)
            print('required = true\ndefault_tools_approval_mode = "auto"', file=out)

    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(work)
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 42, 125, 1000, 672))
        env = {k: os.environ[k] for k in ("PATH", "LANG", "USER", "SHELL") if k in os.environ}
        env.update(HOME=str(root), CODEX_HOME=str(home), CODEX_SQLITE_HOME=str(home), TERM=term)
        if term != "xterm":
            env["COLORTERM"] = "truecolor"
        os.execve(binary, [str(binary), "--no-alt-screen", "-i", str(image), prompt], env)

    threading.Thread(target=server.serve_forever, daemon=True).start()
    screen = bytearray()

    def pump(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if select.select([fd], [], [], 0.05)[0]:
                data = os.read(fd, 65536)
                screen.extend(data)
                if b"\x1b[6n" in data:
                    os.write(fd, b"\x1b[1;1R")
                if b"\x1b[c" in data:
                    os.write(fd, b"\x1b[?1;2c")

    def wait(n, effort, tier):
        end = time.monotonic() + 60
        while len(requests) <= n and time.monotonic() < end:
            pump(0.2)
        assert len(requests) == n + 1, (n, len(requests), screen[-500:])
        req = requests[n]
        actual = (req["model"], req["reasoning"]["effort"], req.get("service_tier"))
        print(n, *actual, flush=True)
        assert actual == ("gpt-5.5", effort, tier)
        pump(0.6)

    def enter(command):
        os.write(fd, command.encode())
        pump(0.4)
        os.write(fd, b"\r")
        pump(1.5)

    try:
        if elicitation:
            gates[0].set()
            gates[1].set()
            decision = root / "decision"
            end = time.monotonic() + 45
            while time.monotonic() < end and not decision.exists() and b"ProbeCUA" not in screen:
                pump(0.2)
            assert (root / "call").read_text() == "probe-call"
            if elicitation == "policy":
                assert decision.read_text() == "decline" and b"ProbeCUA" not in screen
            else:
                pump(0.5)
                assert b"ProbeCUA" in screen and not decision.exists(), screen[-500:]
                os.write(fd, b"\x1b")
                end = time.monotonic() + 10
                while not decision.exists() and time.monotonic() < end:
                    pump(0.2)
                assert decision.read_text() == "cancel"
            print("PASS", elicitation, decision.read_text(), flush=True)
            return

        wait(0, "low", None)
        for n, (command, effort, tier) in enumerate([
            ("/model --reasoning=high", "high", None),
            ("/fast", "high", "priority"),
            ("/model gpt-5.6-terra --reasoning=low --speed=standard", "high", "priority"),
            ("/model gpt-5.5 --reasoning=medium --speed=standard", "medium", None),
        ]):
            enter(command)
            gates[n].set()
            wait(n + 1, effort, tier)
        assert b"GPT-5.6 Terra" in screen, "the staged model must be available"
        os.write(fd, b"\x1b")
        pump(2)
        enter("/continue")
        wait(5, "medium", None)
        gates[5].set()
        wait(6, "medium", None)
        gates[6].set()
        pump(3)
        enter("/continue")
        pump(1)
        assert len(requests) == 7 and b"No interrupted request" in screen
        assert (work / "marker").read_bytes() == b"x"
        history = json.dumps(requests[5]["input"])
        assert history.count(prompt) == 1 and "/continue" not in history
        assert (b"\x1bP9;1;0q" in screen) == (term == "foot")
        assert (b"\x1b_Ga=T" in screen) == (term == "xterm-kitty")
        if term == "xterm":
            assert "▀".encode() not in screen
        print("PASS", term)
    finally:
        for gate in gates:
            gate.set()
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        os.close(fd)
        server.shutdown()
        server.server_close()
        os.waitpid(pid, 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--term", choices=["foot", "xterm-kitty", "xterm"], default="foot")
    parser.add_argument("--check-elicitation", action="store_true",
                        help="exercise untrusted MCP permission prompts instead of the chat loop")
    args = parser.parse_args()
    cases = ["default", "allow", "deny", "other", "browser", "policy"] if args.check_elicitation else [None]
    for case in cases:
        with tempfile.TemporaryDirectory() as directory:
            check(args.binary.resolve(strict=True), Path(directory).resolve(), args.term, case)
