"""No Apple identity required. Never import a real certificate in these tests."""
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

spec = importlib.util.spec_from_file_location("guard", "guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
P = json.loads(Path("request.json").read_text())
I = guard.inventory
TEAM = "TESTID1234"
LEAF = "a" * 64
SELECTOR = "b" * 40
FAKE = base64.b64encode(b"invalid-fixture-only").decode()


class Checks(unittest.TestCase):
    def test_request(self):
        guard.valid_request(P)
        for field, bad in [("version", "1.2.3-alpha.1"), ("version", "1.2.3/../bad"),
                           ("mode", "execute"), ("head", "refs/heads/main"), ("artifact", 0),
                           ("binary_sha256", "0" * 63), ("zip_sha256", "d" * 65)]:
            with self.subTest(field=field), self.assertRaises(guard.Rejected):
                guard.valid_request(dict(P, **{field: bad}))
        fake = dict(P, mode="sign", team=TEAM, leaf_sha256=LEAF, version="1.2.3", binary_sha256="d"*64)
        guard.valid_request(fake)
        guard.valid_request(dict(fake, mode="audit", team=None, leaf_sha256=None,
                                 binary_sha256="discover"))
        with self.assertRaises(guard.Rejected):
            guard.valid_request(dict(fake, binary_sha256="discover"))
        with self.assertRaises(guard.Rejected):
            guard.valid_request(dict(fake, team="environment", leaf_sha256="environment"))
        with self.assertRaises(guard.Rejected):
            guard.valid_request(dict(fake, team="environment"))
        for overrides in (dict(team=None), dict(leaf_sha256=None), dict(version="0.180.0-wmemz.2"), dict(version="0.180.0-wmemz.4")):
            with self.assertRaises(guard.Rejected):
                guard.valid_request({**fake, **overrides})

    def test_metadata(self):
        repo = dict(id=guard.REPO_ID, full_name=guard.REPO)
        branch = "patched/rust-v" + P["version"]
        run = dict(id=P["run"], run_attempt=P["attempt"], event="push", path=guard.BUILD,
                   workflow_id=470431091, head_sha=P["head"], head_branch=branch,
                   status="completed", conclusion="success", head_repository=repo,
                   repository=repo, run_started_at="1", updated_at="3")
        steps = [dict(name=s, conclusion="success")
                 for s in ("Check native runner", "Compile and smoke test the CLI", "Stage pinned upstream runtime libraries and notices")]
        job = dict(id=P["job"], steps=steps, conclusion="success", name="build")
        origin = dict(id=P["run"], head_sha=P["head"], head_branch=branch,
                      head_repository_id=guard.REPO_ID, repository_id=guard.REPO_ID)
        artifact = dict(id=P["artifact"], workflow_run=origin, created_at="2",
                        name="codex-arm64-" + P["head"], expired=False,
                        digest="sha256:" + P["zip_sha256"])
        source = b"test-only"
        with patch.object(guard, "BUILD_SHA", hashlib.sha256(source).hexdigest()):
            guard.validate_source(P, run, job, artifact, source)
            for record, field, value in [(run, "event", "pull_request"), (run, "head_repository", {}),
                                         (run, "head_branch", "patched/rust-v9.9.9"),
                                         (run, "conclusion", "cancelled"), (run, "run_attempt", 0),
                                         (run, "head_sha", "x"), (job, "steps", []),
                                         (origin, "head_repository_id", 1), (origin, "id", 0),
                                         (artifact, "expired", True), (artifact, "created_at", "0"),
                                         (artifact, "digest", "x"), (artifact, "id", 0)]:
                with self.subTest(field=field), patch.dict(record, {field: value}):
                    with self.assertRaises((guard.Rejected, KeyError)):
                        guard.validate_source(P, run, job, artifact, source)
            with self.assertRaises(guard.Rejected):
                guard.validate_source(P, run, job, artifact, b"other")

    def test_archive(self):
        for case in ("link", "member", "duplicate", "missing", "intel", "mode", "checksum", "pin", "good"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as name:
                root = Path(name)
                archive = root / "sample.zip"
                contents = {}
                for file in I["NAMES"]:
                    kind = 6 if file in I["LIBS"] else 2
                    cpu = 7 if case == "intel" and file == I["CODE"] else 0x0100000c
                    contents[file] = struct.pack("<IIII", 0xfeedfacf, cpu, 0, kind)
                contents[I["META"]] = json.dumps(I["META_CONTENT"]).encode()
                def digest(key):
                    return hashlib.sha256(contents[key]).hexdigest()
                contents[I["RUNTIME"]] = json.dumps(dict(libraries=[
                    dict(path=k.removeprefix(I["VOICE"]),sha256=digest(k)) for k in I["LIBS"]
                ])).encode()
                contents[I["MANIFEST"]] = json.dumps(dict(
                    schemaVersion=1,buildCommit=P["head"],appTarget="aarch64-apple-darwin",
                    voiceTarget="aarch64-apple-darwin",appVersion="0.180.0",
                    sha256={k:digest(k) for k in contents if k==I["CLI"] or
                            (k.startswith(I["VOICE"]) and k!=I["MANIFEST"])})).encode()
                hashes = {k:digest(k) for k in contents}
                contents[I["SUMS"]] = b"broken" if case=="checksum" else I["sums"](hashes)
                with zipfile.ZipFile(archive, "w") as src:
                    for key, data in contents.items():
                        if case=="missing" and key==I["EXEC"]:
                            continue
                        info=zipfile.ZipInfo(key)
                        mode=0o100755 if key in guard.IDS or key==I["RG"] else 0o100644
                        if key==I["CODE"]:
                            mode={"link":0o120755, "mode":0o100600}.get(case,mode)
                        info.external_attr=mode<<16
                        src.writestr(info,data)
                    if case in ("member","duplicate"):
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore",UserWarning)
                            src.writestr("../extra" if case=="member" else I["HOST"],b"inert")
                args=(archive,root/"out",guard.digest(archive),P["head"],False,
                      "0"*64 if case=="pin" else digest(I["SUMS"]),digest(I["CLI"]))
                with patch.dict(I["UPSTREAM"],hashes):
                    if case=="good":
                        self.assertEqual(I["unpack_package"](*args),hashes)
                    else:
                        with self.assertRaises(ValueError):
                            I["unpack_package"](*args)

    def test_identity_and_signature(self):
        subject = f"Developer ID Application: Test ({TEAM})"
        entry = f'  1) {SELECTOR} "{subject}"\n'
        cert = f"SHA-256 hash: {LEAF}\nSHA-1 hash: {SELECTOR}"
        request = dict(team=TEAM, leaf_sha256=LEAF)
        self.assertEqual(guard.identity(entry, cert, request), (SELECTOR, TEAM, LEAF))
        automatic = dict(team="environment", leaf_sha256="environment")
        self.assertEqual(guard.identity(entry, cert, automatic), (SELECTOR, TEAM, LEAF))
        for listing, fingerprints in [(entry * 2, cert), (entry, cert + "\n" + cert),
                                      (entry.replace("Application", "Installer"), cert),
                                      (entry.replace(TEAM, "invalid"), cert), (entry, "")]:
            with self.assertRaises(guard.Rejected):
                guard.identity(listing, fingerprints, automatic)
        for team, leaf in [(TEAM + "\n", LEAF), ("", LEAF), (TEAM, "x")]:
            with self.assertRaises(guard.Rejected):
                guard.validate_public_identity(automatic, team, leaf)
        for listing, fingerprints in [(entry * 2, cert), (entry, cert.replace(LEAF, "0" * 64)),
                                      (entry.replace(TEAM, "OTHERT1234"), cert),
                                      (entry.replace("Application", "Installer"), cert)]:
            with self.assertRaises(guard.Rejected):
                guard.identity(listing, fingerprints, request)
        details = (f"Identifier={guard.IDENTIFIER}\nAuthority={subject}\nTeamIdentifier={TEAM}\n"
                   "flags=0x10000(runtime)\nTimestamp=Dec 29, 2026\n")
        rule = (f'designated => identifier "{guard.IDENTIFIER}" and anchor apple generic and '
                'certificate 1[field.1.2.840.113635.100.6.2.6] /* exists */ and '
                'certificate leaf[field.1.2.840.113635.100.6.1.13] /* exists */ and '
                f'certificate leaf[subject.OU] = "{TEAM}"')
        guard.check_details(details, rule, TEAM)
        for bad in ("Timestamp", "runtime", "Developer ID Application", "Identifier", "TeamIdentifier"):
            with self.assertRaises(guard.Rejected):
                guard.check_details(details.replace(bad, ""), rule, TEAM)
        for bad in ("anchor apple generic", TEAM, "1.13", guard.IDENTIFIER):
            with self.assertRaises(guard.Rejected):
                guard.check_details(details, rule.replace(bad, "other"), TEAM)

    def test_signed_leaf_checked_on_clean_runner(self):
        def display(*argv):
            if argv[1] == "--display":
                prefix = argv[2].removeprefix("--extract-certificates=")
                Path(prefix + "0").write_bytes(b"public-leaf-fixture")
            return ""
        with patch.object(guard, "system", display), patch.object(guard, "check_details") as details:
            guard.verify_signature("inert", TEAM, hashlib.sha256(b"public-leaf-fixture").hexdigest())
            details.assert_called_once()
            with self.assertRaisesRegex(guard.Rejected, "signed leaf fingerprint"):
                guard.verify_signature("inert", TEAM, "0" * 64)

    def test_codesign_error_is_redacted(self):
        result = guard.subprocess.CompletedProcess([], 1, b"private fixture: errSecInternalComponent")
        with patch.object(guard.subprocess, "run", return_value=result):
            with self.assertRaises(guard.Rejected) as caught:
                guard.system(guard.CODESIGN, "--force", "fixture")
        self.assertEqual(str(caught.exception), "codesign --force failed: errSecInternalComponent")

    def test_isolated_keychain_cleanup_and_arguments(self):
        for fail in (None, "import", "set-key-partition-list", "--force"):
            calls = []
            def simulated(*argv):
                calls.append(argv)
                if argv[1] == fail:
                    raise guard.Rejected("simulated failure")
                if argv[1] == "list-keychains":
                    return '"/test/login.keychain-db"'
                if argv[1] == "create-keychain":
                    argv[-1].touch()
                if argv[1] == "find-identity":
                    return f' 1) {SELECTOR} "Developer ID Application: Sample ({TEAM})"'
                if argv[1] == "find-certificate":
                    return f"SHA-256 hash: {LEAF}\nSHA-1 hash: {SELECTOR}"
                return ""
            with tempfile.TemporaryDirectory() as name, patch.object(guard, "system", simulated), patch.dict(
                    I, check_folder=lambda *args: {k:guard.digest(root/k) for k in guard.IDS}):
                root = Path(name)
                folder=root/"payload"
                folder.mkdir()
                for k in guard.IDS:
                    exe=root/k
                    exe.parent.mkdir(parents=True,exist_ok=True)
                    exe.write_bytes(b"inert")
                before=set(root.iterdir())
                request=dict(team=TEAM,leaf_sha256=LEAF,head=P["head"],sums_sha256="b"*64,
                             binary_sha256=guard.digest(exe))
                if fail:
                    with self.assertRaises(guard.Rejected):
                        guard.import_and_sign(root,request,FAKE,"fixture",root)
                else:
                    guard.import_and_sign(root,request,FAKE,"fixture",root)
                    signed=[a for a in calls if a[0]==guard.CODESIGN]
                    self.assertEqual(len(signed),29)
                    self.assertEqual({a[-1] for a in signed},{root/k for k in guard.IDS})
                    for a in signed:
                        k=a[-1].relative_to(root).as_posix()
                        self.assertEqual(a[4:11],("--sign",SELECTOR,"--identifier",guard.IDS[k],
                                                   "--timestamp","--options","runtime"))
                        self.assertEqual("--entitlements" in a, k in (I["CODE"],I["HOST"]))
                self.assertEqual(set(root.iterdir()),before)
                self.assertEqual(calls[-2][1], "delete-keychain")
                self.assertEqual(calls[-1][-1], "/test/login.keychain-db")

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS security")
    def test_entitlements_on_inert_macho(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            target=root/"fixture"
            guard.subprocess.run(["/usr/bin/clang","-x","c","-","-o",target],
                                 input=b"int main(void){return 0;}",check=True)
            for ent in guard.ENTITLEMENTS.values():
                plist=root/"fixture.plist"
                plist.write_bytes(guard.plistlib.dumps(ent))
                guard.system(guard.CODESIGN,"--force","-s","-","--entitlements",plist,target)
                self.assertEqual(guard.read_entitlements(target),ent)

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS security")
    def test_real_invalid_import_and_cleanup(self):
        before = guard.system(guard.SEC, "list-keychains", "-d", "user")
        calls = []
        original = guard.system
        def observe(*args):
            calls.append(args[1])
            return original(*args)
        with tempfile.TemporaryDirectory() as name, patch.object(guard, "system", observe):
            with self.assertRaisesRegex(guard.Rejected, "macOS tool failed: security"):
                guard.import_and_sign(Path("not-an-executable"), {}, FAKE, "fixture", Path(name))
            self.assertIn("import", calls)
            self.assertIn("delete-keychain", calls)
            self.assertNotIn("--force", calls)
            self.assertFalse(list(Path(name).iterdir()))
        self.assertEqual(guard.system(guard.SEC, "list-keychains", "-d", "user"), before)


if __name__ == "__main__":
    os.umask(0o077)
    unittest.main(verbosity=2)
