"""Read-only preflight for a future signed release. No private signing inputs or write API."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import zipfile

REPO = "WindowsMEMZ/codex"
REPO_ID = 1513835207
SIGNING = "release-helper/signing"


def api(endpoint):
    return json.loads(subprocess.check_output(
        ["gh", "api", f"repos/{REPO}/{endpoint}"], stderr=subprocess.DEVNULL, timeout=45))


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def verify_separate_regression(pins, get, original):
    """One staged artifact whose first arm64 job never acquired a runner."""
    check(pins["run"] == 52512461309 and pins["artifact"] == 18140123247
          and pins["signer"] == "e1954d907750d1f5fa2623a158ba5d9026376f2e"
          and pins["candidate"] == "1d7582504c5f81af3614dc2552235045be88866a"
          and pins["zip"] == "781f903819f271baffe45b2dabc05b3e4136fb503f3139ddafbcedbb8e41bfe9"
          and pins["version"] == "0.180.0-wmemz.3", "staging pins")
    check({j["name"]: j["id"] for j in original} == {
        "inspect": 162461371025, "sign": 162461483089, "regression": 162463020625},
        "original jobs")
    missing, = [j for j in original if j["name"] == "regression"]
    check(missing["conclusion"] == "cancelled" and not missing["runner_name"]
          and not missing["steps"], "original regression must have had no runner")
    revision = "08c03f0c97a5117279ec30761f0786f160c62f1e"
    attempt = pins["regression_attempt"]
    check(type(attempt) is int and 1 <= attempt <= 7, "regression attempt")
    for n in range(1, attempt + 1):
        path = f"actions/runs/52515505783/attempts/{n}"
        run = get(path)
        check(run["id"] == 52515505783 and run["run_attempt"] == n
              and run["workflow_id"] == 472905766 and run["event"] == "push"
              and run["path"] == ".github/workflows/verify-staged-arm64.yml"
              and run["head_sha"] == revision and run["head_branch"] == SIGNING
              and run["actor"]["id"] == run["triggering_actor"]["id"] == 45706356
              and run["status"] == "completed", "clean host provenance")
        for field in ("repository", "head_repository"):
            check(run[field]["full_name"] == REPO and run[field]["id"] == REPO_ID,
                  "clean host repo")
        jobs = get(path + "/jobs")
        check(jobs["total_count"] == len(jobs["jobs"]) == 1, "one clean job")
        job, = jobs["jobs"]
        check(job["run_attempt"] == n and job["head_sha"] == revision
              and job["name"] == "regression" and job["run_id"] == run["id"],
              "clean job source")
        if n < attempt:
            check(run["conclusion"] == "failure" and job["conclusion"] == "cancelled"
                  and not job["steps"] and not job["runner_name"], "earlier runner")
            continue
        check(run["conclusion"] == job["conclusion"] == "success"
              and job["id"] == pins["regression_job"] and job["runner_name"]
              and all(s["conclusion"] == "success" for s in job["steps"])
              and any(s["name"] == "Exercise the signed CLI without signing credentials"
                      for s in job["steps"]), "actual CLI regression")
        return job


def validate(pins, get):
    # The tag points to the CLI source, not the signing workflow's head commit.
    for key, length in (("candidate", 40), ("signer", 40), ("zip", 64), ("binary", 64)):
        check(re.fullmatch("[a-f0-9]{%d}" % length, pins[key]), "invalid " + key)
    for key in ("run", "artifact"):
        check(type(pins[key]) is int and pins[key] > 0, "invalid " + key)
    check(pins["candidate"] != pins["signer"], "source and signer must be independent")
    check(re.fullmatch("[A-Z0-9]{10}", pins["team"]), "invalid Team ID")
    check(re.fullmatch("[a-f0-9]{64}", pins["leaf_sha256"]), "invalid leaf fingerprint")
    check(re.fullmatch(r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}(?:-wmemz\.[1-9]\d*)?",
                       pins["version"], re.ASCII), "invalid version")
    check(pins["version"] not in {"0.180.0", "0.180.0-wmemz.1", "0.180.0-wmemz.2"},
          "legacy release")
    run_id = pins["run"]
    attempt = f"actions/runs/{run_id}/attempts/1"
    separate = run_id == 52512461309
    run = get(attempt)
    check(run["id"] == run_id and run["run_attempt"] == 1 and run["workflow_id"] == 472734900
          and run["actor"]["id"] == run["triggering_actor"]["id"] == 45706356
          and run["head_branch"] == SIGNING and run["head_sha"] == pins["signer"]
          and run["path"] == ".github/workflows/developer-id-signing.yml"
          and run["event"] == "push" and run["status"] == "completed"
          and run["conclusion"] == ("failure" if separate else "success"), "signing workflow")
    for field in ("repository", "head_repository"):
        check(run[field]["full_name"] == REPO and run[field]["id"] == REPO_ID, "signing repo")
    jobs = get(attempt + "/jobs")
    check(jobs["total_count"] == len(jobs["jobs"]) == 3
          and {j["name"] for j in jobs["jobs"]} == {"inspect", "sign", "regression"}
          and all(j["run_id"] == run_id and j["run_attempt"] == 1
                  and j["head_sha"] == pins["signer"] for j in jobs["jobs"]), "signer jobs")
    verified = jobs["jobs"]
    if separate:
        regression = verify_separate_regression(pins, get, verified)
        verified = [j for j in verified if j["name"] != "regression"]
    else:
        regression, = [j for j in verified if j["name"] == "regression"]
    check(all(j["conclusion"] == "success" for j in verified), "skipped or failed job")
    check(all(j["run_id"] == run_id and j["run_attempt"] == 1 and j["head_sha"] == pins["signer"]
              and j["steps"] and all(s["conclusion"] == "success" for s in j["steps"])
              for j in verified), "job steps")
    body = get("contents/.github/signing/request.json?ref=" + pins["signer"])
    request = json.loads(base64.b64decode(body["content"]))
    check(request["mode"] == "sign" and request["head"] == pins["candidate"]
          and (request["team"], request["leaf_sha256"]) in (
              ("environment", "environment"), (pins["team"], pins["leaf_sha256"]))
          and request["version"] == pins["version"], "signing request")
    # GitHub expands this clean-host step title from the isolated signer's
    # public outputs. Require the exact identity, leaf and binary it verified.
    if separate or request["team"] == "environment":
        expected = f"Verify Developer ID {pins['team']} leaf {pins['leaf_sha256']} binary {pins['binary']}"
        check(any(step["name"] == expected for step in regression["steps"]), "verified public identity")
    check(request["binary_sha256"] != pins["binary"] and request["zip_sha256"] != pins["zip"]
          and request["artifact"] != pins["artifact"], "unsigned pins")
    source = get("git/ref/heads/patched/rust-v" + pins["version"])
    check(source["object"]["sha"] == pins["candidate"], "source branch changed")
    artifact = get("actions/artifacts/" + str(pins["artifact"]))
    origin = artifact["workflow_run"]
    check(artifact["id"] == pins["artifact"] and not artifact["expired"]
          and run["run_started_at"] <= artifact["created_at"] <= run["updated_at"]
          and artifact["name"] == "signed-arm64-" + pins["candidate"]
          and origin["id"] == run_id and origin["head_sha"] == pins["signer"]
          and origin["head_branch"] == SIGNING
          and origin["repository_id"] == origin["head_repository_id"] == REPO_ID
          and artifact["digest"] == "sha256:" + pins["zip"], "signed artifact")
    return artifact


def verify_archive(archive, artifact, pins):
    check(768 * 1024 * 1024 >= archive.stat().st_size == artifact["size_in_bytes"], "archive size")
    with archive.open("rb") as data:
        check(hashlib.file_digest(data, "sha256").hexdigest() == pins["zip"], "archive digest")
    binary = "codex-aarch64-apple-darwin"
    with zipfile.ZipFile(archive) as z:
        check(sorted(z.namelist()) == [binary, binary + ".sha256"], "archive members")
        for member in z.infolist():
            check(stat.S_IFMT(member.external_attr >> 16) in (0, stat.S_IFREG)
                  and not member.flag_bits & 1, "member type")
            check(0 < member.file_size <= (768 * 1024 * 1024 if member.filename == binary else 160),
                  "member size")
        check(z.getinfo(binary).external_attr >> 16 & 0o100, "missing executable bit")
        with z.open(binary) as stream:
            header = stream.read(16)
            magic, cpu, _, kind = struct.unpack("<IIII", header)
            check((magic, cpu, kind) == (0xfeedfacf, 0x0100000c, 2), "Mach-O architecture")
            result = hashlib.sha256(header)
            while data := stream.read(1024 * 1024):
                result.update(data)
            check(result.hexdigest() == pins["binary"], "binary hash")
        check(z.read(binary + ".sha256") == f"{pins['binary']}  {binary}\n".encode(), "checksum")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pins", type=Path)
    parser.add_argument("archive", type=Path, help="Original signed Actions ZIP, without repacking")
    args = parser.parse_args()
    pins = json.loads(args.pins.read_text())
    artifact = validate(pins, api)
    verify_archive(args.archive, artifact, pins)
    print("Signed handoff verified. No repository changes were made.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, struct.error, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        sys.exit("Rejected signed handoff: " + str(error))
