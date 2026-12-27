//! Session selection and native desktop connections shared by the frontends.
pub mod clipboard;
pub mod x11;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Session {
    X11,
    Wayland,
}

impl Session {
    pub fn current() -> Result<Self, String> {
        Self::detect(
            std::env::var("XDG_SESSION_TYPE").ok().as_deref(),
            std::env::var_os("WAYLAND_DISPLAY").is_some_and(|v| !v.is_empty()),
            std::env::var_os("DISPLAY").is_some_and(|v| !v.is_empty()),
        )
    }

    /// Call before registering a GUI instance or opening any connections.
    /// Iced's winit event loop prefers either Wayland variable over DISPLAY,
    /// even when the selected session is X11. Re-exec only that GUI with a
    /// clean environment, without mutating process-global state in Rust.
    pub fn prepare_iced() -> Result<(), String> {
        use std::os::unix::process::CommandExt;

        let wayland = ["WAYLAND_DISPLAY", "WAYLAND_SOCKET"];
        if Self::current()? == Self::X11
            && wayland
                .iter()
                .any(|key| std::env::var_os(key).is_some_and(|v| !v.is_empty()))
        {
            let mut gui =
                std::process::Command::new(std::env::current_exe().map_err(|e| e.to_string())?);
            gui.args(std::env::args_os().skip(1));
            for key in wayland {
                gui.env_remove(key);
            }
            return Err(format!("X11 창을 시작하지 못했습니다: {}", gui.exec()));
        }
        Ok(())
    }

    fn detect(kind: Option<&str>, wayland: bool, x11: bool) -> Result<Self, String> {
        match kind {
            Some("x11") if x11 => Ok(Self::X11),
            Some("wayland") if wayland => Ok(Self::Wayland),
            Some("x11" | "wayland") => {
                Err("선택한 데스크톱 세션의 연결 환경 변수가 없습니다".into())
            }
            _ if wayland => Ok(Self::Wayland),
            _ if x11 => Ok(Self::X11),
            _ => Err("X11 또는 Wayland 데스크톱 세션이 필요합니다".into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::Session;
    #[test]
    fn session_type_wins_over_stale_or_xwayland_display() {
        assert_eq!(Session::detect(Some("x11"), true, true), Ok(Session::X11));
        assert_eq!(
            Session::detect(Some("wayland"), true, true),
            Ok(Session::Wayland)
        );
        assert!(Session::detect(Some("wayland"), false, true).is_err());
        assert_eq!(Session::detect(None, false, true), Ok(Session::X11));
        assert!(Session::detect(None, false, false).is_err());
    }

    #[test]
    fn iced_reexec_only_clears_wayland_variables_on_x11() {
        const CHILD: &str = "WAYTOYS_TEST_ICED_SESSION";
        if let Ok(kind) = std::env::var(CHILD) {
            Session::prepare_iced().unwrap();
            assert_eq!(std::env::var("DISPLAY").unwrap(), ":123");
            assert_eq!(std::env::var("XDG_SESSION_TYPE").unwrap(), kind);
            for key in ["WAYLAND_DISPLAY", "WAYLAND_SOCKET"] {
                assert_eq!(std::env::var_os(key).is_some(), kind == "wayland");
            }
            return;
        }
        for kind in ["x11", "wayland"] {
            let child = std::process::Command::new(std::env::current_exe().unwrap())
                .args([
                    "--exact",
                    "tests::iced_reexec_only_clears_wayland_variables_on_x11",
                ])
                .env(CHILD, kind)
                .env("XDG_SESSION_TYPE", kind)
                .env("DISPLAY", ":123")
                .env("WAYLAND_DISPLAY", "waytoys-test")
                .env("WAYLAND_SOCKET", "99")
                .output()
                .unwrap();
            assert!(child.status.success(), "{child:?}");
            assert!(String::from_utf8_lossy(&child.stdout).contains("1 passed"));
        }
    }
}
