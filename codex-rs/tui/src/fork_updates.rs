//! The fork's package identity is separate from the app-server protocol version.
//! Check the published Cask as inert, bounded data. Never evaluate downloaded Ruby.
use std::path::Path;
use std::time::Duration;

use anyhow::Context;
use anyhow::ensure;
use codex_http_client::ClientRouteClass;
use codex_http_client::HttpClientFactory;
use codex_http_client::RouteAwareClientPool;
use serde::Deserialize;

pub const VERSION: &str = concat!(env!("CARGO_PKG_VERSION"), "-wmemz.4");
pub const RELEASES: &str = "https://github.com/WindowsMEMZ/codex/releases";
pub const INSTALL: &str = "https://github.com/WindowsMEMZ/homebrew-tap#readme";
const CASK_URL: &str =
    "https://raw.githubusercontent.com/WindowsMEMZ/homebrew-tap/main/Casks/codex.rb";
const RELEASE_URL: &str = "https://api.github.com/repos/WindowsMEMZ/codex/releases/latest";
const ARCHIVE: &str = "codex-aarch64-apple-darwin.zip";
const MAX_BYTES: usize = 128 * 1024;

#[derive(Clone, Copy, Debug, PartialEq, Eq, serde::Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Channel {
    Tap,
    Manual,
    Unverified,
}

impl Channel {
    pub fn current() -> Self {
        if !cfg!(all(target_os = "macos", target_arch = "aarch64")) {
            return Self::Manual;
        }
        let Ok(path) = std::env::current_exe().and_then(std::fs::canonicalize) else {
            return Self::Unverified;
        };
        if !path.starts_with(CASKROOM) {
            return Self::Manual;
        }
        if path == tap_executable(VERSION) && installed(VERSION) {
            Self::Tap
        } else {
            Self::Unverified
        }
    }

    pub fn cache_name(self) -> &'static str {
        match self {
            Self::Tap => "windowsmemz-tap-version.json",
            Self::Manual => "windowsmemz-release-version.json",
            Self::Unverified => "windowsmemz-unverified.json",
        }
    }

    fn url(self) -> Option<&'static str> {
        match self {
            Self::Tap => Some(CASK_URL),
            Self::Manual => Some(RELEASE_URL),
            Self::Unverified => None,
        }
    }

    pub async fn latest(self, factory: HttpClientFactory) -> anyhow::Result<Package> {
        let url = self
            .url()
            .context("Unverified WindowsMEMZ Homebrew installation")?;
        let body = fetch(factory, url).await?;
        match self {
            Self::Tap => parse_cask(&body),
            Self::Manual => parse_release(&body),
            Self::Unverified => anyhow::bail!("Unverified Homebrew installation"),
        }
    }
}

const CASKROOM: &str = "/opt/homebrew/Caskroom/codex";

fn tap_executable(version: &str) -> std::path::PathBuf {
    Path::new(CASKROOM)
        .join(version)
        .join("codex-aarch64-apple-darwin")
}

pub fn installed(version: &str) -> bool {
    receipt_matches(Path::new(CASKROOM), version)
        && std::fs::canonicalize("/opt/homebrew/bin/codex")
            .ok()
            .as_ref()
            == Some(&tap_executable(version))
}

fn receipt_matches(root: &Path, version: &str) -> bool {
    #[derive(Deserialize)]
    struct Receipt {
        source: Source,
    }
    #[derive(Deserialize)]
    struct Source {
        tap: String,
        version: String,
    }

    std::fs::read(root.join(".metadata/INSTALL_RECEIPT.json"))
        .ok()
        .and_then(|bytes| serde_json::from_slice::<Receipt>(&bytes).ok())
        .is_some_and(|receipt| {
            receipt.source.tap.eq_ignore_ascii_case("windowsmemz/tap")
                && receipt.source.version == version
        })
}

#[derive(Debug, PartialEq, Eq)]
pub struct Package {
    pub version: String,
    sha256: String,
}

fn package(version: &str, sha256: &str) -> anyhow::Result<Package> {
    ensure!(
        crate::update_versions::parse_version(version).is_some()
            && !crate::update_versions::is_source_build_version(version),
        "invalid stable version"
    );
    ensure!(
        sha256.len() == 64 && sha256.bytes().all(|c| c.is_ascii_hexdigit()),
        "invalid ZIP hash"
    );
    Ok(Package {
        version: version.to_owned(),
        sha256: sha256.to_owned(),
    })
}

// Deliberately accept only the maintained Cask layout. If the packaging format
// changes, teach the checker about it before publishing the new layout.
pub fn parse_cask(body: &[u8]) -> anyhow::Result<Package> {
    let text = std::str::from_utf8(body)?;
    let mut lines = text.lines();
    let field = |line: Option<&str>, key: &str| -> anyhow::Result<String> {
        line.and_then(|s| s.strip_prefix(key))
            .and_then(|s| s.strip_suffix('"'))
            .map(str::to_owned)
            .context("missing Cask field")
    };
    lines.next();
    let version = field(lines.next(), "  version \"")?;
    let sha256 = field(lines.next(), "  sha256 \"")?;
    let result = package(&version, &sha256)?;
    let expected = include_str!("fork_cask.template")
        .replace("@VERSION@", &version)
        .replace("@SHA256@", &sha256);
    ensure!(text == expected, "unexpected WindowsMEMZ Cask layout");
    Ok(result)
}

fn parse_release(body: &[u8]) -> anyhow::Result<Package> {
    #[derive(Deserialize)]
    struct Release {
        tag_name: String,
        html_url: String,
        draft: bool,
        prerelease: bool,
        assets: Vec<Asset>,
    }
    #[derive(Deserialize)]
    struct Asset {
        name: String,
        browser_download_url: String,
        state: String,
        digest: String,
    }

    let release: Release = serde_json::from_slice(body)?;
    let tag = release.tag_name;
    ensure!(
        !release.draft
            && !release.prerelease
            && release.html_url == format!("{RELEASES}/tag/{tag}"),
        "unexpected release"
    );
    let version = crate::update_versions::extract_version_from_latest_tag(&tag)?;
    let asset = release
        .assets
        .iter()
        .find(|a| a.name == ARCHIVE)
        .context("missing arm64 ZIP")?;
    ensure!(
        asset.state == "uploaded"
            && asset.browser_download_url == format!("{RELEASES}/download/{tag}/{ARCHIVE}"),
        "unexpected asset"
    );
    package(
        &version,
        asset
            .digest
            .strip_prefix("sha256:")
            .context("missing SHA-256")?,
    )
}

async fn fetch(factory: HttpClientFactory, url: &str) -> anyhow::Result<Vec<u8>> {
    let client = RouteAwareClientPool::new_without_redirects_or_request_logging(
        factory,
        ClientRouteClass::Other,
    )
    .with_legacy_custom_ca_fallback();
    tokio::time::timeout(Duration::from_secs(8), async {
        let mut response = client
            .get(url)
            .header(http::header::USER_AGENT, "WindowsMEMZ-codex")
            .send()
            .await?;
        ensure!(
            response.status() == http::StatusCode::OK,
            "HTTP {}",
            response.status()
        );
        let mut data = Vec::new();
        while let Some(chunk) = response.chunk().await? {
            ensure!(
                chunk.len() <= MAX_BYTES.saturating_sub(data.len()),
                "oversized update metadata"
            );
            data.extend_from_slice(&chunk);
        }
        Ok(data)
    })
    .await?
}

pub use crate::update_versions::is_newer;

#[cfg(test)]
#[path = "fork_updates_tests.rs"]
mod tests;
