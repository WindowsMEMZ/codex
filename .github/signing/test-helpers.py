"""Native installed runtime checks, no device access and no external servers."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile

cli=Path(sys.argv[1]).resolve(strict=True)
root=cli.parent
head=sys.argv[2]
with tempfile.TemporaryDirectory() as folder:
    home=Path(folder).resolve()
    env={'HOME':str(home),'CODEX_HOME':str(home),'PATH':'/usr/bin:/bin','SHELL':'/bin/bash'}
    def run(exe,*args):
        return subprocess.check_output([root/exe,*args],env=env,cwd=home,timeout=25,text=True)
    assert run('codex-resources/voice/bin/codex-voice-host','--build-commit').strip()==head
    print('PASS private voice host runtime and build stamp')
    (home/'probe').write_text('rg-fixture\n')
    assert run('codex-path/rg','--no-config','-F','rg-fixture','probe').strip()=='rg-fixture'
    print('PASS pinned ripgrep search')
    proc=subprocess.Popen([root/'bin/codex-exec-server','--listen','stdio'],env=env,cwd=home,
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        request=dict(method='initialize',id=1,params=dict(clientName='package-check'))
        proc.stdin.write(json.dumps(request)+'\n')
        proc.stdin.flush()
        assert select.select([proc.stdout],[],[],25)[0]
        r=json.loads(proc.stdout.readline())
        assert r['id']==1 and r['result']['sessionId'] and r['result']['environmentInfo']['executorVersion']=='0.180.0'
        print('PASS exec-server stdio initialize and manifest version')
    finally:
        proc.stdin.close()
        try:
            assert proc.wait(timeout=20)==0
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise
