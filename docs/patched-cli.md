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
| iTerm2 scrollback | `035d893d7d`, `14fb16cead` | Send local preview pixels as one bounded inline PNG per history row. |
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

## iTerm2 inline images

Native iTerm2 uses [OSC 1337](https://iterm2.com/documentation-images.html)
automatically on a direct terminal. For a compatible custom terminal reporting
`TERM_PROGRAM=Apple_Terminal`, opt in for that launch only.

```sh
CODEX_ITERM2_IMAGES=1 codex --no-alt-screen
```

To keep this enabled, export `CODEX_ITERM2_IMAGES=1` only in the compatible
terminal profile. No terminal identity changes or query replies are required.
Set it to `0` to disable OSC 1337. Ordinary Apple Terminal keeps the truecolor
thumbnail or text fallback. Multiplexers do not receive this protocol.
Only decoded, bounded local previews enter the PNG encoder. The reserved
grid is at most 48 columns by 12 rows. Each strip restores the cursor,
so transcript replay can retain a clipped tail without covering the composer.
Use `/raw on` for text and `/raw off` to restore previews.

The PTY checks inspect bytes, PNG geometry and replay. They cannot establish
how a particular custom macOS emulator draws pixels or retains scrollback.

## Update and verify

The next upstream release starts from `previous=rust-v0.180.0-wmemz.1`
on the fork. This hotfix descends directly from `6172a36141` and keeps the
embedded CLI version at 0.180.0. Use the normal upstream tag for the next
stable. Keep the old tag and published assets immutable.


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
   for term in foot xterm-kitty xterm; do
     python3 ../scripts/test-patched-cli.py target/debug/codex --term "$term" || exit 1
   done
   for display in iterm custom custom-ansi apple ansi; do
     python3 ../scripts/test-patched-cli.py target/debug/codex --preview "$display" || exit 1
   done
   target/debug/codex --no-alt-screen
   ```

   The PTY test uses a loopback provider and a disposable workspace. It requires a Unix host
   that supports the stock CLI sandbox. It does not log in or contact a model.
   The Sixel path also paints a cell thumbnail so Foot can retain it after clearing pixels.

   Check a local PNG in Foot and Kitty, scroll it into history and resize. Compare with `/raw`
   and a text-only terminal. Inspect mock Responses requests after same-model changes, a model
   switch and a switch back. Interrupt after a marker tool completes and check the marker once,
   one original user input, a continued tool loop, and rejection of duplicate or stale wakes.

3. Push only `HEAD:refs/heads/patched/$tag` to the fork. Verify the native arm64
   build for the exact SHA. Download its original Actions artifact ZIP, verify
   its digest, executable bit, Mach-O architecture, and enclosed binary SHA-256.
   There is no Developer ID notarization.
4. Recheck the fork for tag and release conflicts, including drafts. Create a missing
   tag at the tested SHA, verify its peeled commit and create an unofficial draft.
   Use the pinned workflow on `release-helper/arm64` to publish the unchanged
   `codex-aarch64-apple-darwin.zip` and its `.zip.sha256` after verification.
   Recheck the public downloads before updating `WindowsMEMZ/homebrew-tap`.
   Use the ZIP hash for `Casks/codex.rb` and check the Apple Silicon installation
   and upgrade run. Never move a tag or replace a release asset.
