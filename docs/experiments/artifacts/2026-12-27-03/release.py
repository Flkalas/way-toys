"""Recheck the signed-off capture flow and independent clipboard failure on release builds."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026-12-27-02"))
from selection import clipboard, desktop, select, test, verify_png

binaries, backend, tool = sys.argv[1:]
assert backend in ("wayland", "x11")
with desktop(Path(binaries), tool if backend == "x11" else None, backend) as d:
    test(d, Path(tool) if d.wayland else None)
    # With the runtime stopped the direct shortcut follows the original config.
    # No XDG pictures entry should fall back to $HOME/Pictures.
    (d.work / "config/user-dirs.dirs").unlink()
    old = clipboard(d)
    (d.work / "systemd-run").write_text("#!/bin/sh\ncat >/dev/null\nexit 19\n")
    select(d, failure="에 저장했지만 클립보드에 복사하지 못했습니다")
    verify_png(d.work / "Pictures/Screenshots", old)
    print("Clipboard failure still saved under HOME/Pictures/Screenshots. PASS")
