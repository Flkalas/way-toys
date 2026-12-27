use crate::zones;
use std::{
    collections::{BTreeMap, BTreeSet},
    io::Write,
    sync::Arc,
    time::{Duration, Instant},
};
use waytoys_desktop::x11::{
    Display,
    x11rb::{
        connection::Connection as _,
        protocol::{
            Event,
            xinput::{ConnectionExt as _, EventMask, XIEventMask},
            xproto::ConnectionExt as _,
        },
    },
};
use zbus::blocking::{Connection, Proxy};

const ZONES_SCRIPT: &str = "waytoys-x11-zones";
const RESTORE_SCRIPT: &str = "waytoys-x11-restore";

pub struct Bridge {
    display: Arc<Display>,
    connection: Connection,
    pub epoch: String,
    pub owner: String,
    pub screens: Vec<zones::Output>,
    pub restore: Option<Opacity>,
    keys: BTreeMap<u32, u32>,
    input: InputState,
    _file: tempfile::NamedTempFile,
}
#[derive(serde::Deserialize)]
pub struct Input {
    #[serde(flatten)]
    pub event: zones::Event,
    pub app: String,
    #[serde(rename = "desktopFile")]
    pub desktop_file: String,
    pub screens: Vec<zones::Output>,
    pub opacity: Option<Opacity>,
}

#[derive(serde::Serialize, serde::Deserialize)]
pub struct Opacity {
    id: String,
    original: f64,
    #[serde(skip_serializing)]
    pub held: bool,
}

/// Pin both calls to the same KWin instance. The returned file keeps the
/// source alive while the script is in use.
fn run_script(
    connection: &Connection,
    owner: &str,
    name: &str,
    source: &str,
) -> Result<tempfile::NamedTempFile, Box<dyn std::error::Error>> {
    let mut file = tempfile::NamedTempFile::new()?;
    file.write_all(source.as_bytes())?;
    file.flush()?;
    let scripting = Proxy::new(connection, owner, "/Scripting", "org.kde.kwin.Scripting")?;
    let _: bool = scripting.call("unloadScript", &(name,))?;
    let id: i32 = scripting.call(
        "loadScript",
        &(file.path().to_str().ok_or("invalid script path")?, name),
    )?;
    if id < 0 {
        return Err("KWin X11 스크립트를 불러오지 못했습니다".into());
    }
    let script = Proxy::new(
        connection,
        owner,
        format!("/Scripting/Script{id}"),
        "org.kde.kwin.Script",
    )?;
    let result: Result<(), _> = script.call("run", &());
    if result.is_err() || name == RESTORE_SCRIPT {
        let _: bool = scripting.call("unloadScript", &(name,))?;
    }
    result?;
    Ok(file)
}

/// Keep RandR names as layout keys. A KWin screen can contain multiple
/// RandR monitors, so intersect its usable area with this monitor only.
fn work_area([x, y, w, h]: [i32; 4], screens: &[zones::Output]) -> Option<[i32; 4]> {
    let screen = screens.iter().find(|screen| {
        let [sx, sy, sw, sh] = screen.geometry;
        x >= sx && y >= sy && x + w <= sx + sw && y + h <= sy + sh
    })?;
    let [ax, ay, aw, ah] = screen.zone_area();
    let left = ax.max(x);
    let top = ay.max(y);
    let right = (ax + aw).min(x + w);
    let bottom = (ay + ah).min(y + h);
    (right > left && bottom > top).then_some([left, top, right - left, bottom - top])
}

impl Bridge {
    pub fn start(connection: &Connection) -> Result<Self, String> {
        let create = (|| -> Result<Self, Box<dyn std::error::Error>> {
            let display = Display::open()?;
            let version = display.conn.xinput_xi_query_version(2, 1)?.reply()?;
            if (version.major_version, version.minor_version) < (2, 1) {
                return Err("X11 Zones에는 XInput 2.1 이상이 필요합니다".into());
            }
            display
                .conn
                .xinput_xi_select_events(
                    display.root(),
                    &[EventMask {
                        deviceid: 1,
                        mask: vec![
                            XIEventMask::RAW_KEY_PRESS
                                | XIEventMask::RAW_KEY_RELEASE
                                | XIEventMask::RAW_BUTTON_PRESS
                                | XIEventMask::RAW_BUTTON_RELEASE,
                        ],
                    }],
                )?
                .check()?;
            let setup = display.conn.setup();
            let mapping = display
                .conn
                .get_keyboard_mapping(setup.min_keycode, setup.max_keycode - setup.min_keycode + 1)?
                .reply()?;
            let keys: BTreeMap<_, _> = mapping
                .keysyms
                .chunks(usize::from(mapping.keysyms_per_keycode))
                .enumerate()
                .map(|(index, syms)| (u32::from(setup.min_keycode) + index as u32, syms[0]))
                .collect();
            let pressed = display.conn.query_keymap()?.reply()?.keys;
            let mut input = InputState::default();
            for (&code, &symbol) in &keys {
                if pressed[code as usize / 8] & (1 << (code % 8)) != 0 {
                    input.key(symbol, true);
                }
            }
            let bus = Proxy::new(
                connection,
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
            )?;
            let owner: String = bus.call("GetNameOwner", &("org.kde.KWin",))?;
            let epoch = format!(
                "x11-{}",
                std::fs::read_to_string("/proc/sys/kernel/random/uuid")?.trim()
            );
            let source = format!(
                "const epoch = {};\n{}",
                serde_json::to_string(&epoch)?,
                include_str!("../../../kwin/x11/zones.js")
            );
            let file = run_script(connection, &owner, ZONES_SCRIPT, &source)?;
            Ok(Self {
                display,
                connection: connection.clone(),
                epoch,
                owner,
                screens: vec![],
                restore: None,
                keys,
                input,
                _file: file,
            })
        })();
        create.map_err(|e| e.to_string())
    }
    pub fn outputs(&self) -> Result<Vec<zones::Output>, String> {
        self.display.check_compositor().map_err(|e| e.to_string())?;
        self.display
            .outputs()
            .map(|outputs| {
                outputs
                    .into_iter()
                    .map(|o| {
                        let geometry = [
                            i32::from(o.x),
                            i32::from(o.y),
                            i32::from(o.width),
                            i32::from(o.height),
                        ];
                        zones::Output {
                            name: o.name,
                            geometry,
                            work_area: work_area(geometry, &self.screens),
                        }
                    })
                    .collect()
            })
            .map_err(|e| e.to_string())
    }
    pub fn healthy(&self) -> Result<bool, String> {
        let check = (|| -> Result<bool, zbus::Error> {
            let bus = Proxy::new(
                &self.connection,
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
            )?;
            let owner: String = bus.call("GetNameOwner", &("org.kde.KWin",))?;
            if owner != self.owner {
                return Ok(false);
            }
            let scripting = Proxy::new(
                &self.connection,
                "org.kde.KWin",
                "/Scripting",
                "org.kde.kwin.Scripting",
            )?;
            scripting.call("isScriptLoaded", &(ZONES_SCRIPT,))
        })();
        check.map_err(|e| e.to_string())
    }
    pub fn drain_input(&mut self) -> Result<(), String> {
        // A round trip places all preceding input in this connection's event
        // queue, even when KWin's native move owns the keyboard/pointer grab.
        self.display
            .conn
            .get_input_focus()
            .map_err(|e| e.to_string())?
            .reply()
            .map_err(|e| e.to_string())?;
        while let Some(event) = self
            .display
            .conn
            .poll_for_event()
            .map_err(|e| e.to_string())?
        {
            match event {
                Event::XinputRawKeyPress(e) => self
                    .input
                    .key(*self.keys.get(&e.detail).unwrap_or(&0), true),
                Event::XinputRawKeyRelease(e) => self
                    .input
                    .key(*self.keys.get(&e.detail).unwrap_or(&0), false),
                Event::XinputRawButtonPress(e) if e.detail == 1 => self.input.button(true),
                Event::XinputRawButtonRelease(e) if e.detail == 1 => self.input.button(false),
                _ => {}
            }
        }
        Ok(())
    }
    pub fn drag_input(&mut self, event: &zones::Event) -> Result<(bool, bool, bool), String> {
        self.drain_input()?;
        Ok(self.input.sample(event.kind != "update"))
    }
}

/// Only Shift, Ctrl, Escape and the left-button transition are retained. Text
/// keys are ignored. Remember release modifiers so a fast Shift release cannot
/// turn a completed zone drop into a normal move.
#[derive(Default)]
struct InputState {
    pressed: BTreeSet<u32>,
    left: bool,
    cancelled: bool,
    released: Option<(Instant, (bool, bool, bool))>,
}
impl InputState {
    fn key(&mut self, symbol: u32, down: bool) {
        if matches!(symbol, 0xffe1..=0xffe4) {
            if down {
                self.pressed.insert(symbol);
            } else {
                self.pressed.remove(&symbol);
            }
        }
        if symbol == 0xff1b && down && self.left {
            self.cancelled = true;
        }
    }
    fn button(&mut self, down: bool) {
        if down {
            self.cancelled = false;
            self.released = None;
        } else {
            self.released = Some((Instant::now(), self.current()));
        }
        self.left = down;
    }
    fn current(&self) -> (bool, bool, bool) {
        (
            self.pressed.contains(&0xffe1) || self.pressed.contains(&0xffe2),
            self.pressed.contains(&0xffe3) || self.pressed.contains(&0xffe4),
            self.left && self.cancelled,
        )
    }
    fn sample(&mut self, finished: bool) -> (bool, bool, bool) {
        // A queued update can arrive after button-up but before KWin's
        // drop. Reading live keys there would erase the Ctrl range anchor.
        // Limit unrelated clicks to KWin's reply deadline and consume the
        // snapshot on drop/cancel, never on idle drains.
        let released = if finished {
            self.released.take()
        } else {
            self.released
        };
        match released {
            Some((at, state)) if at.elapsed() <= Duration::from_millis(150) => state,
            _ => self.current(),
        }
    }
}

impl Drop for Bridge {
    fn drop(&mut self) {
        if let Ok(p) = Proxy::new(
            &self.connection,
            self.owner.as_str(),
            "/Scripting",
            "org.kde.kwin.Scripting",
        ) {
            let _: Result<bool, _> = p.call("unloadScript", &(ZONES_SCRIPT,));
            // An unload disconnects the timer and finish signal. If it
            // interrupts a move, restore only the window and value we own.
            if let Some(opacity) = self.restore.take() {
                let source = format!(
                    "const saved = {};\n{}",
                    serde_json::json!(opacity),
                    include_str!("../../../kwin/x11/restore.js")
                );
                if let Err(error) =
                    run_script(&self.connection, &self.owner, RESTORE_SCRIPT, &source)
                {
                    eprintln!("X11 창 불투명도 복구 실패: {error}");
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{InputState, work_area, zones};

    #[test]
    fn work_areas_follow_geometry_and_clip_to_split_monitors() {
        let screens = [
            zones::Output {
                name: "DP-1".into(),
                geometry: [1000, 50, 800, 600],
                work_area: Some([1040, 50, 760, 600]),
            },
            zones::Output {
                name: "HDMI-1".into(),
                geometry: [0, 0, 1000, 700],
                work_area: Some([0, 48, 1000, 652]),
            },
        ];
        assert_eq!(
            work_area([0, 0, 1000, 700], &screens),
            Some([0, 48, 1000, 652])
        );
        assert_eq!(
            work_area([1000, 50, 400, 600], &screens),
            Some([1040, 50, 360, 600])
        );
        assert_eq!(
            work_area([1400, 50, 400, 600], &screens),
            Some([1400, 50, 400, 600])
        );
        assert_eq!(work_area([1800, 0, 800, 600], &screens), None);
        assert_eq!(work_area([1000, 50, 800, 600], &[]), None);
    }
    #[test]
    fn escape_is_retained_after_release_and_reset_for_the_next_drag() {
        let mut state = InputState::default();
        state.button(true);
        state.key(0xffe1, true);
        state.key(0xff1b, true);
        state.key(0xff1b, false);
        state.button(false);
        state.key(0xffe1, false);
        assert_eq!(state.sample(true), (true, false, true));
        state.button(true);
        assert_eq!(state.sample(false), (false, false, false));
    }
    #[test]
    fn release_modifiers_distinguish_drop_from_shift_released_before_drop() {
        let mut state = InputState::default();
        state.button(true);
        state.key(0xffe1, true);
        state.button(false);
        state.key(0xffe1, false);
        assert_eq!(state.sample(true), (true, false, false));
        state.button(true);
        state.key(0xffe1, true);
        state.key(0xffe1, false);
        state.button(false);
        assert_eq!(state.sample(true), (false, false, false));
    }
    #[test]
    fn queued_updates_preserve_the_control_range_through_drop() {
        let mut state = InputState::default();
        state.button(true);
        state.key(0xffe1, true);
        state.key(0xffe4, true);
        assert_eq!(state.sample(false), (true, true, false));
        state.button(false);
        state.key(0xffe4, false);
        assert_eq!(state.sample(false), (true, true, false));
        state.key(0xffe1, false);
        assert_eq!(state.sample(false), (true, true, false));
        assert_eq!(state.sample(true), (true, true, false));
        assert_eq!(state.sample(false), (false, false, false));
    }
    #[test]
    fn releasing_control_before_mouse_up_ends_the_range() {
        let mut state = InputState::default();
        state.button(true);
        state.key(0xffe2, true);
        state.key(0xffe3, true);
        state.key(0xffe3, false);
        state.button(false);
        state.key(0xffe2, false);
        assert_eq!(state.sample(false), (true, false, false));
        assert_eq!(state.sample(true), (true, false, false));
    }
    #[test]
    fn stale_clicks_do_not_override_live_modifier_state() {
        let mut state = InputState::default();
        state.button(true);
        state.key(0xffe1, true);
        state.button(false);
        state.key(0xffe1, false);
        state.released.as_mut().unwrap().0 -= super::Duration::from_secs(1);
        assert_eq!(state.sample(false), (false, false, false));
        assert_eq!(state.sample(true), (false, false, false));
    }
}
