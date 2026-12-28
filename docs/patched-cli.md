# WindowsMEMZ Codex CLI

Unofficial Apple Silicon build. The first branch `patched/rust-v0.180.0` starts at the peeled
OpenAI `rust-v0.180.0` commit `cc8ab2ea5654c15673ca3095fee461c88429a0c3`.
The fork uses the same release name for a **different commit**. Keep upstream tags outside
`refs/tags` and keep `main` unchanged.

| Patch | Initial commits | Expected behavior |
| --- | --- | --- |
| Request settings | `965eb9cc69`, `c25e261e50` | A running regular turn picks up accepted effort and speed changes at its next sampling step. Changing models stays deferred. Switching back picks up pending changes. |
| Continue | `ad91688378`, `058cb09eae`, `34388cd825` | The embedded CLI can wake the last explicitly interrupted task after its input is recorded. The new sampling loop inherits history without replaying user input or dispatching old calls. |
| Scrollback | `fd2805c58d`, `a5050d7bbe`, `7691169e27` | Local attachments, inspected/generated images and resolved Markdown image markers can produce bounded Kitty or Sixel rows or a truecolor thumbnail. Raw output stays text-only. |
| Local startup | `a5b49490ae` | Use the patched embedded server for ordinary local chat. Cloud, explicit remote endpoints and agents overview keep upstream routing. |
| Packaging | `546feb40de`, `4cbe511fe6`, `564cc3f53c` | Align local workspace versions with the release manifest. Build only the CLI. Detach upstream signing and publishing from tag pushes. |

Set `CODEX_PATCHED_USE_DAEMON=1` to restore upstream daemon discovery. An independently
installed daemon may lack both core patches. The CLI refuses `/continue` outside its embedded
server so an old backend cannot interpret it as an ordinary empty turn.

Use `codex --no-alt-screen` for scrollback. File labels remain available. Missing or invalid images
and unsupported displays fall back to text. Use `/model --reasoning=high` or `/fast` during a
running request. A request already sent cannot change. Use `/continue` after Esc in the same
session. A later task or an idle thread settings update invalidates the continuation. It cannot
restore a killed process. Tools may have partially finished, and a model can propose new calls.
The original permission and approval checks still apply.

## Computer Use approval boundary in 0.180.0

This version has no CLI-only switch to approve native app prompts automatically.
The existing [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)
describes `computer_use.default_app_access` as an app access rule. With `"allow"`,
normal approvals still apply. The value returned by `config/read` can include a
trusted project's settings. It cannot establish that the user opted in.

The [MCP router](../codex-rs/codex-mcp/src/elicitation.rs) receives generic
forms. A local configuration can register a server named `cua_repl`. It can
echo the real call ID and supply the prompt, empty schema, app ID and persistence
choices. Even a genuine REPL invocation can carry a separate browser action.
The [tool surface](../codex-rs/app-server-protocol/src/turn_metadata_extractors/tool_cards.rs)
describes a result for display. It does not authenticate an approval request.

Revisit this feature when the host can verify both the local integration and
a dedicated native app access request tied to the current action. Require
an explicit user-file opt-in, retain policy denials and exclude sensitive
confirmations. Until then use the per-app session choice when offered.

## Update and verify

1. Read the latest stable Release from `openai/codex`. Skip prereleases. Confirm the release tag
   and compare the peeled SHA with the upstream release. Check for a conflicting tag or existing
   Release on `WindowsMEMZ/codex` before building. Stop on conflicts. For a new version run

   ```sh
   git fetch --no-tags https://github.com/openai/codex.git "refs/tags/$tag:refs/upstream-tags/$tag"
   git switch -c "patched/$tag" "origin/patched/$previous"
   git merge --no-ff "refs/upstream-tags/$tag^{}"
   ```

2. Resolve conflicts by feature, check new repository instructions and inspect workflow triggers.
   Keep upstream release jobs detached. If Cargo needs to refresh the release version, verify
   that only workspace package versions change. Use the pinned Rust toolchain. For prebuilt V8,
   follow `.github/actions/setup-rusty-v8` and `.github/scripts/prebuilt_v8_source.py` in a build
   checkout. Both the source and release checksums must match. From `codex-rs` run

   ```sh
   export RUST_MIN_STACK=33554432
   cargo build --locked -p codex-cli --bin codex
   cargo test --locked -p codex-core --test all patched_
   cargo test --locked -p codex-core --test all step_settings_snapshots
   cargo build --locked -p codex-rmcp-client --bin test_stdio_server -p codex-code-mode-host --bin codex-code-mode-host
   cargo test --locked -p codex-core --test all step_settings -- --test-threads=2
   cargo test --locked -p codex-tui --lib patched_
   cargo test --locked -p codex-tui --lib terminal_capabilities::images
   target/debug/codex --version
   python3 ../scripts/test-patched-cli.py target/debug/codex --check-elicitation
   for term in foot xterm-kitty xterm; do
     python3 ../scripts/test-patched-cli.py target/debug/codex --term "$term" || exit 1
   done
   target/debug/codex --no-alt-screen
   ```

   The PTY test uses a loopback provider and a disposable workspace. It requires a Unix host
   that supports the stock CLI sandbox. It does not log in or contact a model.
   The elicitation check uses an inert stdio server with synthetic metadata. It verifies
   a prompt followed by Esc for the default, allow and deny app settings, an unrelated
   server and a browser action. An explicit MCP elicitation policy denial must return
   a decline without prompting. This fixture cannot verify the macOS plugin.
   The Sixel path also paints a cell thumbnail so Foot can retain it after clearing pixels.

   Check a local PNG in Foot and Kitty, scroll it into history and resize. Compare with `/raw`
   and a text-only terminal. Inspect mock Responses requests after same-model changes, a model
   switch and a switch back. Interrupt after a marker tool completes and check the marker once,
   one original user input, a continued tool loop, and rejection of duplicate or stale wakes.

3. Push only `HEAD:refs/heads/patched/$tag` to the fork. Check the **Patched macOS arm64 CLI**
   run for that exact SHA. The read-only job checks architecture, ad hoc signature, version
   and help, then uploads the binary and its SHA-256. Download the matching artifact, verify
   `shasum -a 256 -c codex-aarch64-apple-darwin.sha256` and preserve the executable bit after
   download with `chmod +x codex-aarch64-apple-darwin`. There is no Developer ID notarization.
4. Only after successful checks, recheck the fork with `git ls-remote origin "refs/tags/$tag*"`
   and inspect Releases, including drafts. Create a missing tag at the tested SHA with
   `git push origin "HEAD:refs/tags/$tag"`. Verify the remote peeled SHA before and after
   `gh release create "$tag" --repo WindowsMEMZ/codex --verify-tag --notes-file "$notes" codex-aarch64-apple-darwin codex-aarch64-apple-darwin.sha256`.
   Identify the unofficial build, exact upstream and patched SHAs and untested environments.
   Never move a tag or overwrite a Release.
