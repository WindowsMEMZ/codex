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
| iTerm2 scrollback | `035d893d7d`, `14fb16cead`, `c152ec2d8b` | Send local preview pixels as one bounded inline PNG per history row. |
| Fork updates | `b7f8076d94`, `52a6cbf96a` | Use the public Tap for installed Casks and manual fork Releases elsewhere. |
| Local startup | `a5b49490ae` | Use the patched embedded server for ordinary local chat. Cloud, explicit remote endpoints and agents overview keep upstream routing. |
| Packaging | `546feb40de`, `4cbe511fe6`, `564cc3f53c` | Align local workspace versions with the release manifest. Use a separate native build. Detach upstream signing and publishing from tag pushes. |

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

## WindowsMEMZ CLI updates

To move from either earlier fork build, run these commands once. Those builds
still use the upstream updater.

```sh
brew update
brew upgrade --cask WindowsMEMZ/tap/codex
codex --version
```

Starting with `0.180.0-wmemz.2`, the installed CLI shows its revision in
`--version`, the terminal title card and update notices. The Cargo workspace,
app-server, model requests and daemon compatibility checks keep the upstream
base version.

* On a standard Apple Silicon installation under `/opt/homebrew`, Codex checks
  the real executable path, the `codex` link and Homebrew receipt. The receipt
  must match this version and `windowsmemz/tap`. A conflicting Caskroom
  installation cannot start an upgrade.
* The Tap check reads the public
  [Cask](https://github.com/WindowsMEMZ/homebrew-tap/blob/main/Casks/codex.rb)
  as bounded text. Only the exact `tui/src/fork_cask.template` layout with a
  stable version and a ZIP SHA-256 is accepted. No Ruby is evaluated during
  detection. Publishing a GitHub Release alone cannot advance this channel.
* Confirmation and `codex update` both recheck the public Tap independently
  of the cached notice. If the local Cask is older, `brew update` refreshes
  Homebrew first. This may refresh other configured taps. The local Cask
  must match before `brew upgrade --cask WindowsMEMZ/tap/codex` runs outside
  the project. The result must match the receipt and executable path.
* Manual installations use the public WindowsMEMZ/codex latest Release
  with its stable tag and uploaded Apple Silicon ZIP. Only instructions
  and links are offered. There is no official installer, npm or background
  server fallback. Explicit daemon management and desktop app updates
  remain separate.
* Startup checks respect `check_for_update_on_startup`. The Tap and manual
  caches live in `CODEX_HOME` as `windowsmemz-tap-version.json` and
  `windowsmemz-release-version.json`. The old `version.json` is ignored.
  Missing or expired entries refresh in the background for the next launch.
  Notices require valid data less than 20 hours old. A dismissal applies
  to that specific version's popup. Use `codex doctor` for a fresh diagnostic.
* Compare stable numeric triples first, then numeric `-wmemz.N` revisions.
  Plain stable is revision zero. No alpha, metadata suffix or downgrade is
  accepted. If a check fails, verify the Tap and try again later.

## Scrollback status and output speed

Starting with `0.180.0-wmemz.3`, the inline composer asks for as many
status rows as the content needs. Resize to reflow long paths. The draft,
interactive hints and physical terminal height still bound the visible rows.
Custom status providers retain their layouts and explicit line breaks.

In `/statusline`, select `output-speed`, or append it to the existing
`status_line` list in the `[tui]` section of `~/.codex/config.toml`.

```toml
[tui]
status_line = ["model-with-reasoning", "current-dir", "context-used", "output-speed"]
```

As of `0.180.0-wmemz.5`, the built-in item stays present during the turn,
including thinking and tool waits. It shows `— tok/s` until a sample is
available, `≈42.3 tok/s` for recent visible assistant or plan output and
`last ≈42.3 tok/s` when retaining the previous estimate. After 1.5 seconds
without output or at an item, approval or tool boundary, the timing window
closes. The next sample starts from its own first arrival, excluding time
spent waiting. The retained value expires on model change, interruption
or turn end. The item hides when idle. External providers own their own
output. A modal dialog may temporarily cover the footer.

The app server sends text deltas without live token counts. Completion
usage can include hidden reasoning and has no matching generation interval.
A local o200k_base tokenizer estimates visible tokens over the last three
seconds, bounded by 512 chunks and 8 KiB. It excludes the initial wait,
first chunk, tools and reasoning. A sample needs at least 200 ms between
arrivals. Very short responses and oversized chunks may yield no sample.
Chunk boundaries, network buffering and model tokenizers affect estimates.
Do not use this value for billing. No text goes to a tokenizer service.

## Apple Silicon runtime package

Starting with `0.180.0-wmemz.4`, keep the entire ZIP together in its own
trusted directory. For a manual installation, extract with `ditto -x -k`
and link `codex` to the absolute path of `codex-aarch64-apple-darwin`.
Do not move or rename the executable alone. Homebrew keeps the same Cask
entrypoint so the .3 CLI can run `codex update`.

The fork uses the root entrypoint in `codex-package.json` and the upstream
`bin/codex-code-mode-host`, `bin/codex-exec-server`, `codex-path/rg` and
`codex-resources/voice` paths. Resolve the physical executable before locating
the helpers. Never search PATH for a missing Code Mode host. Code Mode policy,
approvals and sandbox behavior stay in force.

For each new upstream version, verify its official Apple Silicon package
archive digest and compare every file with `scripts/windowsmemz/upstream-macos.json`.
Review all changes including library versions, dependencies, entitlements,
notices and licenses. Update the archive, version and linking pins in
`scripts/windowsmemz/package.py` and the build workflow. Compile the CLI,
Code Mode, executor and voice host from the same candidate. Preserve upstream
ripgrep. Sign the four first-party executables separately, plus only the private
voice libraries and plugins that must share the hardened host's Team ID.
Retain the upstream source receipt and refresh the signed runtime digests.
Require exact inventory, signed hashes, clean Apple Silicon tests including
Code Mode execution through the CLI, and a real previous-to-current Tap upgrade.
Keep secrets out of both build and regression jobs. The unsigned staging ZIP
is never a release asset.

## Update and verify

Start the next stable release with `previous=rust-v0.180.0-wmemz.5`.
This output speed hotfix starts at the previous release
`c1f7098cf11f226186705d1f04d70ad482ff5003`. Keep tags and assets immutable.
Use the original upstream tag for the next stable and set `VERSION` in
`codex-rs/tui/src/fork_updates.rs` back to `env!("CARGO_PKG_VERSION")`.
Only a separate hotfix for that stable base should add a new numeric suffix.
The native workflow checks the CLI version against the pushed branch name.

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
   cargo test --locked -p codex-tui --lib -- patched_ update_versions:: update_prompt:: updates_cache::
   cargo test --locked -p codex-cli --bin codex -- fork_upgrade daemon_update_tests updater_http_client_factory doctor::updates
   cargo test --locked -p codex-cli --test update
   python3 ../scripts/test-fork-update.py target/debug/codex "${tag#rust-v}"
   cargo test --locked -p codex-tui --lib terminal_capabilities::images
   target/debug/codex --version
   for term in foot xterm-kitty xterm; do
     python3 ../scripts/test-patched-cli.py target/debug/codex --term "$term" || exit 1
   done
   for display in iterm custom custom-ansi apple ansi; do
     python3 ../scripts/test-patched-cli.py target/debug/codex --preview "$display" || exit 1
   done
   python3 ../scripts/test-patched-cli.py target/debug/codex --status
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
   Keep signing material out of native compilation. Follow the
   [isolated signing procedure](https://github.com/WindowsMEMZ/codex/blob/release-helper/signing/docs/developer-id-signing.md)
   on `release-helper/signing`. Require successful Developer ID signature checks
   and a separate clean macOS regression job. Record the signed ZIP and executable
   digests. Never substitute the original ad hoc artifact. Notarization is separate.
4. Recheck the fork for tag and release conflicts, including drafts. Create a missing
   tag at the tested CLI source SHA, verify its peeled commit and create an unofficial draft.
   Use the pinned workflow on `release-helper/arm64` to publish the unchanged signed
   `codex-aarch64-apple-darwin.zip` and its `.zip.sha256` after verification.
   Recheck the public downloads before updating `WindowsMEMZ/homebrew-tap`.
   Use the ZIP hash for `Casks/codex.rb` and check the Apple Silicon installation
   and upgrade run. Never move a tag or replace a release asset.


5. Keep `Casks/codex.rb` identical to `fork_cask.template` with only
   `@VERSION@` and `@SHA256@` replaced. Plan compatibility before changing
   this format. In the same Tap commit, pin the previous Tap commit,
   previous and new versions, both binary digests, and the new source SHA
   and SHA-256 for both CLI test scripts. Verify the actual upgrade from
   the previous release, signed executable identity, status streaming, all five image PTYs, live Tap refresh, no-update
   and disabled cases, a synthetic future-version popup with Enter, and
   explicit `codex update`. On the current build both updater entry points
   should invoke the real qualified Homebrew command as a no-op. Keep all
   checks unconditional on the Apple Silicon runner. Never run the
   `--tap` smoke test against a personal Mac.
