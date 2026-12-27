mod wayland;
mod x11;

use waytoys_desktop::Session;
use waytoys_paste::Result;
use zbus::blocking::{Connection, Proxy};

pub const PICKER_APP_ID: &str = "org.waytoys.Paste";

pub fn picker_has_x11_focus() -> bool {
    Session::current() == Ok(Session::X11) && x11::picker_focused().unwrap_or(false)
}

fn excluded(app: &str) -> bool {
    matches!(
        app,
        PICKER_APP_ID | "org.waytoys.Waytoys" | "plasmashell" | "org.kde.plasmashell"
    )
}

pub enum PasteTarget {
    Wayland(wayland::Target),
    X11(x11::Target),
}

impl PasteTarget {
    pub fn current() -> Result<Option<Self>> {
        match Session::current()? {
            Session::Wayland => Ok(wayland::Target::current()?.map(Self::Wayland)),
            Session::X11 => Ok(x11::Target::current()?.map(Self::X11)),
        }
    }

    pub fn paste(self, bus: &Connection) -> Result<()> {
        let saver = Proxy::new(
            bus,
            "org.freedesktop.ScreenSaver",
            "/ScreenSaver",
            "org.freedesktop.ScreenSaver",
        )?;
        if saver.call::<_, _, bool>("GetActive", &())? {
            return Ok(());
        }
        match self {
            Self::Wayland(target) => target.paste(),
            Self::X11(target) => target.paste(&saver),
        }
    }
}
