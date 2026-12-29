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
   Pin the SHA-256 of the entire input `SHA256SUMS` in `sums_sha256`.
   Check the original release archive, all 42 paths and the hashes of
   third-party files against the independently reviewed
   `.github/signing/inventory.py`. Update both copies of the upstream
   inventory, the build workflow pin and the hashes in this workflow.
   Inspect in audit mode with both identity fields null and the literal
   `false &&` lock. Before switching to sign mode, require a successful
   audit and pin both public identity fields. Use Team `B57D8PP775` and
   the exact approved leaf fingerprint in the guard. A renewal requires
   a new review. Run the offline fixtures with the helper files alongside
   the manifest.

   ```sh
   (cd .github/signing && python3 -I -B test_guard.py)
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
4. Restore the audit lock as soon as staging completes. Independently pin
   `verify-staged-arm64.yml` to the signing SHA and signed artifact. It runs
   separately on a clean Apple Silicon runner without a signing environment.
   Verify all hashes and signatures before running anything. Require both
   helper tests, including an external V8 request from the real CLI with
   in-process fallback disabled, and all previous PTY tests. Never retry
   signing to recover a runner capacity failure. Retry the independent
   regression workflow only for a cancellation with no runner and no steps.
5. Record the signed artifact under `signed-arm64-<candidate>`. The read-only
   preflight uses the `pins` object in the publication workflow, including
   the original signer and regression commit, run and job IDs, individual
   signed executable hashes, the new `SHA256SUMS` digest and the exact ZIP
   digest. Refresh the embedded copies of the verifier and inventory.
   The original single-binary handoff script only applies to .3.

   ```sh
   python3 -I -B scripts/verify-signed-package.py pins.json codex-aarch64-apple-darwin.zip
   ```

6. Use the separate `release-helper/arm64`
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
Refresh the request hash. Keep the source SHA and all input digests in
the audit record. Never sign twice to retry a downstream job. The original
signing workflow commit and the exact signed artifact ID stay pinned in
the publication workflow even after re-locking. Restore verification-only
mode with read permissions on the publication branch after release.

## Runtime inventory

The CLI, Code Mode host, executor and voice host are compiled together from
the candidate revision. Only the V8 host receives the upstream JIT entitlements.
Only the voice host receives the upstream audio-input entitlement. Its 25 pinned
private dynamic libraries and plugins must carry the same Team ID for library
validation. Keep source inventory and license files, refresh library hashes,
the voice manifest and `SHA256SUMS`. Do not re-sign ripgrep. Inspect the
entitlements as raw property lists with `codesign -d --entitlements :-`.
Never execute candidate code in a job that can receive signing secrets.

For `0.180.0-wmemz.4` use candidate `c1f7098cf11f226186705d1f04d70ad482ff5003`,
[signing run 52542839631](https://github.com/WindowsMEMZ/codex/actions/runs/52542839631),
artifact `18153133240`, signer `35eda7604278ee5f93f0eb2ca378f57ecb655434`.
Neither helper branch should be merged into the product.
