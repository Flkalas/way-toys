use std::{
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
};
use waytoys_capture::CaptureSettings;
use waytoys_core::storage::JsonStore;

pub(super) struct CapturePage {
    pub settings: CaptureSettings,
    pub directory: Result<PathBuf, String>,
    pub error: Option<String>,
    store: Option<JsonStore<CaptureSettings>>,
    chooser: Option<Child>,
}

impl CapturePage {
    pub fn open(app: &Path) -> Self {
        let (store, settings, error) = match CaptureSettings::open(app) {
            Ok((store, settings)) => (Some(store), settings, None),
            // A malformed file prevents saving. Show that actual state in the disabled control.
            Err(error) => (
                None,
                CaptureSettings {
                    auto_save: false,
                    directory: None,
                },
                Some(error),
            ),
        };
        Self {
            directory: settings.save_directory(),
            settings,
            store,
            error,
            chooser: None,
        }
    }

    pub fn choosing(&self) -> bool {
        self.chooser.is_some()
    }

    pub fn editable(&self) -> bool {
        self.store.is_some() && !self.choosing()
    }

    pub fn change(&mut self, edit: impl FnOnce(&mut CaptureSettings)) {
        let Some(store) = &mut self.store else { return };
        let mut next = self.settings.clone();
        edit(&mut next);
        match store.save(&next) {
            Ok(()) => {
                self.directory = next.save_directory();
                self.settings = next;
                self.error = None;
            }
            Err(error) => self.error = Some(error),
        }
    }

    pub fn choose(&mut self) {
        if !self.editable() {
            return;
        }
        let start = self
            .directory
            .as_deref()
            .ok()
            .and_then(|path| path.ancestors().find(|p| p.is_dir()))
            .unwrap_or(Path::new("/"));
        match Command::new("kdialog")
            .args(["--title", "캡처 저장 폴더 선택", "--getexistingdirectory"])
            .arg(start)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .spawn()
        {
            Ok(child) => self.chooser = Some(child),
            Err(e) => {
                self.error = Some(format!(
                    "폴더 선택 창을 열 수 없습니다. kdialog 설치를 확인하세요. {e}"
                ))
            }
        }
    }

    pub fn poll(&mut self) {
        let Some(mut child) = self.chooser.take() else {
            return;
        };
        match child.try_wait() {
            Ok(None) => self.chooser = Some(child),
            Ok(Some(status)) if status.code() == Some(1) => {} // Cancel
            Ok(Some(status)) if status.success() => {
                let path = child
                    .wait_with_output()
                    .ok()
                    .and_then(|output| String::from_utf8(output.stdout).ok())
                    .map(|s| PathBuf::from(s.strip_suffix('\n').unwrap_or(&s)));
                if let Some(path) = path.filter(|p| p.is_absolute() && p.is_dir()) {
                    self.change(|settings| settings.directory = Some(path));
                } else {
                    self.error = Some("선택한 폴더를 확인할 수 없습니다".into());
                }
            }
            _ => self.error = Some("폴더 선택 창을 실행하지 못했습니다".into()),
        }
    }
}

impl Drop for CapturePage {
    fn drop(&mut self) {
        if let Some(child) = &mut self.chooser {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}
