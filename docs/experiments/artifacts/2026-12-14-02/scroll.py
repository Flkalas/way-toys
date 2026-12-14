#!/usr/bin/env python3
"""Exercise picker selection visibility on an isolated KWin Wayland display."""

import argparse
from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import threading
import time

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib
from PIL import Image


ROOT = Path(__file__).resolve().parents[4]
PRIOR = runpy.run_path(str(Path(__file__).resolve().parents[1] / "2026-12-09-02/reproduce.py"))
wait_for, stop = PRIOR["wait_for"], PRIOR["stop"]
RUNTIME, PASTE, PICKER = (PRIOR[name] for name in ("RUNTIME", "PASTE", "PICKER"))
BLUE = (0x58, 0x65, 0xF2)
PAGE_SIZE = 12


class Runtime(dbus.service.Object):
    @dbus.service.method(RUNTIME, in_signature="", out_signature="s")
    def Status(self):
        return json.dumps({
            "paths": {"app": "/fixture/app", "zones": "/fixture/zones", "paste": "/fixture/paste"},
            "settings": {},
            "ready": True,
            "blocked": False,
            "paste_ready": True,
        })


class History(dbus.service.Object):
    def __init__(self, bus):
        super().__init__(dbus.service.BusName(PASTE, bus=bus), "/Paste")
        self.copied = None
        self.page = 0
        self.query = ""
        self.entries = []
        for number in range(1, 17):
            image = number in (3, 9, 12, 16)
            preview = f"scroll entry {number:02}"
            if number in (4, 7, 11):
                preview += "\nA longer line with 한글 and wrapped text " * 3
            self.entries.append({
                "id": number,
                "mime": "image/png" if image else "text/plain",
                "preview": preview,
                "width": 96 if image else 0,
                "height": 64 if image else 0,
                "size": len(preview),
                "pinned": False,
                "created": number,
            })

    @dbus.service.method(PASTE, in_signature="ssu", out_signature="s")
    def List(self, query, _filter, page):
        self.query, self.page = str(query), int(page)
        matches = [item for item in self.entries if query in item["preview"]]
        start = page * PAGE_SIZE
        return json.dumps({
            "listing": {
                "entries": matches[start:start + PAGE_SIZE],
                "total": len(matches),
                "recent": len(self.entries),
                "pinned": 0,
                "revision": 1,
            },
            "enabled": True,
            "ready": True,
            "locked": False,
            "directory": "/fixture/paste",
        })

    @dbus.service.method(PASTE, in_signature="x", out_signature="uuay")
    def Thumbnail(self, _entry):
        return 16, 16, dbus.ByteArray(bytes([193, 78, 48, 255]) * (16 * 16))

    @dbus.service.method(PASTE, in_signature="x", out_signature="")
    def Copy(self, entry):
        self.copied = int(entry)


def blue_bands(image, start, stop, y_range):
    bands = []
    top = None
    for y in y_range:
        selected = sum(image.getpixel((x, y)) == BLUE for x in range(start, stop)) >= (stop - start) / 2
        if selected and top is None:
            top = y
        elif not selected and top is not None:
            if y - top >= 8:
                bands.append((top, y))
            top = None
    return bands


def test(baseline, candidate, xvfb):
    with tempfile.TemporaryDirectory(prefix="waytoys-scroll-") as directory, ExitStack() as cleanup:
        work = Path(directory)
        socket = work / "wayland-test"
        env = dict(os.environ, XDG_RUNTIME_DIR=directory, WAYLAND_DISPLAY=str(socket),
                   XDG_SESSION_TYPE="wayland", XDG_CURRENT_DESKTOP="KDE", ICED_BACKEND="tiny-skia")
        for name in ("DISPLAY", "WAYLAND_SOCKET", "XAUTHORITY", "SESSION_MANAGER"):
            env.pop(name, None)
        for part in ("CONFIG", "DATA", "CACHE", "STATE"):
            folder = work / part.lower()
            folder.mkdir()
            env[f"XDG_{part}_HOME"] = str(folder)

        def start(*argv, **kwargs):
            child = subprocess.Popen(argv, env=env, stderr=subprocess.DEVNULL, **kwargs)
            cleanup.callback(stop, child)
            return child

        def run(*argv):
            return subprocess.check_output(argv, env=env, timeout=7)

        bus_config = work / "bus.conf"
        bus_config.write_text(
            '<busconfig><type>session</type>'
            f'<listen>unix:path={work / "bus"}</listen>'
            '<policy context="default"><allow send_destination="*"/><allow receive_sender="*"/><allow own="*"/></policy>'
            '</busconfig>'
        )
        daemon = start("dbus-daemon", f"--config-file={bus_config}", "--nofork", "--print-address=1",
                       stdout=subprocess.PIPE, text=True)
        env["DBUS_SESSION_BUS_ADDRESS"] = daemon.stdout.readline().strip()
        daemon.stdout.close()
        DBusGMainLoop(set_as_default=True)
        bus = dbus.bus.BusConnection(env["DBUS_SESSION_BUS_ADDRESS"])
        runtime = Runtime(dbus.service.BusName(RUNTIME, bus=bus), "/Waytoys")
        history = History(bus)
        loop = GLib.MainLoop()
        thread = threading.Thread(target=loop.run, daemon=True)
        thread.start()
        cleanup.callback(thread.join, 2)
        cleanup.callback(loop.quit)

        number = next(number for number in range(90, 200)
                      if not Path(f"/tmp/.X{number}-lock").exists()
                      and not Path(f"/tmp/.X11-unix/X{number}").exists())
        env["DISPLAY"] = f":{number}"
        authority = work / "Xauthority"
        env["XAUTHORITY"] = str(authority)
        authority.touch(mode=0o600)
        run("xauth", "add", env["DISPLAY"], ".", os.urandom(16).hex())
        start(xvfb, env["DISPLAY"], "-screen", "0", "1280x720x24", "-nolisten", "tcp",
              "-auth", authority)
        wait_for("private Xvfb did not start", Path(f"/tmp/.X11-unix/X{number}").exists)
        compositor = start("kwin_wayland", "--x11-display", env["DISPLAY"], "--socket",
                           socket.name, "--no-lockscreen", "--no-kactivities")
        wait_for("private KWin did not start", socket.exists)
        wait_for("KWin scripting is not available", lambda: bus.name_has_owner("org.kde.KWin"))
        nested = run("xdotool", "search", "--sync", "--onlyvisible", "--pid", str(compositor.pid)).splitlines()[0]
        run("xdotool", "windowfocus", "--sync", nested)

        def picker_windows(*args):
            return json.loads(run(sys.executable, ROOT / "scripts/kwin-window-probe.py",
                                  "--caption", "Waytoys Clipboard", *args))["windows"]

        def open_picker(executable):
            picker = start(executable)
            wait_for("picker did not start", lambda: bus.name_has_owner(PICKER))
            window = wait_for("picker did not map", picker_windows)[0]
            run("xdotool", "mousemove", "10", "10")
            return picker, window["geometry"]

        def screen():
            return Image.open(io.BytesIO(run("import", "-display", env["DISPLAY"], "-window", "root",
                                             "png:-"))).convert("RGB")

        def selection(geometry):
            x, y, w, h = geometry
            bands = [band for band in blue_bands(screen(), x + w - 160, x + w - 132,
                                                range(y, y + h - 80))
                     if band[1] - band[0] >= 24]
            assert len(bands) <= 1, (geometry, bands)
            return bands[0] if bands else None

        def key(name, repeat=1):
            run("xdotool", "key", "--clearmodifiers", "--repeat", str(repeat), "--delay", "45", name)
            time.sleep(0.12)

        def assert_copy(entry):
            history.copied = None
            key("Return")
            wait_for("picker did not copy the selected entry", lambda: history.copied is not None)
            assert history.copied == entry, history.copied
            wait_for("picker did not close", lambda: not bus.name_has_owner(PICKER))

        control, geometry = open_picker(baseline)
        original_first = wait_for("initial selection missing", lambda: selection(geometry))
        key("Down")
        original_second = wait_for("second selection missing", lambda: selection(geometry))
        key("Down", 10)
        assert selection(geometry) is None, "baseline unexpectedly revealed the last selection"
        assert_copy(12)
        control.wait(timeout=4)
        print("Baseline: selection reached item 12; its highlight was outside the viewport.", flush=True)

        picker, geometry = open_picker(candidate)
        first = wait_for("initial selection missing", lambda: selection(geometry))
        assert first == original_first
        for index in range(1, PAGE_SIZE):
            key("Down")
            selected = wait_for(f"item {index + 1} is outside the viewport", lambda: selection(geometry))
            if index == 1:
                assert selected == original_second, (selected, original_second)
        last = selection(geometry)
        key("Down", 3)
        assert selection(geometry) == last
        print("Candidate: all 12 selections stayed visible downwards; item 2 kept its original position.", flush=True)

        for index in range(PAGE_SIZE - 2, -1, -1):
            key("Up")
            wait_for(f"item {index + 1} is outside the viewport", lambda: selection(geometry))
        assert selection(geometry) == first
        print("Candidate: all selections stayed visible upwards and the first row returned to the top.", flush=True)

        key("Down", 11)
        x, y, w, h = geometry
        next_button, _close = blue_bands(screen(), x + w - 35, x + w - 23, range(y + h // 2, y + h))[-2:]
        run("xdotool", "mousemove", str(x + w - 28), str(sum(next_button) // 2), "click", "1")
        wait_for("next page did not load", lambda: history.page == 1)
        run("xdotool", "mousemove", "10", "10")
        assert wait_for("next page selection missing", lambda: selection(geometry))[0] == first[0]
        print("Candidate: changing page revealed its first row.", flush=True)

        picker_windows("--place", str(x), str(y), "440", "350")
        geometry = picker_windows()[0]["geometry"]
        x, y, _, _ = geometry
        run("xdotool", "mousemove", str(x + 160), str(y + 100), "click", "1")
        key("ctrl+a")
        run("xdotool", "type", "scroll entry 09")
        wait_for("search results did not load", lambda: history.query == "scroll entry 09" and history.page == 0)
        run("xdotool", "mousemove", "10", "10")
        wait_for("searched image is outside the resized viewport", lambda: selection(geometry))
        assert_copy(9)
        picker.wait(timeout=4)
        print("Candidate: search at the narrower size revealed the matching image; Enter copied item 9.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--xvfb", type=Path, required=True)
    args = parser.parse_args()
    test(args.baseline.resolve(), args.candidate.resolve(), args.xvfb.resolve())

