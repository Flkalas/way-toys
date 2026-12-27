//! Bounded X11 clipboard reads, including ICCCM incremental transfers.
use crate::x11::Display;
use std::{
    error::Error,
    time::{Duration, Instant},
};
use x11rb::{
    CURRENT_TIME, NONE,
    connection::Connection,
    protocol::{
        Event,
        xproto::{
            Atom, AtomEnum, ConnectionExt as _, CreateWindowAux, EventMask, GetPropertyReply,
            Property, PropertyNotifyEvent, Window, WindowClass,
        },
    },
};

type Result<T> = std::result::Result<T, Box<dyn Error + Send + Sync>>;

fn new_value(event: &PropertyNotifyEvent, window: Window, property: Atom) -> bool {
    event.window == window && event.atom == property && event.state == Property::NEW_VALUE
}

#[derive(Default)]
struct Transfer {
    incremental: bool,
    data_type: Option<Atom>,
    bytes: Vec<u8>,
}

impl Transfer {
    fn receive(
        &mut self,
        reply: GetPropertyReply,
        incr: Atom,
        format: u8,
        limit: usize,
    ) -> Result<bool> {
        if reply.type_ == incr {
            // Some owners, including xclip, supply no length hint. Never
            // allocate from a hint or count it as clipboard content.
            if self.incremental
                || reply.format != 32
                || reply.bytes_after != 0
                || !matches!(reply.value.len(), 0 | 4)
            {
                return Err("X11 클립보드 분할 전송 형식이 잘못됐습니다".into());
            }
            self.incremental = true;
            return Ok(false);
        }
        if reply.type_ == NONE
            || reply.format != format
            || self.data_type.is_some_and(|t| t != reply.type_)
        {
            return Err("X11 클립보드 응답 형식이 잘못됐습니다".into());
        }
        if reply.bytes_after != 0 || reply.value.len() > limit - self.bytes.len() {
            return Err("클립보드 항목 크기 제한을 초과했습니다".into());
        }
        // A complete incremental response ends with a zero-length value
        // for our property, not a missing property or an unrelated event.
        let done = !self.incremental || reply.value.is_empty();
        self.data_type = Some(reply.type_);
        if self.bytes.is_empty() {
            self.bytes = reply.value;
        } else {
            self.bytes.extend_from_slice(&reply.value);
        }
        Ok(done)
    }
}

/// Each request has a private connection. Closing it also releases the
/// unmapped requestor window and leaves the collector's XFixes queue intact.
pub fn read_x11(target: &str, limit: usize) -> Result<Vec<u8>> {
    let display = Display::open().map_err(|e| e.to_string())?;
    let conn = &display.conn;
    let atom = |name: &str| display.atom(name).map_err(|e| e.to_string());
    let clipboard = atom("CLIPBOARD")?;
    let property = atom("_WAYTOYS_CLIPBOARD")?;
    let incr = atom("INCR")?;
    let requested = atom(target)?;
    let window = conn.generate_id()?;
    conn.create_window(
        0,
        window,
        display.root(),
        0,
        0,
        1,
        1,
        0,
        WindowClass::INPUT_ONLY,
        0,
        &CreateWindowAux::new().event_mask(EventMask::PROPERTY_CHANGE),
    )?
    .check()?;
    conn.convert_selection(window, clipboard, requested, property, CURRENT_TIME)?
        .check()?;
    let deadline = Instant::now() + Duration::from_secs(2);
    let mut transfer = Transfer::default();
    let format = if target == "TARGETS" { 32 } else { 8 };
    loop {
        let time = deadline
            .checked_duration_since(Instant::now())
            .ok_or("X11 클립보드 응답 시간이 초과되었습니다")?;
        match conn.poll_for_event()? {
            None => {
                display.wait(time).map_err(|e| e.to_string())?;
                continue;
            }
            Some(Event::SelectionNotify(e))
                if !transfer.incremental
                    && e.requestor == window
                    && e.selection == clipboard
                    && e.target == requested =>
            {
                if e.property != property {
                    return Err("X11 클립보드 항목을 읽지 못했습니다".into());
                }
            }
            Some(Event::PropertyNotify(e))
                if transfer.incremental && new_value(&e, window, property) => {}
            _ => continue,
        }
        // Deleting a fully read property acknowledges each chunk and lets
        // the owner publish the next one. The X11 length is in 32-bit units.
        let units = (limit - transfer.bytes.len()).div_ceil(4).max(1);
        let reply = conn
            .get_property(true, window, property, AtomEnum::ANY, 0, units.try_into()?)?
            .reply()?;
        if transfer.receive(reply, incr, format, limit)? {
            break;
        }
    }
    if target != "TARGETS" {
        return Ok(transfer.bytes);
    }
    let mut names = Vec::new();
    let (ids, remainder) = transfer.bytes.as_chunks::<4>();
    if !remainder.is_empty() {
        return Err("X11 클립보드 형식 목록이 잘렸습니다".into());
    }
    for &id in ids {
        let name = conn.get_atom_name(u32::from_ne_bytes(id))?.reply()?.name;
        if name.contains(&b'\n')
            || names.len() + name.len() + 1 > limit
            || Instant::now() >= deadline
        {
            return Err("X11 클립보드 형식 목록을 읽지 못했습니다".into());
        }
        names.extend_from_slice(&name);
        names.push(b'\n');
    }
    Ok(names)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn chunk(type_: Atom, format: u8, bytes: &[u8]) -> GetPropertyReply {
        GetPropertyReply {
            type_,
            format,
            value: bytes.to_vec(),
            ..Default::default()
        }
    }

    #[test]
    fn incremental_reads_require_the_matching_property() {
        let event = PropertyNotifyEvent {
            window: 7,
            atom: 8,
            state: Property::NEW_VALUE,
            ..Default::default()
        };
        assert!(new_value(&event, 7, 8));
        assert!(!new_value(&event, 7, 9));
        assert!(!new_value(&event, 6, 8));
        assert!(!new_value(
            &PropertyNotifyEvent {
                state: Property::DELETE,
                ..event
            },
            7,
            8
        ));
    }

    #[test]
    fn finish_only_on_the_terminator_even_when_the_limit_is_exact() {
        let mut transfer = Transfer::default();
        assert!(!transfer.receive(chunk(9, 32, &[]), 9, 8, 6).unwrap());
        assert!(!transfer.receive(chunk(1, 8, b"abc"), 9, 8, 6).unwrap());
        assert!(!transfer.receive(chunk(1, 8, b"def"), 9, 8, 6).unwrap());
        assert!(transfer.receive(chunk(1, 8, b""), 9, 8, 6).unwrap());
        assert_eq!(transfer.bytes, b"abcdef");
    }

    #[test]
    fn single_property_is_complete_without_an_incr_header() {
        let mut transfer = Transfer::default();
        assert!(transfer.receive(chunk(1, 8, b"text"), 9, 8, 4).unwrap());
        assert_eq!(transfer.bytes, b"text");
    }

    #[test]
    fn reject_truncated_oversized_and_malformed_replies() {
        let mut transfer = Transfer::default();
        let mut partial = chunk(1, 8, b"abc");
        partial.bytes_after = 1;
        assert!(transfer.receive(partial, 9, 8, 3).is_err());
        assert!(transfer.receive(chunk(9, 32, &[0; 8]), 9, 8, 3).is_err());
        assert!(
            !transfer
                .receive(chunk(9, 32, &u32::MAX.to_ne_bytes()), 9, 8, 3)
                .unwrap()
        );
        assert!(!transfer.receive(chunk(1, 8, b"ab"), 9, 8, 3).unwrap());
        assert!(transfer.receive(chunk(2, 8, b"c"), 9, 8, 3).is_err());
        assert!(transfer.receive(chunk(1, 8, b"cd"), 9, 8, 3).is_err());
        assert!(transfer.receive(chunk(9, 32, &[]), 9, 8, 3).is_err());
        assert!(transfer.receive(chunk(NONE, 0, &[]), 9, 8, 3).is_err());
        assert_eq!(transfer.bytes, b"ab");
    }
}
