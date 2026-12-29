# Developer ID signing for the Apple Silicon CLI

Use only `WindowsMEMZ/codex`, branch `refs/heads/release-helper/signing`.
The initial commit is locked for audit. The deployment environment
`developer-id-signing` must allow this exact branch only, with no tags.
Restrict writes to trusted maintainers, prevent deletion and force pushes,
and review all workflows on the branch. Keep both secrets
`DEVELOPER_ID_P12_BASE64` (single-line Base64) and
`DEVELOPER_ID_P12_PASSWORD` exclusively in this Environment. Never log
them or put them in source, repository secrets, build jobs, caches or artifacts.

## Preparing a release

1. Follow the CLI maintenance guide on the candidate branch. Review the source,
   native build workflow and regression results. Check for tag and draft conflicts.
   The ordinary macOS build executes candidate code without the signing environment.
2. Review `.github/signing/request.json` against the precise source SHA,
   version, native run, attempt, job, artifact ID, original ZIP and binary SHA-256.
   For this owner's Environment set both `team` and `leaf_sha256` to
   `environment`. The isolated job requires exactly one valid Developer ID
   Application identity from that Environment's P12. It passes only the public
   team and fingerprint to both verification steps. To pre-pin an identity
   instead, supply its Team ID and lowercase leaf SHA-256 together. Check the helper's pinned hashes and regression
   script versions. Test without keys first.

   ```sh
   (cd .github/signing && python3 -I -B test_guard.py)
   python3 -I -B scripts/test-signed-handoff.py
   ```

3. Only after review, set mode to `sign` and unlock the workflow for the
   approved candidate. Require a protected signing ref. On the first push attempt, Ubuntu checks provenance
   and archive integrity. A separate Intel Mac repeats the checks, tests
   temporary keychain cleanup with invalid input, and verifies the arm64
   ad hoc signature before the signing step can receive credentials. Only the isolated signing step receives
   the P12 and password. It imports into a temporary keychain, signs without
   executing the CLI, then deletes the keychain and restores the search list.
   Check `com.windowsmemz.codex`, Developer ID, Team ID, the designated
   requirement, hardened runtime, trusted timestamp and signature. A fresh
   Apple Silicon runner without the environment must verify and run the staged signed ZIP.
   Skipped or failed signing or regression jobs block publication.
4. Record the signed artifact under `signed-arm64-<candidate>`. The
   read-only preflight takes a reviewed JSON object with keys `candidate`,
   `signer` (signing workflow SHA), `version`, `run`, `artifact`, `team`,
   `leaf_sha256`, `zip` and `binary`. Use signed SHA-256 values and numeric IDs.

   ```sh
   python3 -I -B scripts/verify-signed-handoff.py pins.json codex-aarch64-apple-darwin.zip
   ```

5. Use the separate `release-helper/arm64`
   workflow with the same signed provenance checks and the existing
   immutable tag, draft, Mach-O and asset checks. Tag the tested CLI source.
   Upload the signed ZIP byte for byte and its checksum. Verify public assets
   and Latest before updating the Tap. Require an actual macOS upgrade, binary
   digest, signature identity and all CLI regressions. Re-lock signing after use.

Stable code identity can help Keychain recognize updates. Existing access rules
and first-use prompts remain under macOS control. This procedure does not
notarize the binary, grant Keychain access or change Gatekeeper settings.


## Closing the signing window

After the signed artifact is staged, restore both the literal `false &&`
in the signing condition and `"mode": "audit"` with null identity fields.
Refresh the request hash. Keep the source SHA and both input digests in
the audit record. Never sign twice to retry a downstream job. The original
signing workflow commit and the exact signed artifact ID stay pinned in
the publication workflow even after re-locking. Restore verification-only
mode with read permissions on the publication branch after release.

For `0.180.0-wmemz.3` the signing commit is
`e1954d907750d1f5fa2623a158ba5d9026376f2e`, run
[52512461309](https://github.com/WindowsMEMZ/codex/actions/runs/52512461309),
artifact `18140123247`. Use the signed CLI source branch as the next patch
baseline. Do not merge either helper into the product.

The original arm64 regression job could not acquire a runner. The GitHub
job retry skipped regression, so it provides no test evidence. The separate
[arm64 checks](https://github.com/WindowsMEMZ/codex/actions/runs/52515505783/attempts/2)
on the same signed artifact succeeded with no signing environment. For this
handoff alone, include `regression_attempt` 2 and `regression_job` 162480126379.
The verifier checks both workflow commits, the exact staging jobs, previous
unassigned jobs with no steps, the independent job with successful verification
and CLI steps, and the published artifact hashes. Future runs use the ordinary
three successful jobs by default.
