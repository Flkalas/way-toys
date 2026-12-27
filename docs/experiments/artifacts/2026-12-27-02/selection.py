"""Compare clipboard bytes, pixels and files on a private X11 or virtual Wayland desktop."""
import argparse
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026-12-27-01"))
from desktop import CAPTURE, ROOT, RUNTIME, desktop, wait_for


def build_inputs(d, protocol):
    if d.wayland:
        header, code = d.work / "fake-input-client.h", d.work / "fake-input-protocol.c"
        d.run("wayland-scanner", "client-header", protocol, header)
        d.run("wayland-scanner", "private-code", protocol, code)
        flags = shlex.split(d.run("pkg-config", "--cflags", "--libs", "wayland-client").decode())
        d.run("cc", "-I", d.work, HERE / "drag.c", code, "-o", d.work / "drag", *flags)
        entry = d.work / "data/applications/org.waytoys.DragTest.desktop"
        entry.write_text("[Desktop Entry]\nType=Application\nName=Waytoys virtual test input\n"
                         f"Exec={d.work}/drag\nX-KDE-Wayland-Interfaces=org_kde_kwin_fake_input\n")
        d.run("kbuildsycoca6", "--noincremental")
    flags = shlex.split(d.run("pkg-config", "--cflags", "--libs", "Qt6Widgets").decode())
    subprocess.run(["c++", "-std=c++17", ROOT / "scripts/capture-paste-probe.cpp",
                    "-o", d.work / "probe", *flags], env=d.env, check=True, timeout=90)
    d.start(d.work / "probe")

    def probe():
        result = json.loads(d.run(sys.executable, ROOT / "scripts/kwin-window-probe.py",
                                  "--caption", "WaytoysCaptureProbe"))
        return result["windows"]
    print("Qt target", wait_for("test window", probe)[0]["geometry"])
    time.sleep(.5)


def clipboard(d):
    if d.wayland:
        return d.run("wl-paste", "--no-newline", "--type", "image/png")
    return d.run("xclip", "-selection", "clipboard", "-out", "-target", "image/png")


def select(d, action="drag", area=(485, 290, 785, 490), *, tray=False, failure=None):
    exe = d.bin / "waytoys-capture"
    if tray:
        d.runtime("Capture", "")
        wait_for("capture launch", lambda: d.bus.name_has_owner(CAPTURE))
    else:
        child = d.start(exe, stderr=subprocess.PIPE, text=True)
        wait_for("capture launch", lambda: d.bus.name_has_owner(CAPTURE) or child.poll() is not None)
    if d.wayland:
        time.sleep(.8)
    else:
        wait_for("selection overlay", lambda: d.window("^waytoys-capture$"))
        time.sleep(.15)
    if not tray and child.poll() is not None:
        raise AssertionError(child.stderr.read())
    if d.wayland:
        d.run(d.work / "drag", action, *(map(str, area) if action == "drag" else []))
    elif action == "escape":
        d.xdo("key", "Escape")
    elif action == "right":
        d.xdo("click", 3)
    else:
        x, y, xx, yy = area
        d.xdo("mousemove", x, y, "mousedown", 1, "mousemove", xx, yy, "mouseup", 1)
    if tray:
        wait_for("tray capture completion", lambda: not d.bus.name_has_owner(CAPTURE))
    else:
        error = child.communicate(timeout=9)[1]
        if failure:
            assert child.returncode == 1 and failure in error, (child.returncode, error)
        else:
            assert child.returncode == 0, error
    data = clipboard(d)
    if action == "drag":
        im = Image.open(io.BytesIO(data)).convert("RGB")
        assert im.size == (abs(area[2] - area[0]), abs(area[3] - area[1])), im.size
        assert set(im.getdata()) == {(211, 47, 47), (56, 142, 60), (25, 118, 210), (251, 192, 45)}
    return data


def verify_png(folder, data):
    files = list(folder.iterdir())
    assert len(files) == 1, files
    path = files[0]
    assert re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.png", path.name), path
    stamp = datetime.strptime(path.stem, "%Y-%m-%d_%H-%M-%S")
    assert abs((datetime.now() - stamp).total_seconds()) < 15
    assert path.read_bytes() == data and path.stat().st_mode & 0o077 == 0
    print("Matched", path.name, len(data), "bytes", hashlib.sha256(data).hexdigest())
    return path


def test(d, protocol):
    build_inputs(d, protocol)
    standard = d.work / "config/waytoys/capture.json"
    standard.parent.mkdir(exist_ok=True)
    default = d.pictures / "Screenshots"
    custom = d.work / "새 폴더"
    select(d)
    assert not standard.exists() and not default.exists()
    print("Default off, image copied, no file or directory created")
    standard.write_text('{"auto_save":true}')
    data = select(d)
    saved = verify_png(default, data)
    for action in ("escape", "right"):
        assert select(d, action) == data
    d.run(d.bin / "waytoys-capture", "--check")
    assert clipboard(d) == data and list(default.iterdir()) == [saved]
    print("Esc, right-click and --check preserved the clipboard and directory")
    app = d.work / "isolated-app"
    app.mkdir()
    config = app / "capture.json"
    config.write_text(json.dumps(dict(auto_save=True, directory=str(custom))))
    runtime = d.start(d.bin / "waytoys", "--background", "--app-config-dir", app)
    wait_for("runtime", lambda: d.bus.name_has_owner(RUNTIME))
    image = select(d, area=(735, 450, 495, 295), tray=True)
    second = verify_png(custom, image)
    assert saved.read_bytes() == data and list(default.iterdir()) == [saved]
    config.write_text(json.dumps(dict(auto_save=False, directory=str(custom))))
    assert select(d) == data and list(custom.iterdir()) == [second]
    print("Runtime override, tray capture, reverse selection and disabling passed")
    bad = d.work / "occupied"
    bad.write_bytes(b"original")
    config.write_text(json.dumps(dict(auto_save=True, directory=str(bad))))
    assert select(d, area=(735, 450, 495, 295), failure="클립보드에 복사했지만") == image
    assert bad.read_bytes() == b"original"
    config.write_bytes(b"broken")
    assert select(d, failure="설정 읽기 실패") == data
    assert config.read_bytes() == b"broken" and list(custom.iterdir()) == [second]
    assert list(default.iterdir()) == [saved]
    print("File error and bad config both preserved the originals and still copied the new PNG")
    d.runtime("Quit", "")
    assert runtime.wait(timeout=6) == 0
    print("PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--xvfb")
    group.add_argument("--protocol", type=Path)
    args = parser.parse_args()
    with desktop(args.binaries, args.xvfb, "x11" if args.xvfb else "wayland") as session:
        test(session, args.protocol)
