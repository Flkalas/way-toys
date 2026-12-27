//! Capture preferences shared by the settings window and the standalone shortcut.
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use waytoys_core::storage::JsonStore;

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct CaptureSettings {
    pub auto_save: bool,
    pub directory: Option<PathBuf>,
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
    fn disabled_until_enabled_and_directory_survives_toggling() {
        let app = tempfile::tempdir().unwrap();
        let (mut store, mut settings) = CaptureSettings::open(app.path()).unwrap();
        assert_eq!(settings, CaptureSettings::default());
        assert!(!settings.auto_save);
        assert!(!app.path().join("capture.json").exists());
        let directory = app.path().join("선택한 폴더");
        settings.directory = Some(directory.clone());
        settings.auto_save = true;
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
    fn relative_paths_cannot_redirect_screenshots_to_the_working_directory() {
        let settings = CaptureSettings {
            auto_save: true,
            directory: Some("relative".into()),
        };
        assert!(settings.save_directory().is_err());
    }
}
