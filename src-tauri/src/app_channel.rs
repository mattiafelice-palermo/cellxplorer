use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AppChannel {
    Stable,
    Beta,
    Alpha,
}

pub const STABLE_IDENTIFIER: &str = "com.cellxplorer.desktop";
pub const BETA_IDENTIFIER: &str = "com.cellxplorer.desktop.beta";
pub const ALPHA_IDENTIFIER: &str = "com.cellxplorer.desktop.alpha";

pub const STABLE_CHANNEL_ENDPOINT: &str =
    "https://raw.githubusercontent.com/mattiafelice-palermo/cellxplorer/release-channels/stable/latest.json";
pub const BETA_CHANNEL_ENDPOINT: &str =
    "https://raw.githubusercontent.com/mattiafelice-palermo/cellxplorer/release-channels/beta/latest.json";
pub const ALPHA_CHANNEL_ENDPOINT: &str =
    "https://raw.githubusercontent.com/mattiafelice-palermo/cellxplorer/release-channels/alpha/latest.json";

pub const BETA_PRODUCT_NAME: &str = "CellXplorer Beta";
pub const ALPHA_PRODUCT_NAME: &str = "CellXplorer Alpha";

/// What a link asks this application to open (Spec 139).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DeepLinkKind {
    ImportAnalysis,
    NewAnalysis,
    InstallPlugin,
}

impl DeepLinkKind {
    /// The window event a link of this kind is handed to.
    pub fn event(&self) -> &'static str {
        match self {
            DeepLinkKind::ImportAnalysis => "portable-import-requested",
            // The window tells these two apart by the link itself.
            DeepLinkKind::NewAnalysis | DeepLinkKind::InstallPlugin => "app-link-requested",
        }
    }
}

/// Longer links from other programs are not queued; the backend has the same limit.
pub const MAX_APP_LINK: usize = 32_768;

pub fn validate_release_version(channel: AppChannel, value: &str) -> Result<(), String> {
    let version = semver::Version::parse(value).map_err(|_| {
        format!(
            "{} update version {value:?} is not exact SemVer.",
            channel.product_name()
        )
    })?;

    if !version.build.is_empty() {
        return Err(format!(
            "{} update version {value:?} must not contain build metadata.",
            channel.product_name()
        ));
    }

    match channel {
        AppChannel::Stable if version.pre.is_empty() => Ok(()),
        AppChannel::Stable => Err(format!(
            "CellXplorer Stable accepts only MAJOR.MINOR.PATCH update versions."
        )),
        AppChannel::Beta => {
            let prerelease = version.pre.as_str();
            let sequence = if let Some(seq) = prerelease.strip_prefix("beta.") {
                seq
            } else if let Some(seq) = prerelease.strip_prefix("beta") {
                seq
            } else {
                return Err(
                    "CellXplorer Beta accepts only MAJOR.MINOR.PATCH-beta.N or MAJOR.MINOR.PATCH-betaNNN update versions."
                        .to_string(),
                );
            };
            if sequence.is_empty() || !sequence.bytes().all(|byte| byte.is_ascii_digit()) {
                return Err(
                    "CellXplorer Beta accepts only MAJOR.MINOR.PATCH-beta.N or MAJOR.MINOR.PATCH-betaNNN update versions."
                        .to_string(),
                );
            }
            Ok(())
        }
        AppChannel::Alpha => {
            let prerelease = version.pre.as_str();
            let sequence = prerelease.strip_prefix("alpha.").ok_or_else(|| {
                "CellXplorer Alpha accepts only MAJOR.MINOR.PATCH-alpha.N update versions."
                    .to_string()
            })?;
            if sequence.is_empty()
                || (sequence != "0" && sequence.starts_with('0'))
                || !sequence.bytes().all(|byte| byte.is_ascii_digit())
            {
                return Err(
                    "CellXplorer Alpha accepts only MAJOR.MINOR.PATCH-alpha.N update versions."
                        .to_string(),
                );
            }
            Ok(())
        }
    }
}

impl AppChannel {
    pub fn from_identifier(identifier: &str) -> Result<Self, String> {
        match identifier {
            STABLE_IDENTIFIER => Ok(AppChannel::Stable),
            BETA_IDENTIFIER => Ok(AppChannel::Beta),
            ALPHA_IDENTIFIER => Ok(AppChannel::Alpha),
            other => Err(format!(
                "Unsupported CellXplorer application identifier: {other}"
            )),
        }
    }

    pub fn as_str(&self) -> &'static str {
        match self {
            AppChannel::Stable => "stable",
            AppChannel::Beta => "beta",
            AppChannel::Alpha => "alpha",
        }
    }

    pub fn product_name(&self) -> &'static str {
        match self {
            AppChannel::Stable => "CellXplorer",
            AppChannel::Beta => "CellXplorer Beta",
            AppChannel::Alpha => ALPHA_PRODUCT_NAME,
        }
    }

    pub fn autostart_registry_value(&self) -> &'static str {
        self.product_name()
    }

    pub fn deep_link_scheme(&self) -> &'static str {
        match self {
            AppChannel::Stable => "cellxplorer",
            AppChannel::Beta => "cellxplorer-beta",
            AppChannel::Alpha => "cellxplorer-alpha",
        }
    }

    /// The kind of a link in this channel's own scheme; `None` for every other text.
    pub fn deep_link_kind(&self, url: &str) -> Option<DeepLinkKind> {
        let (scheme, rest) = url.split_once("://")?;
        if !scheme.eq_ignore_ascii_case(self.deep_link_scheme()) {
            return None;
        }
        let host = rest.split(['/', '?', '#']).next().unwrap_or_default();
        if host.eq_ignore_ascii_case("import-analysis") {
            Some(DeepLinkKind::ImportAnalysis)
        } else if url.len() > MAX_APP_LINK {
            None
        } else if host.eq_ignore_ascii_case("new-analysis") {
            Some(DeepLinkKind::NewAnalysis)
        } else if host.eq_ignore_ascii_case("install-plugin") {
            Some(DeepLinkKind::InstallPlugin)
        } else {
            None
        }
    }

    pub fn accepts_deep_link(&self, url: &str) -> bool {
        self.deep_link_kind(url).is_some()
    }

    #[cfg(target_os = "windows")]
    pub fn frame_color_bgr(&self) -> u32 {
        match self {
            AppChannel::Stable => 0x0086_b812,
            AppChannel::Beta => 0x00_b7_7836,
            AppChannel::Alpha => 0x00_e8_4870,
        }
    }

    pub fn small_icon(&self, scale: f64) -> tauri::image::Image<'static> {
        use tauri::image::Image;
        macro_rules! compact {
            ($name:literal) => {
                if scale <= 1.0 {
                    Image::new(include_bytes!(concat!(env!("OUT_DIR"), "/", $name, "-16.rgba")), 16, 16)
                } else if scale <= 1.5 {
                    Image::new(include_bytes!(concat!(env!("OUT_DIR"), "/", $name, "-24.rgba")), 24, 24)
                } else {
                    Image::new(include_bytes!(concat!(env!("OUT_DIR"), "/", $name, "-32.rgba")), 32, 32)
                }
            };
        }
        match self {
            AppChannel::Stable => Image::new(include_bytes!("../icons/icon-256.rgba"), 256, 256),
            AppChannel::Beta => compact!("beta"),
            AppChannel::Alpha => compact!("alpha"),
        }
    }

    pub fn default_data_dir_name(&self) -> &'static str {
        match self {
            AppChannel::Stable => ".cellxplorer",
            AppChannel::Beta => ".cellxplorer-beta",
            AppChannel::Alpha => ".cellxplorer-alpha",
        }
    }

    pub fn default_data_root(&self, home: &Path) -> PathBuf {
        home.join(self.default_data_dir_name())
    }
}

pub fn resolve_data_root(channel: AppChannel, home: &Path) -> PathBuf {
    if let Ok(value) = std::env::var("CELLXPLORER_DATA") {
        if !value.trim().is_empty() {
            return PathBuf::from(value);
        }
    }
    channel.default_data_root(home)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preview_windows_use_readable_initials_at_each_scale() {
        for (scale, size) in [(1.0, 16), (1.25, 24), (1.5, 24), (2.0, 32), (3.0, 32)] {
            let alpha = AppChannel::Alpha.small_icon(scale);
            let beta = AppChannel::Beta.small_icon(scale);
            assert_eq!(alpha.width(), size);
            assert_eq!(beta.height(), size);
            assert_eq!(alpha.rgba().len(), (4 * size * size) as usize);
            assert_ne!(alpha.rgba(), beta.rgba());
        }
        assert_eq!(AppChannel::Stable.small_icon(1.0).width(), 256);
    }

    #[test]
    fn maps_exact_identifiers() {
        assert_eq!(
            AppChannel::from_identifier(STABLE_IDENTIFIER).unwrap(),
            AppChannel::Stable
        );
        assert_eq!(
            AppChannel::from_identifier(BETA_IDENTIFIER).unwrap(),
            AppChannel::Beta
        );
        assert_eq!(
            AppChannel::from_identifier(ALPHA_IDENTIFIER).unwrap(),
            AppChannel::Alpha
        );
    }

    #[test]
    fn rejects_unknown_identifier() {
        assert!(AppChannel::from_identifier("com.example.app").is_err());
    }

    #[test]
    fn autostart_names_match_product_names() {
        assert_eq!(AppChannel::Stable.autostart_registry_value(), "CellXplorer");
        assert_eq!(
            AppChannel::Beta.autostart_registry_value(),
            "CellXplorer Beta"
        );
        assert_eq!(
            AppChannel::Alpha.autostart_registry_value(),
            "CellXplorer Alpha"
        );
    }

    #[test]
    fn deep_links_are_channel_specific() {
        let stable = AppChannel::Stable;
        let beta = AppChannel::Beta;
        assert!(stable.accepts_deep_link("cellxplorer://import-analysis"));
        assert!(!stable.accepts_deep_link("cellxplorer-beta://import-analysis"));
        assert!(beta.accepts_deep_link("cellxplorer-beta://import-analysis"));
        assert!(!beta.accepts_deep_link("cellxplorer://import-analysis"));
        let alpha = AppChannel::Alpha;
        assert!(alpha.accepts_deep_link("cellxplorer-alpha://import-analysis"));
        assert!(!alpha.accepts_deep_link("cellxplorer-beta://import-analysis"));
    }

    #[test]
    fn each_link_kind_goes_to_its_own_event_in_its_own_channel() {
        let channels = [AppChannel::Stable, AppChannel::Beta, AppChannel::Alpha];
        for channel in channels {
            for other in channels {
                let own = channel == other;
                let scheme = other.deep_link_scheme();
                let import = channel.deep_link_kind(&format!("{scheme}://import-analysis?source=x"));
                let new = channel.deep_link_kind(&format!("{scheme}://new-analysis?v=1&z=abc"));
                assert_eq!(import, own.then_some(DeepLinkKind::ImportAnalysis));
                assert_eq!(new, own.then_some(DeepLinkKind::NewAnalysis));
                let plugin = channel.deep_link_kind(&format!("{scheme}://install-plugin?v=1&d=abc"));
                assert_eq!(plugin, own.then_some(DeepLinkKind::InstallPlugin));
            }
        }
        assert_eq!(DeepLinkKind::ImportAnalysis.event(), "portable-import-requested");
        assert_eq!(DeepLinkKind::NewAnalysis.event(), "app-link-requested");
        assert_eq!(DeepLinkKind::InstallPlugin.event(), "app-link-requested");
    }

    #[test]
    fn only_whole_link_names_of_a_bounded_length_are_accepted() {
        let stable = AppChannel::Stable;
        for url in ["cellxplorer://new-analysis", "cellxplorer://new-analysis/?v=1", "CellXplorer://new-analysis?v=1"] {
            assert_eq!(stable.deep_link_kind(url), Some(DeepLinkKind::NewAnalysis), "{url}");
        }
        for url in ["", "--hidden", "new-analysis", "cellxplorer:new-analysis", "cellxplorer://new-analysisX",
            "cellxplorer://import-analysisX", "cellxplorer://install-plugins", "cellxplorer://new-analysis@host", "https://new-analysis"] {
            assert_eq!(stable.deep_link_kind(url), None, "{url}");
        }
        for name in ["new-analysis", "install-plugin"] {
            let long = format!("cellxplorer://{name}?v=1&z={}", "a".repeat(MAX_APP_LINK));
            assert_eq!(stable.deep_link_kind(&long), None);
        }
    }

    #[test]
    fn frame_colors_differ_by_channel() {
        assert_ne!(
            AppChannel::Stable.frame_color_bgr(),
            AppChannel::Beta.frame_color_bgr()
        );
        assert_eq!(AppChannel::Beta.frame_color_bgr(), 0x00_b7_7836);
        assert_eq!(AppChannel::Alpha.frame_color_bgr(), 0x00_e8_4870);
    }

    #[test]
    fn default_data_roots_differ_by_channel() {
        let home = Path::new(r"C:\Users\example");
        assert_eq!(
            AppChannel::Stable.default_data_root(home),
            PathBuf::from(r"C:\Users\example\.cellxplorer")
        );
        assert_eq!(
            AppChannel::Beta.default_data_root(home),
            PathBuf::from(r"C:\Users\example\.cellxplorer-beta")
        );
        assert_eq!(
            AppChannel::Alpha.default_data_root(home),
            PathBuf::from(r"C:\Users\example\.cellxplorer-alpha")
        );
    }

    #[test]
    fn resolve_data_root_honors_explicit_override() {
        let home = Path::new(r"C:\Users\example");
        std::env::set_var("CELLXPLORER_DATA", r"C:\disposable\data");
        let resolved = super::resolve_data_root(AppChannel::Beta, home);
        std::env::remove_var("CELLXPLORER_DATA");
        assert_eq!(resolved, PathBuf::from(r"C:\disposable\data"));
    }

    #[test]
    fn stable_release_versions_are_exact() {
        for version in ["0.18.0", "1.0.0", "12.34.56"] {
            assert!(validate_release_version(AppChannel::Stable, version).is_ok());
        }
        for version in [
            "v0.18.0",
            "0.18",
            "0.18.0-beta.1",
            "0.18.0+build.1",
            "0.18.0-rc.1",
        ] {
            assert!(
                validate_release_version(AppChannel::Stable, version).is_err(),
                "{version}"
            );
        }
    }

    #[test]
    fn beta_release_versions_are_exact() {
        for version in [
            "0.18.0-beta.1",
            "1.0.0-beta.0",
            "12.34.56-beta.123",
            "0.17.0-beta011",
            "0.17.0-beta012",
        ] {
            assert!(validate_release_version(AppChannel::Beta, version).is_ok());
        }
        for version in [
            "0.18.0",
            "v0.18.0-beta.1",
            "0.18.0-beta",
            "0.18.0-beta.01",
            "0.18.0-beta.1.extra",
            "0.18.0-beta.1+build.1",
            "0.18.0-BETA.1",
            "0.18.0-rc.1",
        ] {
            assert!(
                validate_release_version(AppChannel::Beta, version).is_err(),
                "{version}"
            );
        }
    }

    #[test]
    fn compact_beta_successors_keep_semver_order() {
        let beta_11 = semver::Version::parse("0.17.0-beta011").unwrap();
        let beta_12 = semver::Version::parse("0.17.0-beta012").unwrap();
        let dotted_beta_12 = semver::Version::parse("0.17.0-beta.12").unwrap();

        assert!(beta_12 > beta_11);
        assert!(
            dotted_beta_12 < beta_11,
            "do not switch back to dotted prereleases within a compact Beta line"
        );
    }

    #[test]
    fn alpha_release_versions_are_exact() {
        for version in [
            "0.28.0-alpha.0",
            "0.28.0-alpha.1",
            "1.0.0-alpha.12",
            "12.34.56-alpha.999",
        ] {
            assert!(
                validate_release_version(AppChannel::Alpha, version).is_ok(),
                "{version}"
            );
        }
        for version in [
            "0.28.0",
            "v0.28.0-alpha.1",
            "0.28.0-alpha",
            "0.28.0-alpha.01",
            "0.28.0-alpha1",
            "0.28.0-alpha.1.extra",
            "0.28.0-alpha.1+build.1",
            "0.28.0-ALPHA.1",
            "0.28.0-beta.1",
        ] {
            assert!(
                validate_release_version(AppChannel::Alpha, version).is_err(),
                "{version}"
            );
        }
    }
}
