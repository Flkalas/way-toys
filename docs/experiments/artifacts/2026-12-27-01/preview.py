"""Check the initial layout and availability of each isolated capture backend."""
from pathlib import Path
import subprocess
import sys
import time
from desktop import desktop, wait_for, RUNTIME

binaries, xvfb, backend, output = sys.argv[1:]
with desktop(Path(binaries), xvfb, backend) as d:
    check = subprocess.run([d.bin / "waytoys-capture", "--check"], env=d.env, timeout=12)
    print("check exit", check.returncode)
    runtime = d.start(d.bin / "waytoys", "--background", "--app-config-dir", d.work / "app")
    wait_for("runtime", lambda: d.bus.name_has_owner(RUNTIME))
    settings = d.start(d.bin / "waytoys-settings", "--app-config-dir", d.work / "app", "--page", "capture")
    wait_for("settings", lambda: d.bus.name_has_owner("org.waytoys.Settings1"))
    time.sleep(1.6)
    if not d.wayland:
        window = wait_for("window", lambda: d.window("^Waytoys$"))
        print(d.xdo("getwindowgeometry", "--shell", window).decode())
    d.screen().save(output)
    d.runtime("Quit", "")
    assert settings.wait(timeout=5) == runtime.wait(timeout=5) == 0
