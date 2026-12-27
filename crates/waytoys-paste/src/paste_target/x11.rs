//! Paste only after KWin restores both the original client and its keyboard focus.
use std::{
    sync::Arc,
    time::{Duration, Instant},
};
use waytoys_desktop::x11::{
    Display,
    x11rb::{
        connection::Connection,
        properties::WmClass,
        protocol::{
            Event,
            xkb::{ConnectionExt as _, ID},
            xproto::{
                Atom, AtomEnum, ChangeWindowAttributesAux, ConnectionExt as _, EventMask,
                KEY_PRESS_EVENT, KEY_RELEASE_EVENT, MapState, ModMask, Window,
            },
            xtest::ConnectionExt as _,
        },
    },
};
use waytoys_paste::Result;
use zbus::blocking::Proxy;

const CONTROL_L: u32 = 0xffe3;
const CONTROL_R: u32 = 0xffe4;

pub struct Target {
    display: Arc<Display>,
    active_atom: Atom,
    client: Window,
    focus: Window,
}

fn active(display: &Display, atom: Atom) -> Result<Window> {
    let property = display
        .conn
        .get_property(false, display.root(), atom, AtomEnum::WINDOW, 0, 1)?
        .reply()?;
    Ok(property.value32().and_then(|mut v| v.next()).unwrap_or(0))
}

fn excluded(class: &[u8]) -> bool {
    let app = String::from_utf8_lossy(class);
    super::excluded(&app)
        || matches!(
            app.as_ref(),
            "waytoys" | "waytoys-paste" | "waytoys-settings" | "waytoys-zones-settings"
        )
}

fn is_picker(class: &WmClass) -> bool {
    [class.class(), class.instance()]
        .into_iter()
        .any(|name| name == super::PICKER_APP_ID.as_bytes() || name == b"waytoys-paste")
}

// KGlobalAccel temporarily grabs the keyboard for Meta+V. Winit reports
// FocusOut even though X11 and KWin still point at the picker. Closing on
// that event races the next process, which must find the existing D-Bus name.
pub(super) fn picker_focused() -> Result<bool> {
    let display = Display::open().map_err(|e| e.to_string())?;
    let conn = &display.conn;
    let focus = conn.get_input_focus()?.reply()?.focus;
    if focus <= 1 || focus == display.root() {
        return Ok(false);
    }
    let atom = display
        .atom("_NET_ACTIVE_WINDOW")
        .map_err(|e| e.to_string())?;
    Ok(active(&display, atom)? == focus
        && WmClass::get(conn, focus)?
            .reply()?
            .as_ref()
            .is_some_and(is_picker))
}

fn keycodes(first: u8, stride: u8, keysyms: &[u32]) -> Option<(u8, u8)> {
    // Use the server's mapping, not evdev keycodes or a fixed X11 offset.
    if stride == 0 {
        return None;
    }
    let code = |symbol| {
        let index = keysyms
            .chunks(usize::from(stride))
            .position(|row| row[0] == symbol)?;
        first.checked_add(u8::try_from(index).ok()?)
    };
    Some((
        code(CONTROL_L).or_else(|| code(CONTROL_R))?,
        code(u32::from(b'v'))?,
    ))
}

impl Target {
    pub fn current() -> Result<Option<Self>> {
        let display = Display::open().map_err(|e| e.to_string())?;
        let conn = &display.conn;
        conn.xtest_get_version(2, 2)?.reply()?;
        if !conn.xkb_use_extension(1, 0)?.reply()?.supported {
            return Ok(None);
        }
        let active_atom = display
            .atom("_NET_ACTIVE_WINDOW")
            .map_err(|e| e.to_string())?;
        let client = active(&display, active_atom)?;
        let focus = conn.get_input_focus()?.reply()?.focus;
        if client <= 1 || client == display.root() || focus <= 1 || focus == display.root() {
            return Ok(None);
        }
        let Some(class) = WmClass::get(conn, client)?.reply()? else {
            return Ok(None);
        };
        if excluded(class.class()) || excluded(class.instance()) {
            return Ok(None);
        }
        let attributes = conn.get_window_attributes(client)?.reply()?;
        if attributes.override_redirect || attributes.map_state != MapState::VIEWABLE {
            return Ok(None);
        }
        // Some toolkits put the input focus on a child of the EWMH client.
        let mut ancestor = focus;
        while ancestor != client {
            ancestor = conn.query_tree(ancestor)?.reply()?.parent;
            if ancestor == 0 || ancestor == display.root() {
                return Ok(None);
            }
        }
        // A server can reuse an XID after the original window disappears.
        for window in [client, focus] {
            conn.change_window_attributes(
                window,
                &ChangeWindowAttributesAux::new().event_mask(EventMask::STRUCTURE_NOTIFY),
            )?
            .check()?;
            if client == focus {
                break;
            }
        }
        Ok(Some(Self {
            display,
            active_atom,
            client,
            focus,
        }))
    }

    pub fn paste(self, saver: &Proxy<'_>) -> Result<()> {
        let conn = &self.display.conn;
        let deadline = Instant::now() + Duration::from_millis(350);
        while Instant::now() < deadline {
            let window = active(&self.display, self.active_atom)?;
            if window == self.client && conn.get_input_focus()?.reply()?.focus == self.focus {
                return self.send_paste(saver);
            }
            // KWin may still advertise the picker XID after its destruction.
            // A missing class never authorizes input. Wait for the original
            // client, and stop immediately if a different app is activated.
            if window != 0
                && window != self.client
                && let Some(class) = WmClass::get(conn, window)?.reply_unchecked()?
                && !is_picker(&class)
            {
                return Ok(());
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        Ok(())
    }

    fn send_paste(&self, saver: &Proxy<'_>) -> Result<()> {
        let conn = &self.display.conn;
        let setup = conn.setup();
        let mapping = conn
            .get_keyboard_mapping(setup.min_keycode, setup.max_keycode - setup.min_keycode + 1)?
            .reply()?;
        let Some((ctrl, v)) = keycodes(
            setup.min_keycode,
            mapping.keysyms_per_keycode,
            &mapping.keysyms,
        ) else {
            return Ok(());
        };
        if saver.call::<_, _, bool>("GetActive", &())? {
            return Ok(());
        }
        let keys = conn.xkb_get_state(ID::USE_CORE_KBD.into())?.reply()?;
        let pressed = conn.query_keymap()?.reply()?.keys;
        if keys.base_mods != ModMask::default()
            || keys.latched_mods != ModMask::default()
            || keys.locked_mods.intersects(
                ModMask::SHIFT | ModMask::CONTROL | ModMask::M1 | ModMask::M4 | ModMask::M5,
            )
            || pressed[usize::from(v / 8)] & (1 << (v % 8)) != 0
            || active(&self.display, self.active_atom)? != self.client
            || conn.get_input_focus()?.reply()?.focus != self.focus
        {
            return Ok(());
        }
        while let Some(event) = conn.poll_for_event()? {
            if matches!(event, Event::DestroyNotify(_) | Event::UnmapNotify(_)) {
                return Ok(());
            }
        }
        // Queue releases before checking any replies, so a failed key press
        // cannot leave a synthetic modifier held down.
        let fake = |kind, key| conn.xtest_fake_input(kind, key, 0, self.display.root(), 0, 0, 0);
        let chord = [
            fake(KEY_PRESS_EVENT, ctrl)?,
            fake(KEY_PRESS_EVENT, v)?,
            fake(KEY_RELEASE_EVENT, v)?,
            fake(KEY_RELEASE_EVENT, ctrl)?,
        ];
        for request in chord {
            request.check()?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_the_servers_unshifted_keys_and_skips_incomplete_maps() {
        let map = [0x73, 0x53, 0x76, 0x56, 0xffe4, 0, 0xffe3, 0];
        assert_eq!(keycodes(18, 2, &map), Some((21, 19)));
        assert_eq!(keycodes(18, 2, &map[..6]), Some((20, 19)));
        assert_eq!(keycodes(18, 2, &map[..4]), None);
        assert_eq!(keycodes(18, 2, &[0xffe3, 0, 0x73, 0x76]), None);
        assert_eq!(keycodes(18, 0, &[]), None);
    }

    #[test]
    fn excludes_shell_and_waytoys_windows_but_not_other_applications() {
        assert!(excluded(b"org.waytoys.Paste"));
        assert!(excluded(b"waytoys-settings"));
        assert!(excluded(b"org.kde.plasmashell"));
        assert!(!excluded(b"org.waytoys.PasteProbe"));
    }
}
