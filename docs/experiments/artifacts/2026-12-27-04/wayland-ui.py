"""Confirm the right-aligned capture button on a 900x500 virtual Wayland window."""
import json
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026-12-27-02"))
from selection import CAPTURE, ROOT, RUNTIME, build_inputs, clipboard, desktop, verify_png, wait_for


def windows(title, *args):
    return json.loads(d.run(sys.executable, ROOT / "scripts/kwin-window-probe.py",
                            "--caption", title, *args))["windows"]


def click(x, y):
    d.run(d.work / "drag", "drag", str(x), str(y), str(x), str(y))
    time.sleep(.3)


with desktop(Path(sys.argv[1]), None, "wayland") as d:
    build_inputs(d, Path(sys.argv[2]))
    runtime = d.start(d.bin / "waytoys", "--background", "--app-config-dir", d.work / "app")
    wait_for("runtime", lambda: d.bus.name_has_owner(RUNTIME))
    d.runtime("ShowSettings", "capture")
    page = wait_for("Waytoys", lambda: [w for w in windows("Waytoys") if w["caption"] == "Waytoys"])[0]
    print("Settings app id", page["app"])
    selector = ("--app", page["app"])
    windows("Waytoys", *selector, "--place", "200", "80", "900", "500")
    time.sleep(.7)
    x, y, w, h = windows("Waytoys", *selector)[0]["geometry"]
    print("Settings geometry", x, y, w, h)
    assert (w, h) == (900, 500)
    config = d.work / "app/capture.json"
    click(x + 155, y + 168)
    wait_for("toggle", lambda: config.exists() and json.loads(config.read_text())["auto_save"])
    click(x + w - 156, y + 208)
    wait_for("KDialog", lambda: windows("캡처 저장 폴더 선택"))
    d.run(d.work / "drag", "escape")
    wait_for("cancel", lambda: not windows("캡처 저장 폴더 선택"))
    time.sleep(.4)
    assert json.loads(config.read_text())["directory"] is None
    click(x + w - 80, y + 69)
    wait_for("capture", lambda: d.bus.name_has_owner(CAPTURE))
    wait_for("settings closed", lambda: not d.bus.name_has_owner("org.waytoys.Settings1"))
    time.sleep(.8)
    d.run(d.work / "drag", "drag", "485", "290", "785", "490")
    wait_for("selection", lambda: not d.bus.name_has_owner(CAPTURE))
    verify_png(d.pictures / "Screenshots", clipboard(d))
    d.runtime("Quit", "")
    assert runtime.wait(timeout=6) == 0
    print("Settings enabled, folder selection cancelled, button started capture. PASS")
