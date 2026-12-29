/// Update action the CLI should perform after the TUI exits.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UpdateAction {
    /// Replace the local daemon after restoring the terminal.
    Daemon(DaemonUpdateSource),
    /// Upgrade the installed WindowsMEMZ Apple Silicon Cask.
    BrewUpgrade,
}

impl UpdateAction {
    pub fn command_args(self) -> (&'static str, &'static [&'static str]) {
        match self {
            UpdateAction::Daemon(source) => ("codex", source.command_args()),
            UpdateAction::BrewUpgrade => ("brew", &["upgrade", "--cask", "WindowsMEMZ/tap/codex"]),
        }
    }

    /// Returns string representation of the command-line arguments for invoking the update.
    pub fn command_str(self) -> String {
        let (command, args) = self.command_args();
        shlex::try_join(std::iter::once(command).chain(args.iter().copied()))
            .unwrap_or_else(|_| format!("{command} {}", args.join(" ")))
    }
}

pub fn get_update_action() -> Option<UpdateAction> {
    (crate::fork_updates::Channel::current() == crate::fork_updates::Channel::Tap)
        .then_some(UpdateAction::BrewUpgrade)
}

#[test]
fn patched_upgrade_is_fully_qualified() {
    assert_eq!(
        UpdateAction::BrewUpgrade.command_str(),
        "brew upgrade --cask WindowsMEMZ/tap/codex"
    );
}

/// Package source explicitly selected by the user in the daemon menu.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DaemonUpdateSource {
    PublicStable,
    ThisCli,
}

impl DaemonUpdateSource {
    pub fn command_args(self) -> &'static [&'static str] {
        match self {
            Self::PublicStable => &["app-server", "daemon", "update"],
            Self::ThisCli => &["app-server", "daemon", "update", "--from-cli", "--yes"],
        }
    }
}
