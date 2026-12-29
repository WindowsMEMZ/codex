use anyhow::Result;
use predicates::str::contains;
use std::path::Path;
use tempfile::TempDir;

fn codex_command(codex_home: &Path) -> Result<assert_cmd::Command> {
    let mut cmd = assert_cmd::Command::new(codex_utils_cargo_bin::cargo_bin("codex")?);
    cmd.env("CODEX_HOME", codex_home);
    Ok(cmd)
}

#[tokio::test]
async fn update_does_not_start_interactive_prompt() -> Result<()> {
    let codex_home = TempDir::new()?;

    codex_command(codex_home.path())?
        .env("CODEX_MANAGED_BY_NPM", "1")
        .arg("update")
        .assert()
        .failure()
        .stderr(contains("WindowsMEMZ/tap/codex"))
        .stderr(contains("https://github.com/WindowsMEMZ/codex/releases"));

    Ok(())
}
