use std::{
    fs::DirBuilder,
    io::{self, Write},
    os::unix::fs::DirBuilderExt,
    path::{Path, PathBuf},
};
use tempfile::NamedTempFile;
use waytoys_capture::CaptureSettings;
use waytoys_core::{Paths, RuntimeStatus};

pub fn auto_save(runtime: Option<&str>, png: &[u8]) -> Result<Option<PathBuf>, String> {
    // The shortcut can run without the tray. With a runtime, honor its --app-config-dir.
    let paths = match runtime {
        Some(status) => {
            serde_json::from_str::<RuntimeStatus>(status)
                .map_err(|e| format!("캡처 설정 경로를 읽지 못했습니다: {e}"))?
                .paths
        }
        None => Paths::resolve(None, None)?,
    };
    let (_, settings) = CaptureSettings::open(&paths.app)?;
    if !settings.auto_save {
        return Ok(None);
    }
    let directory = settings.save_directory()?;
    let timestamp = jiff::ZonedDateTime::now()
        .strftime("%Y-%m-%d_%H-%M-%S")
        .to_string();
    write_png(&directory, &timestamp, png)
        .map(Some)
        .map_err(|e| format!("{} · {e}", directory.display()))
}

fn write_png(directory: &Path, timestamp: &str, png: &[u8]) -> io::Result<PathBuf> {
    DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(directory)?;
    // Publish only a complete image. A competing writer or a symlink at the
    // destination must never be overwritten, even between checking and saving.
    let mut file = NamedTempFile::new_in(directory)?;
    file.write_all(png)?;
    file.as_file().sync_all()?;
    let mut path = directory.join(format!("{timestamp}.png"));
    let mut number = 1_u64;
    loop {
        match file.persist_noclobber(&path) {
            Ok(_) => return Ok(path),
            Err(e) if e.error.kind() == io::ErrorKind::AlreadyExists => {
                file = e.file;
                number += 1;
                path = directory.join(format!("{timestamp}_{number}.png"));
            }
            Err(e) => return Err(e.error),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs, os::unix::fs::PermissionsExt};

    #[test]
    fn same_second_captures_preserve_existing_files_and_leave_no_temporary_files() {
        let tmp = tempfile::tempdir().unwrap();
        let directory = tmp.path().join("사진/테스트 폴더");
        let stamp = "2026-12-27_16-24-00";
        for (name, bytes) in [
            ("2026-12-27_16-24-00.png", b"one"),
            ("2026-12-27_16-24-00_2.png", b"two"),
            ("2026-12-27_16-24-00_3.png", b"new"),
        ] {
            let path = write_png(&directory, stamp, bytes).unwrap();
            assert_eq!(path, directory.join(name));
            assert_eq!(fs::read(&path).unwrap(), bytes);
            assert_eq!(fs::metadata(&path).unwrap().permissions().mode() & 0o077, 0);
        }
        assert_eq!(fs::read_dir(&directory).unwrap().count(), 3);
        assert_eq!(
            fs::read(directory.join(format!("{stamp}.png"))).unwrap(),
            b"one"
        );
    }

    #[test]
    fn a_file_blocking_the_directory_is_preserved() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("occupied");
        fs::write(&path, b"original").unwrap();
        assert!(write_png(&path, "test", b"image").is_err());
        assert_eq!(fs::read(&path).unwrap(), b"original");
    }
}
