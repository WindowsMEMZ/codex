"""Assemble the fixed Apple Silicon layout from local builds and pinned upstream data."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tarfile

TARGET = 'aarch64-apple-darwin'
CLI = 'codex-' + TARGET
VOICE = 'codex-resources/voice/'
ARCHIVE = '5f97f7d00c22de7823bfd2da5561a0f76c444749b7b0917fd6ffaa33831934b1'
INPUTS = json.loads(Path(__file__).with_name('upstream-macos.json').read_text())
BUILDS = {'bin/codex': CLI, 'bin/codex-code-mode-host': 'bin/codex-code-mode-host',
          'bin/codex-exec-server': 'bin/codex-exec-server',
          VOICE+'bin/codex-voice-host': VOICE+'bin/codex-voice-host'}


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def prepare(archive, out, pc):
    assert digest(archive) == ARCHIVE
    out.mkdir()
    with tarfile.open(archive) as src:
        files = [m for m in src if not m.isdir()]
        assert len(files) == len(INPUTS) and {m.name for m in files} == INPUTS.keys()
        for m in files:
            assert m.isfile() and m.name in INPUTS
            if m.name in BUILDS:
                continue
            dest = out / m.name
            dest.parent.mkdir(exist_ok=True, parents=True)
            with dest.open('xb') as f:
                shutil.copyfileobj(src.extractfile(m), f)
            assert digest(dest) == INPUTS[m.name]
            dest.chmod(0o755 if m.mode & 0o111 else 0o644)
    meta = out / 'codex-package.json'
    data = json.loads(meta.read_text())
    assert data['version'] == '0.180.0' and data['entrypoint'] == 'bin/codex'
    data['entrypoint'] = CLI
    meta.write_text(json.dumps(data, indent=2)+'\n')
    # The Rust sys crates use pre-generated bindings. Only supply link metadata
    # for the exact libraries inventoried by the same upstream release.
    pc.mkdir()
    lib = (out / VOICE / 'lib').resolve()
    for name, link in [('glib-2.0','glib-2.0'), ('gobject-2.0','gobject-2.0'),
                       ('gio-2.0','gio-2.0'), ('gmodule-2.0','gmodule-2.0'),
                       ('gstreamer-1.0','gstreamer-1.0'), ('gstreamer-base-1.0','gstbase-1.0'),
                       ('gstreamer-app-1.0','gstapp-1.0'), ('gstreamer-audio-1.0','gstaudio-1.0')]:
        version = '1.28.6' if name.startswith('gst') else '2.88.3'
        assert (lib / f'lib{link}.0.dylib').is_file()
        (pc / (name+'.pc')).write_text(
            f'Name: {name}\nDescription: pinned upstream runtime\nVersion: {version}\n'
            f'Libs: -L{lib} -l{link}.0\n')


def finish(build, out, commit):
    for name, dest in BUILDS.items():
        target = out / dest
        target.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(build / Path(name).name, target)
        target.chmod(0o755)
    manifest = out / VOICE / 'manifest.json'
    data = json.loads(manifest.read_text())
    data['buildCommit'] = commit
    data['sha256'] = {BUILDS.get(k,k): digest(out / BUILDS.get(k,k)) for k in data['sha256']}
    manifest.write_text(json.dumps(data, indent=2)+'\n')
    names = sorted(BUILDS.get(k,k) for k in INPUTS)
    (out / 'SHA256SUMS').write_text(''.join(f'{digest(out/name)}  {name}\n' for name in names))


if __name__ == '__main__':
    action, src, out, arg = sys.argv[1:]
    if action == 'prepare':
        prepare(Path(src), Path(out), Path(arg))
    elif action == 'finish':
        finish(Path(src), Path(out), arg)
    else:
        raise SystemExit('unknown phase')
