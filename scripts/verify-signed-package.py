"""Verify immutable signing and execution records before publishing a runtime package."""
import base64
import hashlib
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile

REPO = "WindowsMEMZ/codex"
BRANCH = "release-helper/signing"


def check(value, why):
    if not value:
        raise ValueError(why)


def trusted_run(pins, get, signing, attempt):
    run_id = pins["run" if signing else "regression_run"]
    sha = pins["signer" if signing else "regression_head"]
    workflow = 472734900 if signing else 472905766
    file = "developer-id-signing.yml" if signing else "verify-staged-arm64.yml"
    path = f"actions/runs/{run_id}/attempts/{attempt}"
    run = get(path)
    check(run["id"] == run_id and run["run_attempt"] == attempt
          and run["head_branch"] == BRANCH and run["head_sha"] == sha
          and run["path"] == ".github/workflows/" + file and run["workflow_id"] == workflow
          and run["actor"]["id"] == run["triggering_actor"]["id"] == 45706356
          and run["event"] == "push" and run["status"] == "completed", "workflow origin")
    for key in ("repository", "head_repository"):
        check(run[key]["full_name"] == REPO and run[key]["id"] == 1513835207, "repository")
    jobs = get(path + "/jobs")
    names = ["inspect", "sign"] if signing else ["regression"]
    check(jobs["total_count"] == len(names) and sorted(j["name"] for j in jobs["jobs"]) == names,
          "job set")
    for job in jobs["jobs"]:
        check(job["run_id"] == run_id and job["run_attempt"] == attempt and job["head_sha"] == sha,
              "job origin")
        if not signing and attempt < pins["regression_attempt"]:
            check(run["conclusion"] == "failure" and job["conclusion"] == "cancelled"
                  and not job["steps"] and not job["runner_name"], "capacity retry only")
            continue
        check(run["conclusion"] == job["conclusion"] == "success" and job["runner_name"]
              and job["steps"] and all(s["conclusion"] == "success" for s in job["steps"]), "skipped or failed")
        steps = {s["name"] for s in job["steps"]}
        if job["name"] == "sign":
            check(job["id"] == pins["sign_job"] and "Sign using a disposable private keychain" in steps
                  and "Stage verified runtime package with its signed-file hashes" in steps, "signing job")
        if job["name"] == "regression":
            title = f"Verify Developer ID {pins['team']} leaf {pins['leaf_sha256']} binary {pins['binary']}"
            check(job["id"] == pins["regression_job"] and title in steps
                  and "Exercise the signed CLI without signing credentials" in steps, "runtime tests")
    return run


def validate(pins, get):
    for key in ("candidate","signer","regression_head"):
        check(re.fullmatch("[0-9a-f]{40}",pins[key]), "commit")
    for key in ("zip","binary","sums","leaf_sha256"):
        check(re.fullmatch("[0-9a-f]{64}",pins[key]), "digest")
    check(re.fullmatch(r"\d+\.\d+\.\d+(?:-wmemz\.[1-9]\d*)?",pins["version"],re.ASCII), "version")
    check(len({pins[k] for k in ("candidate","signer","regression_head")}) == 3, "distinct commits")
    run = trusted_run(pins, get, True, 1)
    check(1 <= pins["regression_attempt"] <= 7, "retry limit")
    for n in range(1, pins["regression_attempt"] + 1):
        trusted_run(pins, get, False, n)
    request = json.loads(base64.b64decode(get(
        "contents/.github/signing/request.json?ref=" + pins["signer"])["content"]))
    check(request["mode"] == "sign" and request["head"] == pins["candidate"]
          and request["version"] == pins["version"] and request["team"] == pins["team"]
          and request["leaf_sha256"] == pins["leaf_sha256"]
          and request["artifact"] != pins["artifact"] and request["binary_sha256"] != pins["binary"]
          and request["zip_sha256"] != pins["zip"] and request["sums_sha256"] != pins["sums"], "signing input")
    source = get("git/ref/heads/patched/rust-v" + pins["version"])
    check(source["object"]["sha"] == pins["candidate"], "source")
    a = get("actions/artifacts/" + str(pins["artifact"]))
    o = a["workflow_run"]
    check(a["id"] == pins["artifact"] and a["name"] == "signed-arm64-" + pins["candidate"]
          and run["run_started_at"] <= a["created_at"] <= run["updated_at"]
          and a["digest"] == "sha256:" + pins["zip"] and not a["expired"]
          and o["head_sha"] == pins["signer"] and o["head_branch"] == BRANCH and o["id"] == run["id"]
          and o["repository_id"] == o["head_repository_id"] == 1513835207, "signed artifact")
    return a


def verify_archive(archive, artifact, pins, rules):
    check(archive.stat().st_size == artifact["size_in_bytes"], "size")
    with tempfile.TemporaryDirectory() as tmp:
        files = rules["unpack_package"](archive, Path(tmp), pins["zip"], pins["candidate"], True,
                                        pins["sums"], pins["binary"])
        check(set(pins["helpers"]) == set(rules["PRODUCTS"]) - {rules["CLI"]}, "helper list")
        check(all(files[k] == v for k,v in pins["helpers"].items()), "signed helpers")
        print("Verified all packaged files",len(files),pins["sums"])


if __name__ == "__main__":
    pins = json.loads(Path(sys.argv[1]).read_text())
    def api(path):
        return json.loads(subprocess.check_output(["gh","api",f"repos/{REPO}/{path}"],stderr=subprocess.DEVNULL))
    artifact = validate(pins, api)
    if len(sys.argv) == 3:
        rules = runpy.run_path(str(Path(__file__).resolve().parents[1] / ".github/signing/inventory.py"))
        verify_archive(Path(sys.argv[2]), artifact, pins, rules)
    print("Verified GitHub provenance")
