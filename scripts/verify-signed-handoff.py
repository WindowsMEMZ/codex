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
    run = get(attempt)
    check(run["id"] == run_id and run["run_attempt"] == 1 and run["workflow_id"] == 472734900
          and run["actor"]["id"] == run["triggering_actor"]["id"] == 45706356
          and run["head_branch"] == SIGNING and run["head_sha"] == pins["signer"]
          and run["path"] == ".github/workflows/developer-id-signing.yml"
          and run["event"] == "push" and run["status"] == "completed"
          and run["conclusion"] == "success", "signing workflow")
    for field in ("repository", "head_repository"):
        check(run[field]["full_name"] == REPO and run[field]["id"] == REPO_ID, "signing repo")
    jobs = get(attempt + "/jobs")
    check(jobs["total_count"] == len(jobs["jobs"]) == 3
          and {j["name"] for j in jobs["jobs"]} == {"inspect", "sign", "regression"}
          and all(j["conclusion"] == "success" for j in jobs["jobs"]), "skipped or failed job")
    check(all(j["run_id"] == run_id and j["run_attempt"] == 1 and j["head_sha"] == pins["signer"]
              and j["steps"] and all(s["conclusion"] == "success" for s in j["steps"])
              for j in jobs["jobs"]), "job steps")
    body = get("contents/.github/signing/request.json?ref=" + pins["signer"])
    request = json.loads(base64.b64decode(body["content"]))
    check(request["mode"] == "sign" and request["head"] == pins["candidate"]
          and (request["team"], request["leaf_sha256"]) in (
              ("environment", "environment"), (pins["team"], pins["leaf_sha256"]))
          and request["version"] == pins["version"], "signing request")
    # GitHub expands this clean-host step title from the isolated signer's
    # public outputs. Require the exact identity, leaf and binary it verified.
    if request["team"] == "environment":
        expected = f"Verify Developer ID {pins['team']} leaf {pins['leaf_sha256']} binary {pins['binary']}"
        regression, = [j for j in jobs["jobs"] if j["name"] == "regression"]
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
