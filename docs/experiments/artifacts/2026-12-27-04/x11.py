"""Observe the test window's actual pixels before the first capture."""
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026-12-27-02"))
import selection

build_inputs = selection.build_inputs


def ready(d, protocol):
    build_inputs(d, protocol)
    start = time.monotonic()
    expected = {(211, 47, 47), (56, 142, 60), (25, 118, 210), (251, 192, 45)}

    def check():
        im = d.screen().crop((485, 290, 785, 490))
        colors = im.getcolors(maxcolors=8)
        print(f"Qt source at +{time.monotonic() - start:.3f}s", colors)
        return colors and {pixel for _, pixel in colors} == expected

    selection.wait_for("Qt four-color target", check)
    selection.wait_for("Stable Qt four-color target", check)


selection.build_inputs = ready
sys.path.insert(0, str(HERE.parent / "2026-12-27-03"))
import release
