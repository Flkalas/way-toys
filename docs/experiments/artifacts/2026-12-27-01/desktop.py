"""Private Xvfb and session bus for capture tests, optionally with nested KWin."""
from contextlib import ExitStack, contextmanager
import io
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

import dbus
from PIL import Image

ROOT = Path(__file__).resolve().parents[4]
RUNTIME = "org.waytoys.Runtime1"
CAPTURE = "org.waytoys.Capture1"


def wait_for(label, check, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(.06)
    raise TimeoutError(label)


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


class Desktop:
    def __init__(self, work, binaries, backend, cleanup):
        self.work = work
        self.bin = binaries.resolve()
        self.cleanup = cleanup
        self.wayland = backend == "wayland"
        self.env = dict(os.environ, HOME=str(work), XDG_RUNTIME_DIR=str(work),
                        XDG_SESSION_TYPE=backend, XDG_CURRENT_DESKTOP="KDE",
                        QT_QPA_PLATFORM="wayland" if self.wayland else "xcb",
                        ICED_BACKEND="tiny-skia", LIBGL_ALWAYS_SOFTWARE="1",
                        QT_SCALE_FACTOR="1", WINIT_X11_SCALE_FACTOR="1")
        for name in ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "XAUTHORITY", "DISPLAY",
                     "SESSION_MANAGER", "QT_IM_MODULE", "GTK_IM_MODULE", "DBUS_SESSION_BUS_ADDRESS"):
            self.env.pop(name, None)
        for part in ("CONFIG", "DATA", "CACHE", "STATE"):
            folder = work / part.lower()
            folder.mkdir()
            self.env[f"XDG_{part}_HOME"] = str(folder)
        self.pictures = work / "시험 사진"
        self.pictures.mkdir()
        (work / "config/user-dirs.dirs").write_text('XDG_PICTURES_DIR="$HOME/시험 사진"\n')
        # The user manager only registers clipboard scopes. XAUTHORITY/DISPLAY
        # and the absolute Wayland socket still point to the private desktop.
        launcher = work / "systemd-run"
        launcher.write_text(
            '#!/bin/sh\n'
            'case " $* " in *" --scope "*) ;; *) exit 125 ;; esac\n'
            f'export DBUS_SESSION_BUS_ADDRESS={shlex.quote(os.environ["DBUS_SESSION_BUS_ADDRESS"])}\n'
            f'export XDG_RUNTIME_DIR={shlex.quote(os.environ["XDG_RUNTIME_DIR"])}\n'
            f'exec {shlex.quote(shutil.which("systemd-run"))} "$@"\n')
        launcher.chmod(0o700)
        self.env["PATH"] = str(work) + os.pathsep + self.env["PATH"]

    def run(self, *args, **kwargs):
        return subprocess.run(args, env=self.env, check=True, capture_output=True,
                              timeout=10, **kwargs).stdout

    def start(self, *args, **kwargs):
        child = subprocess.Popen(args, env=self.env, **kwargs)
        self.cleanup.callback(stop, child)
        return child

    def screen(self):
        data = self.run(sys.executable, "-c",
                        "from PIL import ImageGrab; import os,sys; "
                        "ImageGrab.grab(xdisplay=os.environ['DISPLAY']).save(sys.stdout.buffer, 'PNG')")
        return Image.open(io.BytesIO(data)).convert("RGB")

    def xdo(self, *args):
        return self.run("xdotool", *map(str, args))

    def window(self, title):
        result = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", title],
                                env=self.env, capture_output=True, timeout=3)
        if result.returncode == 0:
            return result.stdout.splitlines()[-1].decode()

    def runtime(self, method="Status", *args):
        return self.bus.call_blocking(RUNTIME, "/Waytoys", RUNTIME, method,
                                      "s" * len(args), tuple(args), timeout=6)

    def setup(self, xvfb):
        if xvfb:
            number = next(n for n in range(90, 200) if not Path(f"/tmp/.X{n}-lock").exists()
                          and not Path(f"/tmp/.X11-unix/X{n}").exists())
            display = f":{number}"
            authority = self.work / "Xauthority"
            authority.touch(mode=0o600)
            self.env.update(DISPLAY=display, XAUTHORITY=str(authority))
            self.run("xauth", "add", display, ".", os.urandom(16).hex())
            self.start(xvfb, display, "-screen", "0", "1280x720x24", "-nolisten", "tcp", "-auth", authority)
            wait_for("X display", Path(f"/tmp/.X11-unix/X{number}").exists)
        config = self.work / "bus.conf"
        config.write_text(
            f'<busconfig><type>session</type><listen>unix:path={self.work / "bus"}</listen>'
            '<policy context="default"><allow send_destination="*"/><allow receive_sender="*"/>'
            '<allow own="*"/></policy></busconfig>')
        daemon = self.start("dbus-daemon", f"--config-file={config}", "--nofork",
                            "--print-address=1", stdout=subprocess.PIPE, text=True)
        self.env["DBUS_SESSION_BUS_ADDRESS"] = daemon.stdout.readline().strip()
        daemon.stdout.close()
        self.bus = dbus.bus.BusConnection(self.env["DBUS_SESSION_BUS_ADDRESS"])
        if self.wayland:
            socket = self.work / "wayland-test"
            self.env["WAYLAND_DISPLAY"] = str(socket)
            self.run(sys.executable, ROOT / "scripts/install-capture.py",
                     "--binary", self.bin / "waytoys-capture")
            if not xvfb:
                self.env.pop("LIBGL_ALWAYS_SOFTWARE", None)
            platform = ("--x11-display", display) if xvfb else ("--virtual", "--width", "1280", "--height", "720")
            kwin = self.start("kwin_wayland", *platform, "--socket",
                              socket.name, "--no-lockscreen", "--no-kactivities")
            wait_for("Wayland socket", socket.exists)
            wait_for("KWin", lambda: self.bus.name_has_owner("org.kde.KWin"))
            if xvfb:
                window = self.xdo("search", "--sync", "--onlyvisible", "--pid", kwin.pid).splitlines()[0]
                self.xdo("windowfocus", "--sync", window.decode())
        else:
            self.start("kwin_x11", "--replace")
            wait_for("KWin", lambda: self.bus.name_has_owner("org.kde.KWin"))
        self.start(sys.executable, ROOT / "scripts/x11-session-fixture.py")
        wait_for("screen lock fixture", lambda: self.bus.name_has_owner("org.freedesktop.ScreenSaver"))
        time.sleep(.5)


@contextmanager
def desktop(binaries, xvfb, backend):
    with tempfile.TemporaryDirectory(prefix="capture-") as folder, ExitStack() as cleanup:
        instance = Desktop(Path(folder), binaries, backend, cleanup)
        instance.setup(xvfb)
        yield instance
