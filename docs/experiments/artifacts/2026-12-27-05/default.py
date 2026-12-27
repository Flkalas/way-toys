"""Check the first capture, missing flag and explicit opt-out in isolated profiles."""
import json
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026-12-27-02"))
from selection import RUNTIME, build_inputs, desktop, select, verify_png, wait_for


def check_page(d, config, output):
    runtime = d.start(d.bin / "waytoys", "--background")
    wait_for("runtime", lambda: d.bus.name_has_owner(RUNTIME))
    for expected in (True, False):
        child = d.start(d.bin / "waytoys-settings", "--page", "capture")
        window = wait_for("settings", lambda: d.window("^Waytoys$"))
        time.sleep(.8)
        geometry = d.xdo("getwindowgeometry", "--shell", window).decode()
        fields = dict(line.split("=") for line in geometry.splitlines())
        x, y = int(fields["X"]), int(fields["Y"])
        page = d.screen().crop((x, y, x + 760, y + 380))
        checked = (88, 101, 242) in page.crop((146, 132, 162, 148)).getdata()
        assert checked == expected, (expected, checked)
        if expected:
            assert not config.exists()
            page.save(output / "first-open.png")
            d.xdo("mousemove", x + 154, y + 140, "click", 1)
            wait_for("opt-out", lambda: config.exists() and json.loads(config.read_text())["auto_save"] is False)
        else:
            page.save(output / "opt-out.png")
        assert d.bus.call_blocking("org.waytoys.Settings1", "/Settings", "org.waytoys.Settings1", "Close", "s", ("",))
        assert child.wait(timeout=5) == 0
    d.runtime("Quit", "")
    assert runtime.wait(timeout=6) == 0
    print("UI checked at first open and unchecked after saving and reopening")


baseline, release, backend, tool, output = sys.argv[1:]
assert backend in ("x11", "wayland")
with desktop(Path(release), tool if backend == "x11" else None, backend) as d:
    build_inputs(d, Path(tool) if d.wayland else None)
    if not d.wayland:
        wait_for("four-color source", lambda: len(d.screen().crop((485, 290, 785, 490)).getcolors(4) or []) == 4)
        d.bin = Path(baseline).resolve()
        select(d)
        assert not (d.pictures / "Screenshots").exists()
        print("Control: previous X11 release copied without saving")
        d.bin = Path(release).resolve()
    config = d.work / "config/waytoys/capture.json"
    directory = d.pictures / "Screenshots"
    assert not config.exists()
    d.run(d.bin / "waytoys-capture", "--check")
    assert not directory.exists()
    data = select(d)
    first = verify_png(directory, data)
    assert not config.exists()
    assert select(d, "escape") == data and list(directory.iterdir()) == [first]
    print(backend, "saved the first capture without writing settings. Esc and --check did not save")
    if not d.wayland:
        check_page(d, config, Path(output))
        assert select(d) == data and list(directory.iterdir()) == [first]
    config.parent.mkdir(exist_ok=True)
    custom = d.work / "다른 폴더"
    for enabled in (False, None):
        value = {"directory": str(custom)}
        if enabled is False:
            value["auto_save"] = False
        config.write_text(json.dumps(value))
        assert select(d) == data
        assert json.loads(config.read_text()) == value
        assert list(directory.iterdir()) == [first]
        if enabled is False:
            assert not custom.exists()
        else:
            verify_png(custom, data)
    print(backend, "explicit false skipped the file and omitted flag saved to the custom folder. PASS")
