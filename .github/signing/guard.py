"""Trusted macOS runner only. Input ZIP members are data, never scripts or paths."""
import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shlex
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile

REPO = "WindowsMEMZ/codex"
REPO_ID = 1513835207
REF = "refs/heads/release-helper/signing"
BUILD = ".github/workflows/patched-macos.yml"
BUILD_SHA = "c2c9b87c067561cf96e7cba096ad7b550a725012a02ea80f4358bacf847b3521"
IDENTIFIER = "com.windowsmemz.codex"
BINARY = "codex-aarch64-apple-darwin"
MAX = 768 * 1024 * 1024
SEC = "/usr/bin/security"
CODESIGN = "/usr/bin/codesign"


class Rejected(Exception):
    pass


def require(value, reason):
    if not value:
        raise Rejected(reason)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def valid_request(p):
    require(set(p) == {"mode", "head", "version", "run", "attempt", "job", "artifact",
                       "zip_sha256", "binary_sha256", "team", "leaf_sha256"}, "request fields")
    require(p["mode"] in ("audit", "sign"), "mode")
    require(re.fullmatch(r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}(?:-wmemz\.[1-9]\d*)?",
                         p["version"], re.ASCII) and len(p["version"]) < 64, "stable version")
    require(re.fullmatch("[a-f0-9]{40}", p["head"]), "commit")
    for field in ("run", "attempt", "job", "artifact"):
        require(type(p[field]) is int and p[field] > 0, "build ID")
    for field in ("zip_sha256", "binary_sha256"):
        if p["mode"] == "audit" and field == "binary_sha256" and p[field] == "discover":
            continue
        require(re.fullmatch("[a-f0-9]{64}", p[field]), "digest")
    if p["mode"] == "audit":
        require(p["team"] is None and p["leaf_sha256"] is None, "audit identity")
    else:
        if p["team"] == "environment":
            require(p["leaf_sha256"] == "environment", "mixed identity sources")
        else:
            require(re.fullmatch("[A-Z0-9]{10}", p["team"] or ""), "Team ID")
            require(re.fullmatch("[a-f0-9]{64}", p["leaf_sha256"] or ""), "leaf fingerprint")
        require(p["version"] not in {"0.180.0", "0.180.0-wmemz.1", "0.180.0-wmemz.2"},
                "already released version")


def api(path):
    return json.loads(subprocess.check_output(
        ["gh", "api", f"repos/{REPO}/{path}"], stderr=subprocess.DEVNULL, timeout=45))


def validate_source(p, run, job, artifact, workflow):
    branch = "patched/rust-v" + p["version"]
    require(run["id"] == p["run"] and run["run_attempt"] == p["attempt"]
            and run["event"] == "push" and run["path"] == BUILD and run["workflow_id"] == 470431091
            and run["head_sha"] == p["head"] and run["head_branch"] == branch
            and run["status"] == "completed" and run["conclusion"] == "success", "native run")
    for key in ("repository", "head_repository"):
        require(run[key]["full_name"] == REPO and run[key]["id"] == REPO_ID, "source repo")
    require(hashlib.sha256(workflow).hexdigest() == BUILD_SHA, "native version check changed")
    passed = {s["name"] for s in job["steps"] if s["conclusion"] == "success"}
    require(job["id"] == p["job"] and job["conclusion"] == "success" and job["name"] == "build"
            and {"Compile and smoke test the CLI", "Check native runner"} <= passed, "native job")
    origin = artifact["workflow_run"]
    require(origin["id"] == p["run"] and origin["head_sha"] == p["head"]
            and origin["head_branch"] == branch
            and origin["head_repository_id"] == origin["repository_id"] == REPO_ID
            and artifact["name"] == "codex-arm64-" + p["head"]
            and artifact["id"] == p["artifact"] and not artifact["expired"]
            and run["run_started_at"] <= artifact["created_at"] <= run["updated_at"]
            and artifact["digest"] == "sha256:" + p["zip_sha256"], "native artifact")


def unpack(archive, folder, zip_hash, binary_hash):
    require(archive.stat().st_size <= MAX and digest(archive) == zip_hash, "ZIP checksum")
    exe = folder / BINARY
    with zipfile.ZipFile(archive) as src:
        require(sorted(src.namelist()) == [BINARY, BINARY + ".sha256"], "unexpected ZIP members")
        for info in src.infolist():
            mode = info.external_attr >> 16
            require(stat.S_IFMT(mode) in (0, stat.S_IFREG) and not info.flag_bits & 1, "ZIP type")
            require(0 < info.file_size <= (MAX if info.filename == BINARY else 160), "ZIP size")
        require(src.getinfo(BINARY).external_attr >> 16 & stat.S_IXUSR, "ZIP permissions")
        checksum = src.read(BINARY + ".sha256")
        if binary_hash == "discover":
            # An audit may derive this public pin from an already SHA-256 pinned
            # ZIP. A production request must independently pin both digests.
            binary_hash = checksum[:64].decode("ascii")
            require(re.fullmatch("[a-f0-9]{64}", binary_hash), "audit digest")
        require(checksum == f"{binary_hash}  {BINARY}\n".encode(), "checksum file")
        with src.open(BINARY) as source, exe.open("xb") as dest:
            shutil.copyfileobj(source, dest)
    require(digest(exe) == binary_hash, "executable checksum")
    with exe.open("rb") as stream:
        magic, cpu, _, kind = struct.unpack("<IIII", stream.read(16))
    require((magic, cpu, kind) == (0xfeedfacf, 0x0100000c, 2), "arm64 Mach-O executable")
    return exe


def fetch(artifact, folder, zip_hash, binary_hash):
    require(0 < artifact["size_in_bytes"] <= MAX, "artifact size")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / "input.zip"
        with path.open("xb") as out:
            subprocess.run(["gh", "api", f"repos/{REPO}/actions/artifacts/{artifact['id']}/zip"],
                           stdout=out, stderr=subprocess.DEVNULL, timeout=240, check=True)
        require(path.stat().st_size == artifact["size_in_bytes"], "download size")
        return unpack(path, folder, zip_hash, binary_hash)


def prepare(p, folder):
    attempt = f"actions/runs/{p['run']}/attempts/{p['attempt']}"
    run = api(attempt)
    job, = api(attempt + "/jobs")["jobs"]
    artifact = api(f"actions/artifacts/{p['artifact']}")
    workflow = base64.b64decode(api(f"contents/{BUILD}?ref={p['head']}")["content"])
    validate_source(p, run, job, artifact, workflow)
    require(api("git/ref/heads/" + run["head_branch"])["object"]["sha"] == p["head"], "branch changed")
    if p["mode"] == "sign":
        tag = "rust-v" + p["version"]
        require(not any(r["ref"] == "refs/tags/" + tag for r in api("git/matching-refs/tags/" + tag)),
                "existing release tag")
    folder.mkdir(mode=0o700)
    exe = fetch(artifact, folder, p["zip_sha256"], p["binary_sha256"])
    if sys.platform == "darwin":
        check_unsigned(exe)
    print("Verified native build", p["run"], p["attempt"], p["head"], p["version"], digest(exe))


def system(*args):
    # No inherited secrets, no shell, no diagnostics containing import arguments.
    result = subprocess.run(args, env={"HOME": os.environ["HOME"], "PATH": "/usr/bin:/bin",
                                      "LC_ALL": "C"}, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    if result.returncode and args[0] == CODESIGN:
        # Never forward the raw diagnostic, which can mention a personal identity.
        known = ("errSecInternalComponent", "errSecInteractionNotAllowed", "errSecAuthFailed",
                 "User interaction is not allowed", "unable to build chain", "no identity found",
                 "specified item could not be found", "not found in keychain", "ambiguous",
                 "timestamp service", "timestamp server", "timestamp could not be", "CSSMERR_TP",
                 "resource fork", "invalid or unsupported format", "unrecognized", "not executable",
                 "invalid signature", "not signed", "not valid", "satisfy", "codesign_allocate",
                 "permission denied", "invalid argument", "unsupported", "file format",
                 "network connection", "invalid entitlements", "not trusted", "unknown error")
        message = result.stdout.lower()
        matches = [label for label in known if label.lower().encode() in message]
        raise Rejected("codesign " + args[1] + " failed: " + ", ".join(matches or ["unclassified"]))
    require(result.returncode == 0, "macOS tool failed: " + Path(args[0]).name)
    return result.stdout.decode(errors="replace")


def check_unsigned(exe):
    require(system("/usr/bin/lipo", "-archs", exe).strip() == "arm64", "wrong architecture")
    system(CODESIGN, "--verify", "--strict", exe)
    details = system(CODESIGN, "-dv", "--verbose=4", exe)
    require("Signature=adhoc" in details and "Authority=" not in details, "not an ad hoc input")


def identity(listing, certs, p):
    # The owner chose the sole valid Developer ID Application in this Environment.
    # security uses SHA-1 selectors. Resolve the matching public SHA-256 as well.
    matches = re.findall(r'^\s*\d+\) ([0-9A-Fa-f]{40}) "([^"]+)"\s*$', listing, re.M)
    require(len(matches) == 1, "need one valid code signing identity")
    selector, name = matches[0]
    match = re.fullmatch(r"Developer ID Application: .+ \(([A-Z0-9]{10})\)", name)
    require(match, "certificate type or Team ID")
    team = match[1]
    pairs = re.findall(r"SHA-256 hash:\s*([A-Fa-f0-9]{64})\s+SHA-1 hash:\s*([A-Fa-f0-9]{40})", certs)
    leaves = [a.lower() for a, b in pairs if b.lower() == selector.lower()]
    require(len(leaves) == 1, "ambiguous certificate fingerprint")
    validate_public_identity(p, team, leaves[0])
    return selector, team, leaves[0]


def validate_public_identity(p, team, leaf):
    require(re.fullmatch("[A-Z0-9]{10}", team) and re.fullmatch("[a-f0-9]{64}", leaf),
            "invalid public identity")
    require((p["team"], p["leaf_sha256"]) in (("environment", "environment"), (team, leaf)),
            "identity mismatch")


def check_details(details, dr, team):
    require(f"Identifier={IDENTIFIER}" in details.splitlines()
            and f"TeamIdentifier={team}" in details.splitlines()
            and re.search(r"^Authority=Developer ID Application: .+ \(" + team + r"\)$", details, re.M)
            and re.search(r"^Timestamp=(?!none|not set|unavailable)\S", details, re.M | re.I)
            and re.search(r"flags=0x[0-9a-f]+\([^)]*\bruntime\b", details), "signature metadata")
    rule = next((v for v in dr.splitlines() if v.startswith("designated => ")), "")
    # Require the standard Developer ID designated requirement, including the Team ID.
    rule = re.sub(r"/\* exists \*/", "exists", rule)
    rule = rule.replace(f'"{team}"', team)
    clauses = rule.removeprefix("designated => ").split(" and ")
    require(len(clauses) == 5 and set(clauses) == {
        f'identifier "{IDENTIFIER}"', "anchor apple generic",
        "certificate 1[field.1.2.840.113635.100.6.2.6] exists",
        "certificate leaf[field.1.2.840.113635.100.6.1.13] exists",
        f"certificate leaf[subject.OU] = {team}"}, "designated requirement")


def verify_signature(exe, team, leaf_sha256):
    requirement = (f'identifier "{IDENTIFIER}" and anchor apple generic '
                   'and certificate 1[field.1.2.840.113635.100.6.2.6] exists '
                   'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists '
                   f'and certificate leaf[subject.OU] = "{team}"')
    system(CODESIGN, "--verify", "--strict", "-R=" + requirement, exe)
    # Recheck the exact public leaf embedded in the signed code, independently
    # of the keychain selector. This is also run on the clean regression host.
    with tempfile.TemporaryDirectory() as tmp:
        prefix = Path(tmp) / "chain"
        system(CODESIGN, "--display", "--extract-certificates=" + str(prefix), exe)
        require(digest(Path(tmp) / "chain0") == leaf_sha256, "signed leaf fingerprint")
    check_details(system(CODESIGN, "-dv", "--verbose=4", exe),
                  system(CODESIGN, "-d", "-r-", exe), team)


def import_and_sign(exe, p, encoded, password, parent):
    require(encoded and password, "missing signing secrets")
    raw = base64.b64decode("".join(encoded.split()), validate=True)
    require(0 < len(raw) < 48000, "invalid PKCS#12 size")
    old = shlex.split(system(SEC, "list-keychains", "-d", "user"))
    require(old, "empty initial keychain search list")
    with tempfile.TemporaryDirectory(dir=parent, prefix="isolated-") as private:
        p12 = Path(private) / "input.p12"
        kc = Path(private) / "isolated.keychain-db"
        lock = secrets.token_hex(32)
        try:
            system(SEC, "create-keychain", "-p", lock, kc)
            system(SEC, "set-keychain-settings", "-lut", "300", kc)
            system(SEC, "unlock-keychain", "-p", lock, kc)
            # codesign and the system trust service both resolve the identity.
            # Keep system intermediates available and restore the search list in finally.
            system(SEC, "list-keychains", "-d", "user", "-s", kc, *old)
            with p12.open("xb") as output:
                output.write(raw)
            try:
                system(SEC, "import", p12, "-k", kc, "-P", password, "-T", CODESIGN, "-f", "pkcs12")
            finally:
                p12.unlink(missing_ok=True)
            selector, team, leaf = identity(
                system(SEC, "find-identity", "-v", "-p", "codesigning", kc),
                system(SEC, "find-certificate", "-a", "-Z", kc), p)
            system(SEC, "set-key-partition-list", "-S", "apple-tool:,apple:,codesign:", "-s", "-k", lock, kc)
            require(digest(exe) == p["binary_sha256"], "input changed before signing")
            # Restore the Mach-O execution mode stripped by the data-only ZIP reader.
            exe.chmod(0o700)
            system(CODESIGN, "--force", "--keychain", kc, "--sign", selector,
                   "--identifier", IDENTIFIER, "--timestamp", "--options", "runtime", exe)
            return team, leaf
        finally:
            try:
                if kc.exists():
                    system(SEC, "delete-keychain", kc)
            finally:
                system(SEC, "list-keychains", "-d", "user", "-s", *old)


def emit(**fields):
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        for field, value in fields.items():
            print(f"{field}={value}", file=out)


def main():
    os.umask(0o077)
    action, = sys.argv[1:]
    p = json.loads(Path("request.json").read_text())
    valid_request(p)
    require(os.environ["GITHUB_REPOSITORY"] == REPO and os.environ["GITHUB_REF"] == REF
            and os.environ["GITHUB_ACTOR_ID"] == "45706356"
            and os.environ["GITHUB_TRIGGERING_ACTOR"] == "WindowsMEMZ"
            and os.environ["GITHUB_EVENT_NAME"] == "push", "runner context")
    role = os.environ["GITHUB_JOB"]
    allowed = {"inspect": ("prepare",), "sign": ("prepare", "sign", "verify"),
               "regression": ("regression",)}
    require(role in allowed and action in allowed[role], "job role")
    if role == "inspect":
        require(sys.platform == "linux" and platform.machine() == "x86_64", "inspection host")
    elif role == "sign":
        require(sys.platform == "darwin" and platform.machine() == "x86_64"
                and os.environ["GITHUB_REF_PROTECTED"] == "true"
                and os.environ["GITHUB_RUN_ATTEMPT"] == "1", "signer host")
    else:
        require(sys.platform == "darwin" and platform.machine() == "arm64", "regression host")
    if action in ("verify", "regression"):
        team, leaf = os.environ["SIGNING_TEAM"], os.environ["SIGNING_LEAF"]
        validate_public_identity(p, team, leaf)
    folder = Path("payload")
    exe = folder / BINARY
    if action == "prepare":
        prepare(p, folder)
        emit(mode=p["mode"], head=p["head"], version=p["version"])
    elif action == "sign":
        require(p["mode"] == "sign" and os.environ["GITHUB_REF_PROTECTED"] == "true", "signing disabled")
        encoded = os.environ.pop("DEVELOPER_ID_P12_BASE64", "")
        password = os.environ.pop("DEVELOPER_ID_P12_PASSWORD", "")
        require(digest(exe) == p["binary_sha256"] and not exe.is_symlink(), "changed input")
        check_unsigned(exe)
        team, leaf = import_and_sign(exe, p, encoded, password, Path.cwd())
        emit(team=team, leaf=leaf)
    elif action == "verify":
        require(p["mode"] == "sign", "signing disabled")
        verify_signature(exe, team, leaf)
        result = digest(exe)
        require(result != p["binary_sha256"], "unchanged signature")
        exe.chmod(0o755)
        (folder / (BINARY + ".sha256")).write_text(f"{result}  {BINARY}\n")
        print("Verified Developer ID, Team ID, designated requirement, runtime, timestamp and SHA256", result)
        emit(binary=result)
    elif action == "regression":
        require(p["mode"] == "sign", "signing disabled")
        signed = api("actions/artifacts/" + str(int(os.environ["SIGNED_ID"])))
        origin = signed["workflow_run"]
        sha = os.environ["GITHUB_SHA"]
        expected = os.environ["SIGNED_ZIP"].removeprefix("sha256:")
        binary = os.environ["SIGNED_BINARY"]
        require(re.fullmatch("[a-f0-9]{64}", binary) and re.fullmatch("[a-f0-9]{64}", expected),
                "missing signed digests")
        require(signed["id"] == int(os.environ["SIGNED_ID"])
                and origin["head_branch"] == REF.removeprefix("refs/heads/")
                and origin["id"] == int(os.environ["GITHUB_RUN_ID"]) and origin["head_sha"] == sha
                and origin["head_repository_id"] == origin["repository_id"] == REPO_ID
                and signed["name"] == "signed-arm64-" + p["head"]
                and signed["digest"] == "sha256:" + expected and not signed["expired"], "signed artifact")
        folder.mkdir(mode=0o700)
        exe = fetch(signed, folder, expected, binary)
        verify_signature(exe, team, leaf)
        exe.chmod(0o755)
        print("Developer ID Application, Team ID", team, "leaf SHA256", leaf)
        print("Signed artifact", signed["id"], "ZIP SHA256", expected, "binary SHA256", binary)
    else:
        raise Rejected("unknown action")


if __name__ == "__main__":
    def stop(*_):
        raise Rejected("cancelled")
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    try:
        main()
    except Rejected as error:
        sys.exit(str(error))
    except BaseException:
        sys.exit("Signing pipeline failed. Diagnostics suppressed to protect signing material.")
