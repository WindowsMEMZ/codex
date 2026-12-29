"""Disposable loopback smoke test. Run outside the signing environment."""
import argparse
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading

HOST = 'codex-code-mode-host'


def run(cli, work, missing=False):
    home = work/'home'
    home.mkdir(mode=0o700)
    trap = work/'trap'
    trap.mkdir()
    marker = work/'unexpected'
    rogue = trap/HOST
    rogue.write_text('#!/bin/sh\ntouch "' + str(marker) + '"\nexit 1\n')
    rogue.chmod(0o755)
    env = {k:os.environ[k] for k in ('USER','LANG','SHELL') if k in os.environ}
    env.update(HOME=str(home),CODEX_HOME=str(home),CODEX_SQLITE_HOME=str(home),
               PATH=str(trap)+':'+os.environ['PATH'],TERM='xterm')
    requests = []
    prompt = 'local_runtime_check_394'
    code = """text('v8-' + (111 * 37));
const r = await tools.exec_command({cmd: "printf 'shell-%s' $((317 * 13))", login: false});
text(r.output);"""

    class Server(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_GET(self):
            self.send_error(404)
        def do_POST(self):
            if not self.path.endswith('/responses'):
                self.send_error(404)
                return
            req=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if prompt not in json.dumps(req.get('input')) or len(requests)>1:
                self.send_error(400)
                return
            requests.append(req)
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream')
            self.end_headers()
            response={'id':f'resp-{len(requests)}'}
            item = ({'type':'custom_tool_call','call_id':'check','name':'exec','input':code}
                    if len(requests)==1 else
                    {'type':'message','role':'assistant','id':'m','content':[{'type':'output_text','text':'checked'}]})
            for e in [{'type':'response.created','response':response},
                      {'type':'response.output_item.done','item':item},
                      {'type':'response.completed','response':response}]:
                self.wfile.write(('data: '+json.dumps(e)+'\n\n').encode())
                self.wfile.flush()

    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Server)
    url=f'http://127.0.0.1:{server.server_port}'
    (home/'config.toml').write_text(f"""
cli_auth_credentials_store = "file"
analytics.enabled = false
check_for_update_on_startup = false
features.code_mode = true
features.code_mode_only = true
features.code_mode_host.enabled = true
features.code_mode_host.disable_in_process_fallback = true
model_provider = "local"
model = "gpt-5.5"
web_search = "disabled"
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
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        r=subprocess.run([cli,'exec','--skip-git-repo-check','--sandbox','read-only',prompt],
                         capture_output=True,text=True,env=env,cwd=work,timeout=90)
    finally:
        server.shutdown()
        server.server_close()
    assert not marker.exists()
    assert r.returncode==0 and len(requests)==2,(r.returncode,len(requests),r.stderr[-1800:])
    names={t.get('name') for t in requests[0]['tools']}
    assert {'exec','wait'}<=names and 'exec_command' not in names, names
    o,=[i['output'] for i in requests[1]['input'] if i['type']=='custom_tool_call_output' and i.get('call_id')=='check']
    data=json.dumps(o)
    if missing:
        assert HOST in data and 'v8-4107' not in data and 'shell-4121' not in data,data[:800]
        print('PASS missing host fails closed despite same-name PATH decoy')
    else:
        assert 'v8-4107' in data and 'shell-4121' in data and 'Code Mode is unavailable' not in r.stderr, (data[:1100],r.stderr[-950:])
        print('PASS CLI Code Mode, external host required, V8 and read-only exec_command',cli)


def check(cli):
    with tempfile.TemporaryDirectory() as d:
        run(cli,Path(d).resolve())
    with tempfile.TemporaryDirectory() as d:
        root=Path(d).resolve()
        # A hard link creates a separate physical layout without changing installation files.
        broken=root/cli.resolve().name
        try:
            os.link(cli.resolve(),broken)
        except OSError:
            import shutil
            shutil.copy2(cli.resolve(),broken)
        run(broken,root,True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('cli',type=Path)
    check(p.parse_args().cli.absolute())
