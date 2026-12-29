"""Offline validation of the read-only release handoff. Uses no key or GitHub token."""
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

spec = importlib.util.spec_from_file_location("handoff", Path(__file__).with_name("verify-signed-handoff.py"))
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)


class Handoff(unittest.TestCase):
    def setUp(self):
        pins = self.pins = dict(candidate="a"*40, signer="b"*40, version="1.2.3", run=1,
                                artifact=2, team="TESTID1234", leaf_sha256="a"*64, zip="c"*64,
                                binary="d"*64)
        repo = dict(full_name=handoff.REPO, id=handoff.REPO_ID)
        actor = dict(id=45706356)
        run = self.run_info = dict(id=1, run_attempt=1, workflow_id=472734900, actor=actor,
                                   triggering_actor=actor, head_branch=handoff.SIGNING,
                                   head_sha=pins["signer"], event="push", status="completed",
                                   path=".github/workflows/developer-id-signing.yml",
                                   conclusion="success", head_repository=repo, repository=repo,
                                   run_started_at="1", updated_at="3")
        jobs = self.jobs = [dict(name=name, conclusion="success", run_id=1, run_attempt=1,
                                 head_sha=pins["signer"], steps=[dict(conclusion="success")])
                            for name in ("inspect", "sign", "regression")]
        self.request = dict(head=pins["candidate"], version=pins["version"], team=pins["team"],
                            leaf_sha256=pins["leaf_sha256"], binary_sha256="e"*64,
                            zip_sha256="f"*64, artifact=3, mode="sign")
        origin = dict(id=1, head_sha=pins["signer"], head_branch=handoff.SIGNING,
                      repository_id=repo["id"], head_repository_id=repo["id"])
        self.artifact = dict(id=2, expired=False, name="signed-arm64-" + pins["candidate"],
                             workflow_run=origin, created_at="2", digest="sha256:" + pins["zip"])
        self.responses = {
            "actions/runs/1/attempts/1": run,
            "actions/runs/1/attempts/1/jobs": dict(total_count=3, jobs=jobs),
            "git/ref/heads/patched/rust-v1.2.3": dict(object=dict(sha=pins["candidate"])),
            "actions/artifacts/2": self.artifact,
        }

    def get(self, endpoint):
        if endpoint == "contents/.github/signing/request.json?ref=" + self.pins["signer"]:
            return dict(content=base64.b64encode(json.dumps(self.request).encode()))
        return self.responses[endpoint]

    def test_pins(self):
        self.assertEqual(handoff.validate(self.pins, self.get), self.artifact)
        for record, key, value in [
            (self.pins, "version", "0.180.0-wmemz.2"), (self.pins, "version", "1.2.3-alpha.1"),
            (self.pins, "candidate", self.pins["signer"]), (self.run_info, "id", 10),
            (self.run_info, "actor", dict(id=0)), (self.run_info, "event", "pull_request"),
            (self.run_info, "head_branch", "main"), (self.run_info, "run_attempt", 2),
            (self.run_info, "conclusion", "failure"), (self.run_info["repository"], "id", 0),
            (self.jobs[1], "conclusion", "skipped"), (self.jobs[2]["steps"][0], "conclusion", "skipped"),
            (self.request, "mode", "audit"), (self.request, "head", "a"*39),
            (self.request, "team", "OTHERT1234"), (self.request, "leaf_sha256", "b"*64),
            (self.request, "zip_sha256", self.pins["zip"]), (self.request, "artifact", 2),
            (self.request, "binary_sha256", self.pins["binary"]), (self.artifact, "expired", True),
            (self.artifact, "digest", ""), (self.artifact, "name", "codex-arm64-" + self.pins["candidate"]),
            (self.artifact["workflow_run"], "head_sha", self.pins["candidate"]),
        ]:
            with self.subTest(key=key), patch.dict(record, {key: value}), self.assertRaises(ValueError):
                handoff.validate(self.pins, self.get)

    def test_environment_identity(self):
        self.request.update(team="environment", leaf_sha256="environment")
        p = self.pins
        step = self.jobs[2]["steps"][0]
        step["name"] = f"Verify Developer ID {p['team']} leaf {p['leaf_sha256']} binary {p['binary']}"
        self.assertEqual(handoff.validate(p, self.get), self.artifact)
        for key in ("team", "leaf_sha256", "binary"):
            with patch.dict(step, name=step["name"].replace(p[key], "other")), self.assertRaises(ValueError):
                handoff.validate(p, self.get)

    def test_separate_clean_host(self):
        p = self.pins
        p.update(run=52512461309, artifact=18140123247, regression_attempt=1, regression_job=7,
                 signer="e1954d907750d1f5fa2623a158ba5d9026376f2e", version="0.180.0-wmemz.3",
                 candidate="1d7582504c5f81af3614dc2552235045be88866a",
                 zip="781f903819f271baffe45b2dabc05b3e4136fb503f3139ddafbcedbb8e41bfe9")
        self.request.update(head=p["candidate"], version=p["version"], team="environment",
                            leaf_sha256="environment")
        self.run_info.update(id=p["run"], head_sha=p["signer"], conclusion="failure")
        for j, job_id in zip(self.jobs, [162461371025, 162461483089, 162463020625]):
            j.update(id=job_id, run_id=p["run"], head_sha=p["signer"])
        old = self.jobs[-1]
        old.update(conclusion="cancelled", steps=[], runner_name="")
        self.artifact.update(id=p["artifact"], name="signed-arm64-" + p["candidate"],
                             digest="sha256:" + p["zip"])
        self.artifact["workflow_run"].update(id=p["run"], head_sha=p["signer"])
        clean = dict(self.run_info, id=52515505783, workflow_id=472905766,
                     path=".github/workflows/verify-staged-arm64.yml", conclusion="success",
                     head_sha="08c03f0c97a5117279ec30761f0786f160c62f1e")
        names = [f"Verify Developer ID {p['team']} leaf {p['leaf_sha256']} binary {p['binary']}",
                 "Exercise the signed CLI without signing credentials"]
        job = dict(old, id=7, run_id=clean["id"], head_sha=clean["head_sha"], runner_name="mac",
                   steps=[dict(name=n, conclusion="success") for n in names], conclusion="success")
        self.responses.update({
            "actions/runs/52512461309/attempts/1": self.run_info,
            "actions/runs/52512461309/attempts/1/jobs": dict(total_count=3, jobs=self.jobs),
            "actions/runs/52515505783/attempts/1": clean,
            "actions/runs/52515505783/attempts/1/jobs": dict(total_count=1, jobs=[job]),
            "git/ref/heads/patched/rust-v" + p["version"]: dict(object=dict(sha=p["candidate"])),
            "actions/artifacts/18140123247": self.artifact,
        })
        self.assertEqual(handoff.validate(p, self.get), self.artifact)
        for record, key, value in [
            (self.jobs[1], "conclusion", "failure"), (old, "runner_name", "mac"),
            (old, "steps", [dict(conclusion="failure")]), (old, "conclusion", "skipped"),
            (clean, "head_sha", p["signer"]), (clean, "conclusion", "failure"),
            (job, "conclusion", "skipped"), (job, "steps", []),
            (job["steps"][1], "conclusion", "skipped"), (job["steps"][0], "name", "wrong"),
            (job["steps"][1], "name", "wrong"), (p, "regression_job", 8),
        ]:
            with self.subTest(key=key), patch.dict(record, {key: value}), self.assertRaises(ValueError):
                handoff.validate(p, self.get)

    def test_local_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "test.zip"
            name = "codex-aarch64-apple-darwin"
            for case in ("good", "architecture", "mode", "checksum", "binary", "zip"):
                with self.subTest(case=case):
                    data = struct.pack("<IIII", 0xfeedfacf, 7 if case == "architecture" else 0x0100000c, 0, 2)
                    sha = hashlib.sha256(data).hexdigest() if case != "binary" else "a"*64
                    with zipfile.ZipFile(archive, "w") as z:
                        item = zipfile.ZipInfo(name)
                        item.external_attr = (0o100644 if case == "mode" else 0o100755) << 16
                        z.writestr(item, data)
                        z.writestr(name + ".sha256", "bad" if case == "checksum" else f"{sha}  {name}\n")
                    digest = hashlib.sha256(archive.read_bytes()).hexdigest() if case != "zip" else "b"*64
                    args = (archive, dict(size_in_bytes=archive.stat().st_size), dict(zip=digest, binary=sha))
                    if case == "good":
                        handoff.verify_archive(*args)
                    else:
                        with self.assertRaises(ValueError):
                            handoff.verify_archive(*args)


if __name__ == "__main__":
    unittest.main(verbosity=2)
