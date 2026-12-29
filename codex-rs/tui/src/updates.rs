#![cfg(any(not(debug_assertions), test))]

use crate::fork_updates::Channel;
use crate::fork_updates::VERSION;
use crate::legacy_core::config::Config;
use crate::update_versions::is_newer;
use crate::update_versions::is_source_build_version;
use crate::updates_cache::VersionInfo;
use crate::updates_cache::read_version_info;
use crate::updates_cache::version_filepath;
use chrono::Duration;
use chrono::Utc;

#[cfg(not(debug_assertions))]
pub(crate) use crate::updates_cache::dismiss_version;

pub fn get_upgrade_version(config: &Config) -> Option<String> {
    if !config.check_for_update_on_startup || is_source_build_version(VERSION) {
        return None;
    }
    let channel = Channel::current();
    if channel == Channel::Unverified {
        return None;
    }
    let file = version_filepath(config);
    let info = read_version_info(&file).ok();
    if let Some(info) = info
        .as_ref()
        .filter(|info| info.channel == channel && fresh(info))
    {
        return (is_newer(&info.latest_version, VERSION) == Some(true))
            .then(|| info.latest_version.clone());
    }

    // Never show stale metadata when offline. Refresh for the next launch.
    let factory = config.http_client_factory();
    tokio::spawn(async move {
        let Ok(package) = channel.latest(factory).await else {
            return Ok(());
        };
        let info = VersionInfo {
            channel,
            latest_version: package.version,
            last_checked_at: Utc::now(),
            dismissed_version: read_version_info(&file)
                .ok()
                .filter(|i| i.channel == channel)
                .and_then(|i| i.dismissed_version),
        };
        if let Some(parent) = file.parent() {
            tokio::fs::create_dir_all(parent).await?;
        }
        tokio::fs::write(file, serde_json::to_vec(&info)?).await
    });
    None
}

fn fresh(info: &VersionInfo) -> bool {
    let age = Utc::now() - info.last_checked_at;
    age >= Duration::zero()
        && age < Duration::hours(20)
        && is_newer(&info.latest_version, VERSION).is_some()
        && !is_source_build_version(&info.latest_version)
}

pub fn get_upgrade_version_for_popup(config: &Config) -> Option<String> {
    let latest = get_upgrade_version(config)?;
    let info = read_version_info(&version_filepath(config)).ok()?;
    (info.latest_version == latest && info.dismissed_version.as_deref() != Some(latest.as_str()))
        .then_some(latest)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::legacy_core::config::ConfigBuilder;
    #[tokio::test]
    async fn patched_cache_is_separate_fresh_and_respects_config_and_dismissal() {
        let dir = tempfile::tempdir().unwrap();
        let mut config = ConfigBuilder::default()
            .codex_home(dir.path().to_owned())
            .build()
            .await
            .unwrap();
        let file = version_filepath(&config);
        let official = dir.path().join("version.json");
        assert_ne!(file, official);
        assert_ne!(Channel::Tap.cache_name(), Channel::Manual.cache_name());
        let mut info = VersionInfo {
            channel: Channel::current(),
            latest_version: "999.0.0".into(),
            last_checked_at: Utc::now(),
            dismissed_version: None,
        };
        std::fs::write(&official, serde_json::to_vec(&info).unwrap()).unwrap();
        info.latest_version = VERSION.into();
        std::fs::write(&file, serde_json::to_vec(&info).unwrap()).unwrap();
        config.check_for_update_on_startup = true;
        assert!(get_upgrade_version(&config).is_none());
        info.latest_version = "900.0.0-wmemz.10".into();
        std::fs::write(&file, serde_json::to_vec(&info).unwrap()).unwrap();
        assert_eq!(
            get_upgrade_version_for_popup(&config),
            Some(info.latest_version.clone())
        );
        crate::updates_cache::dismiss_version(&config, &info.latest_version)
            .await
            .unwrap();
        assert!(get_upgrade_version_for_popup(&config).is_none());
        config.check_for_update_on_startup = false;
        assert!(get_upgrade_version(&config).is_none());
        info.last_checked_at = Utc::now() - Duration::hours(21);
        assert!(!fresh(&info));
        info.last_checked_at = Utc::now() + Duration::hours(1);
        assert!(!fresh(&info));
        info.last_checked_at = Utc::now();
        info.latest_version = "999.0.0-alpha.1".into();
        assert!(!fresh(&info));
    }
}
