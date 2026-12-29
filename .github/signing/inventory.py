"""Exact .4 allowlist used independently by staging, signing, verification and publication."""
import hashlib
import json
from pathlib import Path
import stat
import struct
import zipfile

UPSTREAM = {
  "bin/codex": "80203a1d83c9e8ec14ae4089f33adc3cd0d9df1007498cb129f14b2fe811316c",
  "bin/codex-code-mode-host": "00038cc642d3e9ffe1d0418f984aa3c2947639db734116958d767293149fecad",
  "bin/codex-exec-server": "c5f609284de26e22f5bd89af8e56a0cb5c5060fc3f4683471e5f69803a1e3989",
  "codex-package.json": "a369f1929afa6d4c44e83251a293b454a3f974495db788071ff39eee18a3945e",
  "codex-path/rg": "0ae3c100a34a2038f67ea4d9d28c7a4c545b35f64f3d3cb7446398b5dc1c7d71",
  "codex-resources/voice/NOTICE.md": "40097a1799441051aa0b6645cdc819cceb19be73cdd265eb602aa2b15e0b1f48",
  "codex-resources/voice/bin/codex-voice-host": "bc7a9051ceb829703422205677a75c714c1f7f92d880f8559a07098218bf8197",
  "codex-resources/voice/lib/libffi.8.dylib": "c39285d574c17f2e054f764a51265f78143461be7f1a127ce6d8b07686cd81c3",
  "codex-resources/voice/lib/libgio-2.0.0.dylib": "499275c7fe3d9cd9b5f150899b52c7574e427ce59f5bab8691985c3aa215cc1a",
  "codex-resources/voice/lib/libglib-2.0.0.dylib": "3b1879db512afc5e03bb8a1ba085243af49dc94b29d8d52fae61915a551dd103",
  "codex-resources/voice/lib/libgmodule-2.0.0.dylib": "c2a75b7e0d832ff6f1c20f1ba436e3a486337025eef2654a53b0dfd391f2e1be",
  "codex-resources/voice/lib/libgobject-2.0.0.dylib": "937a0e56bd014f7593e1eda832fffa87d332be9be205de96807fe0a8323c75db",
  "codex-resources/voice/lib/libgstapp-1.0.0.dylib": "f55f5f13eb702d135cb7083b1e4ddb072fafd4e66a0c65fc9e6b28f6dfa0a914",
  "codex-resources/voice/lib/libgstaudio-1.0.0.dylib": "6327a2f1502af7af4df10a10bc104c8b98bb389e3b711b881b5d295c8fbf4cf4",
  "codex-resources/voice/lib/libgstbase-1.0.0.dylib": "a52984e4808ab5bfae06040b232529523eb70ece0ce7d7cdfbe8ef3193e3e6ed",
  "codex-resources/voice/lib/libgstnet-1.0.0.dylib": "1663df78a18817edc8e54f4cc77d8593113db1af13973aa98e048219f8052177",
  "codex-resources/voice/lib/libgstpbutils-1.0.0.dylib": "d2f2b78a3c03ea5f10f5738fae3e564ebc8d6613a3c06b0096df840a7edc550f",
  "codex-resources/voice/lib/libgstreamer-1.0.0.dylib": "3408e3b51380d481f248c5d45d8b8c0256becb42b4f2233022e10866e514003d",
  "codex-resources/voice/lib/libgstrtp-1.0.0.dylib": "6e7e1f43ea73626d458cbb099b7d9580b37e2838b314de7bae8d94d6493ae938",
  "codex-resources/voice/lib/libgsttag-1.0.0.dylib": "43ce721dac26785343f06fce504d4bbf82a60f80667c02686844080080f0f081",
  "codex-resources/voice/lib/libgstvideo-1.0.0.dylib": "73c4b9b68a221c9579de8d2677867f654ad148b71b7197a5ed29764570cddd1e",
  "codex-resources/voice/lib/libintl.8.dylib": "e3e3e4722642a33536a12b1df080066d3c86f747a93c56c24333f75f087169c5",
  "codex-resources/voice/lib/libopus.0.dylib": "6871e28ba1d09b77650271b4e87d819f90e7c91002a827044155e314a9da832e",
  "codex-resources/voice/lib/libpcre2-8.0.dylib": "3f9fecb77d4c85f2237cec658f1c8ea5d53de890981e4f73ff2e72d3415796a7",
  "codex-resources/voice/lib/libz.1.dylib": "31b41511a99793b824d025e530f745d4ac3ec1d276f5d57c32f8e3138c62a1ca",
  "codex-resources/voice/licenses/LGPL-2.1.txt": "ad2eec519ebd4b5df86ea84dff24ae3bfa2edea846a703b58902dd221ae375db",
  "codex-resources/voice/licenses/Opus.txt": "01e1167d54a096d123cf6dfbbeb19587278845c6481d2d66d545669846079551",
  "codex-resources/voice/licenses/PCRE2.md": "197d8a73ffee0d6b09adba2f9c677b5f5aede24edf89258a68e48248d010d811",
  "codex-resources/voice/licenses/libffi.txt": "17b64dc60f3b6897a60f971e288b973f655c2edcdf08b25f3c3dd5549857881c",
  "codex-resources/voice/licenses/proxy-libintl.txt": "d245807f90032872d1438d741ed21e2490e1175dc8aa3afa5ddb6c8e529b58e5",
  "codex-resources/voice/licenses/sljit.txt": "5f216505c0f6ea3273caec89e766eef93cdeb7bbb0c429f9360116d7c938feeb",
  "codex-resources/voice/licenses/zlib.txt": "e32ff4e00d9d94930537635291da39e7e612703334bf6fde8c7f1686fe8a45a2",
  "codex-resources/voice/manifest.json": "8ff5c50273d208f4a3a2bc2df317bd593b7ba2d97c1c63ced3b676089bf17235",
  "codex-resources/voice/plugins/libgstapp.dylib": "0a45c0eadf3c7f6b41b6f49d1f49dbac6f8312c26207326a21e5510c06b79704",
  "codex-resources/voice/plugins/libgstaudioconvert.dylib": "5b4217fda30a774a6b2be969e63b114671b89f0c25ccc3ead17548a6b6a78340",
  "codex-resources/voice/plugins/libgstaudioresample.dylib": "1e54cd3eaa788b8d1730cccbef3be980b33656f0abe5e6062405fdf7b5e581f1",
  "codex-resources/voice/plugins/libgstcoreelements.dylib": "117a036058b5d07d72bc375222b484f93a3c880a4a2e5555fe9f6f4ae379e0bd",
  "codex-resources/voice/plugins/libgstopus.dylib": "f7b6619866698b90ae0a6990301651082d565e66281c66b235e2bd00e825bdd8",
  "codex-resources/voice/plugins/libgstrtp.dylib": "70d19a592cffd3fc26aa7c10e1b987d3f837a58efa47f08c1d911e964393cf8d",
  "codex-resources/voice/plugins/libgstrtpmanager.dylib": "015b98c6f0aeac5c27965a39e479e5d0517e79ad08d116470f09a24a2e266dd4",
  "codex-resources/voice/runtime.json": "0a92720aaac8909155e47d37077c75bd00070c23a1bff7b692db2ff735cc28fc",
  "codex-resources/voice/sources.json": "5613f37012effc3e28cdad52a7c88b9098aaaf7aae43f3cb7199f55ffbb15908"
}
CLI = 'codex-aarch64-apple-darwin'
VOICE = 'codex-resources/voice/'
RUNTIME = VOICE+'runtime.json'
MANIFEST = VOICE+'manifest.json'
META = 'codex-package.json'
RG = 'codex-path/rg'
CODE = 'bin/codex-code-mode-host'
EXEC = 'bin/codex-exec-server'
HOST = VOICE+'bin/codex-voice-host'
PRODUCTS = {CLI: 'com.windowsmemz.codex', CODE: 'com.windowsmemz.codex.code-mode-host',
            EXEC: 'com.windowsmemz.codex.exec-server', HOST: 'com.windowsmemz.codex.voice-host'}
LIBS = {k for k in UPSTREAM if k.endswith('.dylib')}
IDS = {**PRODUCTS, **{k: 'com.windowsmemz.codex.voice.' + Path(k).name for k in sorted(LIBS)}}
NAMES = (set(UPSTREAM) - {'bin/codex'}) | {CLI}
SUMS = 'SHA256SUMS'
META_CONTENT = dict(layoutVersion=1, version='0.180.0', target='aarch64-apple-darwin',
                    variant='codex', entrypoint=CLI, execServer=EXEC, resourcesDir='codex-resources',
                    pathDir='codex-path')


def ensure(condition, reason):
    if not condition:
        raise ValueError(reason)


def hashfile(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def inventory(folder):
    return {name:hashfile(folder / name) for name in sorted(NAMES)}


def sums(mapping):
    return ''.join(f'{mapping[name]}  {name}\n' for name in sorted(NAMES)).encode()


def write_json(dest, data):
    dest.write_text(json.dumps(data, indent=2)+'\n')


def rewrite(folder):
    # Source paths, original source digests and licensing material remain intact.
    runtime = json.loads((folder / RUNTIME).read_bytes())
    for entry in runtime['libraries']:
        entry['sha256'] = hashfile(folder / VOICE / entry['path'])
    write_json(folder / RUNTIME, runtime)
    manifest = json.loads((folder / MANIFEST).read_bytes())
    manifest['sha256'] = {k:hashfile(folder / k) for k in manifest['sha256']}
    write_json(folder / MANIFEST, manifest)
    (folder / SUMS).write_bytes(sums(inventory(folder)))


def check_folder(folder, head, signed, checksum=None, binary=None):
    paths = list(folder.rglob('*'))
    ensure(not any(p.is_symlink() for p in paths), 'symlink')
    ensure({p.relative_to(folder).as_posix() for p in paths if not p.is_dir()} == NAMES | {SUMS},
           'unexpected tree')
    files = inventory(folder)
    ensure((folder / SUMS).read_bytes()==sums(files), 'checksum table')
    if checksum:
        ensure(hashfile(folder / SUMS)==checksum, 'checksum pin')
    if binary:
        ensure(files[CLI] == binary, 'CLI pin')
    for name in NAMES:
        if name not in PRODUCTS and name not in (META, MANIFEST) and not (signed and name in LIBS|{RUNTIME}):
            ensure(files[name]==UPSTREAM[name], 'upstream pin '+name)
        if name in IDS or name == RG:
            with (folder / name).open('rb') as f:
                magic,cpu,_,kind=struct.unpack('<IIII', f.read(16))
            ensure((magic,cpu,kind)==(0xfeedfacf,0x0100000c,6 if name in LIBS else 2), 'Mach-O '+name)
    ensure(json.loads((folder / META).read_bytes())==META_CONTENT, 'package metadata')
    data=json.loads((folder / MANIFEST).read_bytes())
    expected={k:files[k] for k in NAMES if (k.startswith(VOICE) and k!=MANIFEST) or k==CLI}
    ensure(data==dict(schemaVersion=1,buildCommit=head,appTarget=META_CONTENT['target'],
                      voiceTarget=META_CONTENT['target'],appVersion=META_CONTENT['version'],sha256=expected),
           'manifest')
    rt=json.loads((folder / RUNTIME).read_bytes())
    ensure({VOICE+d['path']:d['sha256'] for d in rt['libraries']}=={k:files[k] for k in LIBS},
           'library inventory')
    if signed:
        for d in rt['libraries']:
            d['sha256']=UPSTREAM[VOICE+d['path']]
        ensure(hashlib.sha256((json.dumps(rt,indent=2)+'\n').encode()).hexdigest()==UPSTREAM[RUNTIME],
               'source receipt changed')
    return files


def unpack_package(archive, folder, zip_pin, head, signed, checksum=None, binary=None):
    ensure(0 < archive.stat().st_size <= 768*1024**2 and hashfile(archive)==zip_pin, 'ZIP pin')
    with zipfile.ZipFile(archive) as z:
        ensure(sorted(z.namelist()) == sorted(NAMES | {SUMS}), 'ZIP members')
        ensure(sum(i.file_size for i in z.infolist()) <= 1024**3, 'ZIP expansion')
        for item in z.infolist():
            mode = item.external_attr >> 16
            name = item.filename
            executable = name in IDS or name==RG
            # Upstream marks runtime.json executable. Its pinned input bytes
            # are data only. Normalize before signing and require 0644 on output.
            if not signed and name == RUNTIME:
                mode &= ~0o111
            ensure(stat.S_IFMT(mode) in (0, stat.S_IFREG) and not item.flag_bits & 1
                   and bool(mode & 0o111)==executable and not mode & 0o7000, 'ZIP mode '+name)
            ensure(0 < item.file_size <= (768*1024**2 if executable else 1024**2), 'ZIP size')
            dest=folder / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            with z.open(item) as src, dest.open('xb') as out:
                while block:=src.read(1024**2):
                    out.write(block)
            dest.chmod(0o755 if executable else 0o644)
    return check_folder(folder,head,signed,checksum,binary)
