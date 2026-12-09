use std::{
    collections::HashMap,
    time::{Duration, Instant},
};
use wayland_client::{
    Connection, Dispatch, EventQueue, QueueHandle,
    globals::{GlobalListContents, registry_queue_init},
    protocol::{wl_keyboard::KeyState, wl_registry},
};
use wayland_protocols_plasma::{
    fake_input::client::org_kde_kwin_fake_input::{self, OrgKdeKwinFakeInput},
    keystate::client::org_kde_kwin_keystate::{self, Key, OrgKdeKwinKeystate},
    plasma_window_management::client::{org_kde_plasma_window, org_kde_plasma_window_management},
};
use waytoys_desktop::Session;
use waytoys_paste::Result;
use zbus::blocking::Proxy;

pub const PICKER_APP_ID: &str = "org.waytoys.Paste";
const KEY_LEFTCTRL: u32 = 29;
const KEY_V: u32 = 47;

#[derive(Default)]
struct Window {
    app_id: String,
    active: bool,
}

#[derive(Default)]
struct Focus {
    windows: HashMap<String, Window>,
    modifiers: u32,
}
impl Focus {
    fn active(&self) -> Option<(&str, &Window)> {
        let mut active = self.windows.iter().filter(|(_, window)| window.active);
        let (id, window) = active.next()?;
        active.next().is_none().then_some((id.as_str(), window))
    }
}

pub struct PasteTarget {
    queue: EventQueue<Focus>,
    focus: Focus,
    keyboard: OrgKdeKwinFakeInput,
    target: String,
}
impl PasteTarget {
    pub fn current() -> Result<Option<Self>> {
        if Session::current()? != Session::Wayland {
            return Ok(None);
        }
        let connection = Connection::connect_to_env()?;
        let (globals, mut queue) = registry_queue_init(&connection)?;
        let handle = queue.handle();
        let _windows: org_kde_plasma_window_management::OrgKdePlasmaWindowManagement =
            globals.bind(&handle, 13..=18, ())?;
        let keys: OrgKdeKwinKeystate = globals.bind(&handle, 5..=5, ())?;
        let keyboard: OrgKdeKwinFakeInput = globals.bind(&handle, 4..=5, ())?;
        keyboard.authenticate(
            "Waytoys Clipboard".into(),
            "Paste the selected clipboard entry".into(),
        );
        keys.fetchStates();
        let mut focus = Focus::default();
        // Window announcements arrive before the state requested for each window.
        queue.roundtrip(&mut focus)?;
        queue.roundtrip(&mut focus)?;
        let Some((target, window)) = focus.active() else {
            return Ok(None);
        };
        if matches!(
            window.app_id.as_str(),
            PICKER_APP_ID | "org.waytoys.Waytoys" | "plasmashell" | "org.kde.plasmashell"
        ) {
            return Ok(None);
        }
        Ok(Some(Self {
            target: target.to_owned(),
            queue,
            focus,
            keyboard,
        }))
    }

    pub fn paste(mut self, bus: &zbus::blocking::Connection) -> Result<()> {
        let saver = Proxy::new(
            bus,
            "org.freedesktop.ScreenSaver",
            "/ScreenSaver",
            "org.freedesktop.ScreenSaver",
        )?;
        if saver.call::<_, _, bool>("GetActive", &())? {
            return Ok(());
        }
        let deadline = Instant::now() + Duration::from_millis(350);
        while Instant::now() < deadline {
            self.queue.roundtrip(&mut self.focus)?;
            if let Some((id, window)) = self.focus.active() {
                if id == self.target {
                    if self.focus.modifiers == 0 {
                        self.keyboard
                            .keyboard_key(KEY_LEFTCTRL, KeyState::Pressed as u32);
                        self.keyboard.keyboard_key(KEY_V, KeyState::Pressed as u32);
                        self.keyboard.keyboard_key(KEY_V, KeyState::Released as u32);
                        self.keyboard
                            .keyboard_key(KEY_LEFTCTRL, KeyState::Released as u32);
                        self.queue.roundtrip(&mut self.focus)?;
                    }
                    return Ok(());
                }
                if window.app_id != PICKER_APP_ID {
                    return Ok(());
                }
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        Ok(())
    }
}

impl Dispatch<org_kde_plasma_window_management::OrgKdePlasmaWindowManagement, ()> for Focus {
    fn event(
        state: &mut Self,
        manager: &org_kde_plasma_window_management::OrgKdePlasmaWindowManagement,
        event: org_kde_plasma_window_management::Event,
        _: &(),
        _: &Connection,
        handle: &QueueHandle<Self>,
    ) {
        if let org_kde_plasma_window_management::Event::WindowWithUuid { uuid, .. } = event {
            state.windows.insert(uuid.clone(), Window::default());
            manager.get_window_by_uuid(uuid.clone(), handle, uuid);
        }
    }
}

impl Dispatch<org_kde_plasma_window::OrgKdePlasmaWindow, String> for Focus {
    fn event(
        state: &mut Self,
        window: &org_kde_plasma_window::OrgKdePlasmaWindow,
        event: org_kde_plasma_window::Event,
        id: &String,
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        use org_kde_plasma_window::Event;
        if let Some(status) = state.windows.get_mut(id) {
            match event {
                Event::AppIdChanged { app_id } => status.app_id = app_id,
                Event::StateChanged { flags } => {
                    status.active =
                        flags & org_kde_plasma_window_management::State::Active as u32 != 0;
                }
                Event::Unmapped => {
                    state.windows.remove(id);
                    window.destroy();
                }
                _ => {}
            }
        }
    }
}

impl Dispatch<OrgKdeKwinKeystate, ()> for Focus {
    fn event(
        focus: &mut Self,
        _: &OrgKdeKwinKeystate,
        event: org_kde_kwin_keystate::Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        if let org_kde_kwin_keystate::Event::StateChanged { key, state } = event
            && (Key::Alt as u32..=Key::Altgr as u32).contains(&key)
        {
            if state == org_kde_kwin_keystate::State::Unlocked as u32 {
                focus.modifiers &= !(1 << key);
            } else {
                focus.modifiers |= 1 << key;
            }
        }
    }
}

impl Dispatch<wl_registry::WlRegistry, GlobalListContents> for Focus {
    fn event(
        _: &mut Self,
        _: &wl_registry::WlRegistry,
        _: wl_registry::Event,
        _: &GlobalListContents,
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
    }
}

wayland_client::delegate_noop!(Focus: ignore org_kde_kwin_fake_input::OrgKdeKwinFakeInput);
