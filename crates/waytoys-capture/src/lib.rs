//! Capture preferences shared by the settings window and the standalone shortcut.
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use waytoys_core::storage::JsonStore;

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct CaptureSettings {
    pub auto_save: bool,
    pub directory: Option<PathBuf>,
}

impl Default for CaptureSettings {
    fn default() -> Self {
        Self {
            auto_save: true,
            directory: None,
        }
    }
}

impl CaptureSettings {
    pub fn open(app: &Path) -> Result<(JsonStore<Self>, Self), String> {
        JsonStore::open(app.join("capture.json"))
    }

    pub fn save_directory(&self) -> Result<PathBuf, String> {
        let path = match &self.directory {
            Some(path) => path.clone(),
            None => dirs::picture_dir()
                .or_else(|| dirs::home_dir().map(|home| home.join("Pictures")))
                .ok_or("기본 사진 폴더를 찾을 수 없습니다. 저장 폴더를 선택하세요")?
                .join("Screenshots"),
        };
        if !path.is_absolute() {
            return Err("캡처 저장 폴더는 절대 경로여야 합니다".into());
        }
        Ok(path)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn enabled_by_default_and_explicit_opt_out_preserves_directory() {
        let app = tempfile::tempdir().unwrap();
        let (mut store, mut settings) = CaptureSettings::open(app.path()).unwrap();
        assert!(settings.auto_save);
        assert_eq!(settings.directory, None);
        assert!(!app.path().join("capture.json").exists());
        let directory = app.path().join("선택한 폴더");
        settings.directory = Some(directory.clone());
        store.save(&settings).unwrap();
        assert_eq!(CaptureSettings::open(app.path()).unwrap().1, settings);
        settings.auto_save = false;
        store.save(&settings).unwrap();
        let (_, reloaded) = CaptureSettings::open(app.path()).unwrap();
        assert!(!reloaded.auto_save);
        assert_eq!(reloaded.save_directory().unwrap(), directory);
        assert!(!directory.exists());
    }

    #[test]
    fn omitted_flag_uses_default_without_changing_directory() {
        let settings: CaptureSettings =
            serde_json::from_str(r#"{"directory":"/tmp/선택한 폴더"}"#).unwrap();
        assert!(settings.auto_save);
        assert_eq!(
            settings.save_directory().unwrap(),
            Path::new("/tmp/선택한 폴더")
        );
        assert!(serde_json::from_str::<CaptureSettings>(r#"{"auto_save":"false"}"#).is_err());
    }

    #[test]
    fn relative_paths_cannot_redirect_screenshots_to_the_working_directory() {
        let settings = CaptureSettings {
            auto_save: true,
            directory: Some("relative".into()),
        };
        assert!(settings.save_directory().is_err());
    }
}
