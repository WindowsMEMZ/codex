//! Interactive acceptance and explicit `codex update` share this path.
//! Check the real installation and revalidate the Tap independently of any cached notice.
use anyhow::Context;
use anyhow::ensure;
use codex_tui::UpdateAction;
use codex_tui::fork_updates;
use codex_tui::fork_updates::Channel;
use codex_tui::fork_updates::Package;
use codex_tui::fork_updates::VERSION;
use codex_utils_cli::CliConfigOverrides;
use std::path::Path;

const BREW: &str = "/opt/homebrew/bin/brew";
const CASK: &str = "/opt/homebrew/Library/Taps/windowsmemz/homebrew-tap/Casks/codex.rb";

fn local_package(path: &Path) -> anyhow::Result<Package> {
    let contents = std::fs::read(path)
        .context("Cannot read WindowsMEMZ/tap/codex. Check the Tap installation.")?;
    fork_updates::parse_cask(&contents)
}

fn run_brew(brew: &Path, args: &[&str]) -> anyhow::Result<()> {
    let status = std::process::Command::new(brew)
        .args(args)
        .current_dir("/")
        // Do not change the verified Cask between validation and installation.
        .env("HOMEBREW_NO_AUTO_UPDATE", "1")
        .status()?;
    ensure!(
        status.success(),
        "brew {} failed with status {status}",
        args.join(" ")
    );
    Ok(())
}

fn upgrade(brew: &Path, cask: &Path, published: &Package) -> anyhow::Result<()> {
    let local = local_package(cask)?;
    ensure!(
        published.version == VERSION
            || fork_updates::is_newer(&published.version, VERSION) == Some(true),
        "Refusing a downgrade or invalid version"
    );
    if fork_updates::is_newer(&published.version, &local.version) == Some(true) {
        println!("Refreshing the Homebrew Tap with `brew update`...");
        run_brew(brew, &["update"])?;
    }
    ensure!(
        &local_package(cask)? == published,
        "Local WindowsMEMZ Cask does not match the published version and ZIP hash. Try `brew update` later."
    );
    let action = UpdateAction::BrewUpgrade;
    println!("Updating Codex via `{}`...", action.command_str());
    run_brew(brew, action.command_args().1)
}

pub(super) async fn run(overrides: &CliConfigOverrides) -> anyhow::Result<()> {
    ensure!(
        Channel::current() == Channel::Tap && fork_updates::installed(VERSION),
        "Automatic updates require the WindowsMEMZ/tap/codex Apple Silicon Cask. Manual releases: {}. Installation and migration: {}",
        fork_updates::RELEASES,
        fork_updates::INSTALL
    );
    let config = super::ConfigBuilder::default()
        .without_project_context()
        .cli_overrides(overrides.parse_overrides().map_err(anyhow::Error::msg)?)
        .build()
        .await?;
    let factory = super::updater_http_client_factory(Ok(config))?;
    let published = Channel::Tap
        .latest(factory)
        .await
        .context("Cannot verify WindowsMEMZ/tap/codex")?;
    upgrade(Path::new(BREW), Path::new(CASK), &published)?;
    ensure!(
        fork_updates::installed(&published.version),
        "Homebrew did not install the expected WindowsMEMZ version"
    );
    if published.version == VERSION {
        println!("WindowsMEMZ Codex {VERSION} is up to date.");
    } else {
        println!(
            "Installed WindowsMEMZ Codex {}. Please restart Codex.",
            published.version
        );
    }
    Ok(())
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;

    #[test]
    fn patched_upgrade_executes_only_the_verified_tap_outside_the_project() -> anyhow::Result<()> {
        let root = tempfile::tempdir()?;
        let bin = root.path().join("brew");
        let log = root.path().join("brew.log");
        let cask = root.path().join("codex.rb");
        codex_utils_cargo_bin::write_executable(
            &bin,
            "#!/bin/sh\nprintf '%s %s %s\\n' \"$PWD\" \"$HOMEBREW_NO_AUTO_UPDATE\" \"$*\" >> \"$0.log\"\n",
        )?;
        let template = include_str!("../../tui/src/fork_cask.template");
        let text = template
            .replace("@VERSION@", "999.0.0-wmemz.2")
            .replace("@SHA256@", &"a".repeat(64));
        let published = fork_updates::parse_cask(text.as_bytes())?;
        assert!(upgrade(&bin, &cask, &published).is_err());
        std::fs::write(&cask, text.replace("WindowsMEMZ", "openai"))?;
        assert!(upgrade(&bin, &cask, &published).is_err());
        std::fs::write(&cask, text.replace(&"a".repeat(64), &"b".repeat(64)))?;
        assert!(upgrade(&bin, &cask, &published).is_err());
        let older = text.replace("999.0.0-wmemz.2", "0.1.0");
        std::fs::write(&cask, &older)?;
        assert!(upgrade(&bin, &cask, &fork_updates::parse_cask(older.as_bytes())?).is_err());
        assert!(!log.exists());
        assert!(upgrade(&bin, &cask, &published).is_err());
        std::fs::write(&cask, text)?;
        upgrade(&bin, &cask, &published)?;
        assert_eq!(
            std::fs::read_to_string(&log)?,
            "/ 1 update\n/ 1 upgrade --cask WindowsMEMZ/tap/codex\n"
        );
        Ok(())
    }
}
