#!/usr/bin/env python3
"""Check image transfer and Waytoys history paste using a private KWin session."""

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib

import dbus


ROOT = Path(__file__).resolve().parents[4]
PRIOR = runpy.run_path(str(Path(__file__).resolve().parents[1] / "2026-12-09-02/reproduce.py"))
build_probe, wait_for, stop = (PRIOR[name] for name in ("build_probe", "wait_for", "stop"))
RUNTIME, PASTE, PICKER = (PRIOR[name] for name in ("RUNTIME", "PASTE", "PICKER"))


def png_fixture(width, height):
    def chunk(name, data):
        return (
            struct.pack(">I", len(data))
            + name
            + data
            + struct.pack(">I", zlib.crc32(name + data))
        )

    pixels = bytes(
        color
        for y in range(height)
        for x in range(width)
        for color in (x % 256, y % 256, (x + y) % 256, 255)
    )
    stride = width * 4
    scanlines = b"".join(b"\0" + pixels[start:start + stride] for start in range(0, len(pixels), stride))
    image = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(scanlines))
        + chunk(b"IEND", b"")
    )
    return image, hashlib.sha256(pixels).hexdigest()


def test(binaries, xvfb, fcitx, shortcut):
    with tempfile.TemporaryDirectory(prefix="waytoys-image-paste-") as directory, ExitStack() as cleanup:
        work = Path(directory)
        build_probe(work)
        env = dict(os.environ, XDG_RUNTIME_DIR=directory, WAYLAND_DISPLAY=str(work / "wayland-test"),
                   XDG_SESSION_TYPE="wayland", XDG_CURRENT_DESKTOP="KDE", QT_QPA_PLATFORM="wayland",
                   ICED_BACKEND="tiny-skia", PYTHONDONTWRITEBYTECODE="1")
        for name in ("DISPLAY", "WAYLAND_SOCKET", "XAUTHORITY", "SESSION_MANAGER",
                     "GTK_IM_MODULE", "QT_IM_MODULE", "QT_IM_MODULES"):
            env.pop(name, None)
        for part in ("CONFIG", "DATA", "CACHE", "STATE"):
            folder = work / part.lower()
            folder.mkdir()
            env[f"XDG_{part}_HOME"] = str(folder)

        # Scope registration uses the host user manager. The clipboard source still connects
        # to the absolute private Wayland socket and is cleaned up by its test collector PID.
        env["WAYTOYS_TEST_HOST_BUS"] = os.environ["DBUS_SESSION_BUS_ADDRESS"]
        env["WAYTOYS_TEST_HOST_RUNTIME"] = os.environ["XDG_RUNTIME_DIR"]
        launcher = work / "systemd-run"
        launcher.write_text(
            '#!/bin/sh\n'
            'export DBUS_SESSION_BUS_ADDRESS="$WAYTOYS_TEST_HOST_BUS"\n'
            'export XDG_RUNTIME_DIR="$WAYTOYS_TEST_HOST_RUNTIME"\n'
            f'exec {shlex.quote(shutil.which("systemd-run"))} "$@"\n'
        )
        launcher.chmod(0o700)
        env["PATH"] = str(work) + os.pathsep + env["PATH"]

        def start(*argv, **kwargs):
            child = subprocess.Popen(argv, env=env, **kwargs)
            cleanup.callback(stop, child)
            return child

        def run(*argv):
            return subprocess.check_output(argv, env=env, timeout=9)

        daemon = start("dbus-daemon", "--session", "--nofork", "--print-address=1",
                       stdout=subprocess.PIPE, text=True)
        env["DBUS_SESSION_BUS_ADDRESS"] = daemon.stdout.readline().strip()
        daemon.stdout.close()
        bus = dbus.bus.BusConnection(env["DBUS_SESSION_BUS_ADDRESS"])

        def call(name, path, interface, method, signature="", *args):
            return bus.call_blocking(name, path, interface, method, signature, args, timeout=5)

        def snapshot():
            return json.loads(call(PASTE, "/Paste", PASTE, "List", "ssu", "", "all", 0))

        def windows(caption, *args):
            return json.loads(run(sys.executable, ROOT / "scripts/kwin-window-probe.py",
                                  "--caption", caption, *args))["windows"]

        def set_clipboard(data, mime="image/png"):
            owner = start("wl-copy", "--foreground", "--type", mime, stdin=subprocess.PIPE)
            with owner.stdin:
                owner.stdin.write(data)
            def offered():
                result = subprocess.run(["wl-paste", "--list-types"], env=env, capture_output=True, timeout=3)
                return mime.encode() in result.stdout.splitlines()
            wait_for("test clipboard owner did not publish", offered)
            assert run("wl-paste", "--no-newline", "--type", mime) == data

        display_number = next(number for number in range(90, 200)
                              if not Path(f"/tmp/.X{number}-lock").exists()
                              and not Path(f"/tmp/.X11-unix/X{number}").exists())
        env["DISPLAY"] = f":{display_number}"
        authority = work / "Xauthority"
        authority.touch(mode=0o600)
        env["XAUTHORITY"] = str(authority)
        run("xauth", "add", env["DISPLAY"], ".", os.urandom(16).hex())
        start(xvfb, env["DISPLAY"], "-screen", "0", "1280x720x24", "-nolisten", "tcp",
              "-auth", authority)
        wait_for("private Xvfb did not start", Path(f"/tmp/.X11-unix/X{display_number}").exists)
        flags = ("--inputmethod", "/usr/bin/fcitx5") if fcitx else ()
        compositor = start("kwin_wayland", "--x11-display", env["DISPLAY"], "--socket", "wayland-test",
                           "--no-lockscreen", "--no-kactivities", *flags)
        wait_for("private Wayland socket did not start", (work / "wayland-test").exists)
        wait_for("global shortcuts did not start", lambda: bus.name_has_owner("org.kde.kglobalaccel"))
        if fcitx:
            wait_for("Fcitx5 did not start", lambda: bus.name_has_owner("org.fcitx.Fcitx5"))
        start(sys.executable, ROOT / "scripts/x11-session-fixture.py")
        install_flags = ("--shortcut",) if shortcut else ()
        run(sys.executable, ROOT / "scripts/install-paste.py",
            "--binary", binaries / "waytoys-paste", *install_flags)
        start(binaries / "waytoys", "--background")
        wait_for("runtime did not start", lambda: bus.name_has_owner(RUNTIME))
        wait_for("collector did not start", lambda: bus.name_has_owner(PASTE))
        collector = call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                         "GetConnectionUnixProcessID", "s", PASTE)
        cleanup.callback(subprocess.run, ["systemctl", "--user", "stop",
                         f"waytoys-clipboard-paste-{collector}-*.scope"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, timeout=5)
        call(RUNTIME, "/Waytoys", RUNTIME, "SetPasteEnabled", "s", "true")
        wait_for("collector did not unlock", lambda: snapshot()["ready"] and not snapshot()["locked"])

        result = work / "pastes.jsonl"
        start(work / "probe", result)
        wait_for("Qt consumer did not map", lambda: windows("WaytoysPasteProbe"))
        windows("WaytoysPasteProbe", "--place", "25", "25", "600", "280")
        nested = run("xdotool", "search", "--onlyvisible", "--pid", str(compositor.pid)).splitlines()[0].decode()
        run("xdotool", "windowfocus", "--sync", nested)
        print(f"Private KWin session: fcitx={fcitx}", flush=True)

        for width, height in ((96, 64), (1536, 1024)):
            data, digest = png_fixture(width, height)
            expected = {"kind": "image", "width": width, "height": height, "sha256": digest}
            set_clipboard(data)
            entry = wait_for("PNG did not reach Waytoys history", lambda: next(
                (item for item in snapshot()["listing"]["entries"]
                 if item["width"] == width and item["height"] == height), None))
            result.unlink(missing_ok=True)
            run("xdotool", "key", "--clearmodifiers", "ctrl+v")
            wait_for("Ctrl+V did not reach Qt", result.exists)
            assert json.loads(result.read_text().splitlines()[-1]) == expected
            print(f"Direct Ctrl+V accepted PNG {width}x{height} ({len(data)} bytes), pixels matched.", flush=True)

            result.unlink(missing_ok=True)
            set_clipboard(b"Waytoys replacement text", "text/plain")
            assert run("wl-paste", "--type", "text/plain", "--no-newline") == b"Waytoys replacement text"
            call(PASTE, "/Paste", PASTE, "Pin", "xb", entry["id"], True)
            if shortcut:
                run("xdotool", "key", "--clearmodifiers", "Super_L+v")
            else:
                start(binaries / "waytoys-paste")
            wait_for("picker did not start", lambda: bus.name_has_owner(PICKER))
            x, y, _, _ = wait_for("picker did not map", lambda: windows("Waytoys Clipboard"))[0]["geometry"]
            time.sleep(0.2)
            run("xdotool", "mousemove", str(x + 140), str(y + 198), "click", "1")
            wait_for("selecting PNG did not close the picker", lambda: not bus.name_has_owner(PICKER))
            assert run("wl-paste", "--no-newline", "--type", "image/png") == data
            wait_for("automatic PNG paste did not reach the Qt window", result.exists)
            assert json.loads(result.read_text().splitlines()[-1]) == expected
            print(f"Picker click pasted PNG {width}x{height}, pixels matched.", flush=True)
            call(PASTE, "/Paste", PASTE, "Pin", "xb", entry["id"], False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", type=Path)
    parser.add_argument("--xvfb", type=Path, required=True)
    parser.add_argument("--fcitx", action="store_true")
    parser.add_argument("--shortcut", action="store_true")
    args = parser.parse_args()
    test(args.binaries.resolve(), args.xvfb.resolve(), args.fcitx, args.shortcut)

