"""Drive the real Iced settings, KDE folder picker and capture button on private X11."""
from pathlib import Path
import json
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "2026-12-27-02"))
from selection import CAPTURE, RUNTIME, clipboard, desktop, verify_png, wait_for

binaries, xvfb, output = sys.argv[1:]
images = Path(output)
images.mkdir(exist_ok=True, parents=True)
SETTINGS = "org.waytoys.Settings1"
with desktop(Path(binaries), xvfb, "x11") as d:
    d.env.update(WAYLAND_DISPLAY="wayland-not-a-session", WAYLAND_SOCKET="999999")
    app = d.work / "app"
    runtime = d.start(d.bin / "waytoys", "--background", "--app-config-dir", app)
    wait_for("runtime", lambda: d.bus.name_has_owner(RUNTIME))
    config = app / "capture.json"

    def open_page():
        child = d.start(d.bin / "waytoys-settings", "--app-config-dir", app, "--page", "capture")
        window = wait_for("settings", lambda: d.window("^Waytoys$"))
        time.sleep(.8)
        geometry = dict(line.split("=") for line in d.xdo("getwindowgeometry", "--shell", window).decode().splitlines())
        assert (geometry["WIDTH"], geometry["HEIGHT"]) == ("760", "380"), geometry
        return child, int(geometry["X"]), int(geometry["Y"])

    def click(dx, dy):
        d.xdo("mousemove", x + dx, y + dy, "click", 1)
        time.sleep(.3)

    def snapshot(name):
        d.xdo("mousemove", 20, 20)
        time.sleep(.25)
        d.screen().crop((x, y, x+760, y+380)).save(images / (name + ".png"))

    def close_page():
        assert d.bus.call_blocking(SETTINGS, "/Settings", SETTINGS, "Close", "s", ("",))
        assert child.wait(timeout=5) == 0
        time.sleep(.3)

    def expect(enabled, folder=None):
        value = dict(auto_save=enabled, directory=str(folder) if folder else None)
        wait_for(f"configuration {value}", lambda: config.exists() and json.loads(config.read_text()) == value, 4)

    child, x, y = open_page()
    snapshot("default")
    assert not config.exists()
    click(154, 140)
    expect(False)
    snapshot("off")
    click(154, 140)
    expect(True)
    snapshot("enabled")
    print("Enabled in Iced, default save folder has not been created")
    assert not (d.pictures / "Screenshots").exists()
    for key in ("Escape", "Return"):
        click(612, 180)
        picker = wait_for("KDialog", lambda: d.window("캡처 저장 폴더 선택"))
        d.xdo("windowactivate", "--sync", picker)
        time.sleep(.4)
        d.screen().save(images / "picker.png")
        d.xdo("key", key)
        wait_for("KDialog closing", lambda: not d.window("캡처 저장 폴더 선택"), 4)
        time.sleep(.4)
        expect(True, d.pictures if key == "Return" else None)
        print("KDialog", key, "passed")
    close_page()
    child, x, y = open_page()
    snapshot("reopened")
    click(154, 140)
    expect(False, d.pictures)
    click(154, 140)
    expect(True, d.pictures)
    click(699, 180)
    expect(True)
    print("Reopened, toggled without losing path, reset to XDG default")
    click(680, 42)
    wait_for("capture", lambda: d.window("^waytoys-capture$"))
    assert child.wait(timeout=6) == 0
    time.sleep(.25)
    d.xdo("mousemove", 280, 180, "mousedown", 1, "mousemove", 560, 360, "mouseup", 1)
    wait_for("capture completion", lambda: not d.bus.name_has_owner(CAPTURE))
    verify_png(d.pictures / "Screenshots", clipboard(d))
    assert not (d.work / "config/waytoys/capture.json").exists()
    print("Settings button closed window, PNG matched the clipboard under the custom runtime config")
    config.write_text("invalid")
    child, x, y = open_page()
    snapshot("invalid")
    click(154, 140)
    assert config.read_text() == "invalid"
    close_page()
    d.runtime("Quit", "")
    assert runtime.wait(timeout=6) == 0
    print("Malformed settings remained untouched. PASS")
