"""Use KWin's virtual backend with its own Wayland display and session bus."""
from pathlib import Path
import sys
from desktop import desktop

with desktop(Path(sys.argv[1]), None, "wayland") as d:
    info = d.bus.call_blocking("org.kde.KWin", "/KWin", "org.kde.KWin", "supportInformation", "", ())
    for line in str(info).splitlines():
        if line.startswith(("Compositing Type", "OpenGL renderer", "screenshot")):
            print(line)
    print("ScreenShot2 active:", bool(d.bus.name_has_owner("org.kde.KWin.ScreenShot2")))
    assert d.start(d.bin / "waytoys-capture", "--check").wait(timeout=12) == 0
