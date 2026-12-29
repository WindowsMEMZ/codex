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
import re
import select
import signal
import struct
import tempfile
import termios
import threading
import time


def check(binary, root, term, preview=None, status=False):
    work = root / ("project-" + "longpath" * 9 + "-endmarker" if status else "work")
    work.mkdir()
    home = root / "codex-home"
    home.mkdir(mode=0o700)
    image = work / "orange.png"
    image.write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAADAAAAAgCAIAAADbtmxLAAAAOklEQVR4nO3OoQHAIADAMOBy"
        "Pgc/E8lEc0Hm2eNX1uvAVyEpJIWkkBSSQlJICkkhKSSFpJAUkkJSSC5ztAG/L+npQwAAAABJRU5ErkJggg=="
    ))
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
                if status:
                    reasoning = {"type": "reasoning", "id": f"rs-{n}", "summary": []}
                    emit({"type": "response.output_item.added", "item": reasoning})
                    emit({"type": "response.reasoning_summary_part.added", "summary_index": 0})
                    emit({"type": "response.reasoning_summary_text.delta", "summary_index": 0,
                          "delta": "**Checking fixture**"})
                if not gates[n].wait(90):
                    return
                if status:
                    reasoning["summary"] = [{"type": "summary_text", "text": "**Checking fixture**"}]
                    emit({"type": "response.output_item.done", "item": reasoning})
                    message = {"type": "message", "id": f"msg-{n}", "role": "assistant",
                               "content": [{"type": "output_text", "text": ""}]}
                    emit({"type": "response.output_item.added", "item": message})
                    for _ in range(42):
                        text = " hello 世界"
                        emit({"type": "response.output_text.delta", "delta": text})
                        message["content"][0]["text"] += text
                        time.sleep(0.12)
                    emit({"type": "response.output_item.done", "item": message})
                if (preview or status) and n == 0:
                    item = {"type": "function_call", "call_id": "only-image",
                            "name": "view_image", "arguments": json.dumps({"path": str(image)})}
                elif preview or n == 6:
                    item = {"type": "message", "id": "done", "role": "assistant",
                            "content": [{"type": "output_text", "text": "done" if preview else f"![orange]({image})"}]}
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
    items = 'tui.status_line = ["model-with-reasoning", "current-dir", "context-used", "codex-version", "output-speed"]'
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
{items if status else ""}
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
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(work)
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 42, 125, 1000, 672))
        env = {k: os.environ[k] for k in ("PATH", "LANG", "USER", "SHELL") if k in os.environ}
        env.update(HOME=str(root), CODEX_HOME=str(home), CODEX_SQLITE_HOME=str(home), TERM=term)
        if status:
            os.execve(binary, [str(binary), "--no-alt-screen", prompt], env)
        if preview:
            env.update(TERM="xterm-256color", TERM_PROGRAM="Apple_Terminal")
            if preview == "iterm":
                env.update(TERM_PROGRAM="iTerm.app", TERM_PROGRAM_VERSION="3.6.0")
            if preview in ("custom", "custom-ansi"):
                env["CODEX_ITERM2_IMAGES"] = "1"
            if preview in ("custom", "apple"):
                env["COLORTERM"] = "truecolor"
            os.execve(binary, [str(binary), "--no-alt-screen", prompt], env)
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
        wait(0, "low", None)
        if status:
            def resize(width):
                screen.clear()
                fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 42, width, 0, 0))
                pump(0.8)
                return re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", screen).decode(errors="replace")

            narrow = resize(40)
            assert "endmarker" in narrow and "Context" in narrow and "≈" not in narrow, narrow[-1800:]
            wide = resize(190)
            assert work.name in wide and "— tok/s" in wide, wide[-1400:]
            gates[0].set()
            pump(2.5)
            live = resize(192)
            assert re.search(r"≈[0-9]+[.][0-9] tok/s", live) and "last ≈" not in live, live[-1400:]
            wait(1, "low", None)
            assert any(item.get("call_id") == "only-image" and
                       item["type"] == "function_call_output" for item in requests[1]["input"])
            paused = resize(193)
            last = re.search(r"last ≈[0-9]+[.][0-9] tok/s", paused)
            assert last and "Context" in paused, paused[-1400:]
            pump(3.5)
            waiting = resize(195)
            assert last.group() in waiting, waiting[-1400:]
            gates[1].set()
            pump(2)
            resumed = resize(191)
            assert re.search(r"≈[0-9]+[.][0-9] tok/s", resumed) and "last ≈" not in resumed, resumed[-1400:]
            os.write(fd, b"\x1b")
            pump(0.8)
            idle = resize(104)
            assert "tok/s" not in idle and "Context" in idle, idle[-1200:]
            print("PASS statusline resize, pending reasoning, streaming, tool boundary, retained rate after wait, resampling and Esc")
            return
        if preview:
            assert b"\x1b]1337;File=" not in screen
            gates[0].set()
            wait(1, "low", None)
            assert any(item.get("call_id") == "only-image" and
                       item["type"] == "function_call_output" for item in requests[1]["input"])
            gates[1].set()
            pump(2)
            inline = preview in ("iterm", "custom", "custom-ansi")

            def verify(data, visible):
                header = b"\x1b]1337;File="
                pattern = (rb"\x1b7\x1b\[3G\x1b\]1337;File=inline=1;width=6;height=1;"
                           rb"preserveAspectRatio=0:([A-Za-z0-9+/=]+)\x07\x1b8")
                strips = re.findall(pattern, data)
                assert len(strips) == data.count(header), "unexpected OSC image or cursor framing"
                if visible and inline:
                    assert len(strips) >= 2 and len(strips) % 2 == 0, (preview, len(strips))
                else:
                    assert not strips
                for strip in strips:
                    png = base64.b64decode(strip, validate=True)
                    assert png.startswith(b"\x89PNG\r\n\x1a\n")
                    assert struct.unpack(">II", png[16:24]) == (48, 16)
                assert ("▀".encode() in data) == (visible and preview == "apple")
                assert b"\x1bP9;1;0q" not in data and b"\x1b_Ga=T" not in data
                print(preview, "strips", len(strips), "rich", visible, flush=True)

            verify(screen, True)
            if inline:
                screen.clear()
                fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 38, 90, 0, 0))
                pump(2)
                verify(screen, True)
                screen.clear()
                enter("/raw on")
                pump(1)
                verify(screen, False)
                screen.clear()
                enter("/raw off")
                pump(1)
                verify(screen, True)
            print("PASS", preview, flush=True)
            return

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
    parser.add_argument("--preview", choices=["iterm", "custom", "custom-ansi", "apple", "ansi"],
                        help="test a single view_image call without attachments or Markdown")
    parser.add_argument("--status", action="store_true", help="exercise the wrapped footer and live output speed")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        check(args.binary.resolve(strict=True), Path(directory).resolve(), args.term, args.preview, args.status)
