use super::*;
use codex_http_client::OutboundProxyPolicy;
use wiremock::Mock;
use wiremock::MockServer;
use wiremock::ResponseTemplate;
use wiremock::matchers::path;

#[test]
fn patched_tap_only_accepts_the_pinned_cask_layout() {
    assert_eq!(
        Channel::Tap.url().unwrap(),
        "https://raw.githubusercontent.com/WindowsMEMZ/homebrew-tap/main/Casks/codex.rb"
    );
    let data = include_str!("fork_cask.template")
        .replace("@VERSION@", VERSION)
        .replace("@SHA256@", &"a".repeat(64));
    assert_eq!(parse_cask(data.as_bytes()).unwrap().version, VERSION);
    for bad in [
        data.replace("WindowsMEMZ/codex", "openai/codex"),
        data.replace("sha256", "ignore"),
        data.replace(VERSION, "1.2.3-beta.1"),
        data.replace("arm64", "intel"),
        format!("{data}system('false')\n"),
        data.replace(&"a".repeat(64), "missing"),
    ] {
        assert!(parse_cask(bad.as_bytes()).is_err());
    }
}

#[test]
fn patched_manual_only_accepts_public_fork_assets() {
    assert_eq!(
        Channel::Manual.url().unwrap(),
        "https://api.github.com/repos/WindowsMEMZ/codex/releases/latest"
    );
    let data = serde_json::json!({
        "tag_name":"rust-v1.2.3",
        "html_url":format!("{RELEASES}/tag/rust-v1.2.3"),
        "draft":false,"prerelease":false,
        "assets":[{"name":ARCHIVE,"digest":format!("sha256:{}", "a".repeat(64)),
        "state":"uploaded", "browser_download_url":format!("{RELEASES}/download/rust-v1.2.3/{ARCHIVE}")}]
    }).to_string();
    assert_eq!(parse_release(data.as_bytes()).unwrap().version, "1.2.3");
    for bad in [
        data.replace("WindowsMEMZ", "openai"),
        data.replace("false", "true"),
        data.replace("1.2.3", "1.2.3-alpha.1"),
        data.replace("uploaded", "unavailable"),
        data.replace("/download/", "/untrusted/"),
        data.replace("digest", "other"),
    ] {
        assert!(parse_release(bad.as_bytes()).is_err());
    }
}

#[test]
fn patched_receipt_requires_exact_tap_and_version() {
    assert!(Channel::Unverified.url().is_none());
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path();
    assert!(!receipt_matches(root, VERSION));
    std::fs::create_dir(root.join(".metadata")).unwrap();
    for (tap, version, expected) in [
        ("homebrew/cask", VERSION, false),
        ("windowsmemz/tap", "0.0.1", false),
        ("windowsmemz/tap", VERSION, true),
    ] {
        std::fs::write(
            root.join(".metadata/INSTALL_RECEIPT.json"),
            serde_json::json!({"source":{"tap":tap,"version":version}}).to_string(),
        )
        .unwrap();
        assert_eq!(receipt_matches(root, VERSION), expected);
    }
}

#[tokio::test]
async fn patched_metadata_is_bounded_and_redirects_are_never_followed() {
    let server = MockServer::start().await;
    for (endpoint, response) in [
        ("valid", ResponseTemplate::new(200).set_body_string("ok")),
        ("missing", ResponseTemplate::new(404)),
        (
            "redirect",
            ResponseTemplate::new(302).insert_header("Location", format!("{}/valid", server.uri())),
        ),
        (
            "oversized",
            ResponseTemplate::new(200).set_body_bytes(vec![0; MAX_BYTES + 1]),
        ),
    ] {
        Mock::given(path(format!("/{endpoint}")))
            .respond_with(response)
            .expect(1)
            .mount(&server)
            .await;
        let factory = HttpClientFactory::new(OutboundProxyPolicy::ReqwestDefault);
        let result = fetch(factory, &format!("{}/{endpoint}", server.uri())).await;
        if endpoint == "valid" {
            assert_eq!(result.unwrap(), b"ok");
        } else {
            assert!(result.is_err());
        }
    }
}
