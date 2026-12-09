#!/usr/bin/env python3
"""Test clipboard history with a late screen-lock service on a private KWin session."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import dbus


SCRIPTS = Path(__file__).resolve().parent
RUNTIME = 'org.waytoys.Runtime1'
PASTE = 'org.waytoys.Paste1'
PICKER = 'org.waytoys.PastePicker1'
SAVER = 'org.freedesktop.ScreenSaver'
FIXTURE = 'waytoys screen lock recovery fixture'


def wait_for(description, check, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(.03)
    raise TimeoutError(description)


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def test(binaries):
    with tempfile.TemporaryDirectory(prefix='waytoys-paste-lock-') as directory, ExitStack() as cleanup:
        work = Path(directory)
        env = {**os.environ, 'XDG_RUNTIME_DIR': str(work), 'WAYLAND_DISPLAY': 'waytoys-test',
               'XDG_SESSION_TYPE': 'wayland', 'QT_QPA_PLATFORM': 'wayland', 'ICED_BACKEND': 'tiny-skia'}
        for var in ('DISPLAY', 'WAYLAND_SOCKET', 'XAUTHORITY', 'SESSION_MANAGER'):
            env.pop(var, None)
        for part in ('CONFIG', 'DATA', 'CACHE', 'STATE'):
            folder = work / part.lower()
            folder.mkdir()
            env[f'XDG_{part}_HOME'] = str(folder)

        def start(*args, **kwargs):
            child = subprocess.Popen(args, env=env, **kwargs)
            cleanup.callback(stop, child)
            return child

        daemon = start('dbus-daemon', '--session', '--nofork', '--print-address=1',
                       stdout=subprocess.PIPE, text=True)
        address = daemon.stdout.readline().strip()
        daemon.stdout.close()
        env['DBUS_SESSION_BUS_ADDRESS'] = address
        bus = dbus.bus.BusConnection(address)

        def call(name, path, method, signature='', *args):
            return bus.call_blocking(name, path, name, method, signature, args, timeout=4)

        def snapshot():
            return json.loads(call(PASTE, '/Paste', 'List', 'ssu', '', 'all', 0))

        def open_picker():
            call(RUNTIME, '/Waytoys', 'ShowPaste', 's', '')
            wait_for('picker did not start', lambda: bus.name_has_owner(PICKER))

        def check_window():
            output = subprocess.check_output(
                [sys.executable, SCRIPTS / 'kwin-window-probe.py', '--caption', 'Waytoys Clipboard'],
                env=env, text=True, timeout=5)
            return json.loads(output)['windows']

        start('kwin_wayland', '--virtual', '--socket', env['WAYLAND_DISPLAY'],
              '--no-lockscreen', '--no-global-shortcuts', '--no-kactivities')
        wait_for('private KWin did not start', lambda: bus.name_has_owner('org.kde.KWin'))
        assert not bus.name_has_owner(SAVER), 'private KWin registered its own lock service'

        start(binaries / 'waytoys', '--background')
        wait_for('clipboard service did not start', lambda: bus.name_has_owner(PASTE))
        wait_for('missing lock service was not reported', lambda: snapshot()['error'])
        missing = snapshot()
        assert missing['locked'] and '화면 잠금 상태 연결 실패' in missing['error'], missing['error']
        open_picker()
        wait_for('picker stayed open with unknown lock state', lambda: not bus.name_has_owner(PICKER))
        print('Missing lock service: history is locked and the picker closes.', flush=True)

        fixture = start(sys.executable, SCRIPTS / 'x11-session-fixture.py')
        wait_for('lock fixture did not start', lambda: bus.name_has_owner(SAVER))
        assert not call(SAVER, '/ScreenSaver', 'GetActive')
        wait_for('history stayed locked after the service became available', lambda: not snapshot()['locked'])
        recovered = snapshot()
        assert recovered['ready'] and recovered['error'] is None, recovered['error']
        print('Late lock service: history unlocks and clears the connection error.', flush=True)

        call(RUNTIME, '/Waytoys', 'SetPasteEnabled', 's', 'true')
        clipboard = start('wl-copy', '--foreground', '--type', 'text/plain', stdin=subprocess.PIPE, text=True)
        clipboard.stdin.write(FIXTURE)
        clipboard.stdin.close()
        entry = wait_for('clipboard recording did not resume', lambda: next(
            (entry for entry in snapshot()['listing']['entries'] if entry['preview'] == FIXTURE), None))

        open_picker()
        wait_for('picker window did not map', check_window)
        time.sleep(1.1)
        assert bus.name_has_owner(PICKER), 'picker closed while the screen was unlocked'
        print('ShowPaste: the history window is mapped and stays open.', flush=True)

        call(SAVER, '/ScreenSaver', 'SetActive', 'b', True)
        wait_for('picker did not close on lock', lambda: not bus.name_has_owner(PICKER))
        locked = snapshot()
        assert locked['locked'] and not locked['listing']['entries']
        try:
            call(PASTE, '/Paste', 'Copy', 'x', entry['id'])
        except dbus.DBusException as error:
            assert '잠금 중에는 기록을 열 수 없습니다' in str(error), error
        else:
            raise AssertionError('locked history allowed a copy')
        call(SAVER, '/ScreenSaver', 'SetActive', 'b', False)
        wait_for('history did not unlock', lambda: not snapshot()['locked'])
        assert any(saved['id'] == entry['id'] for saved in snapshot()['listing']['entries'])
        print('Lock/unlock: picker closes, copy is blocked, and saved history returns.', flush=True)

        open_picker()
        wait_for('picker did not reopen', check_window)
        stop(fixture)
        wait_for('history did not lock when the service disappeared', lambda: snapshot()['locked'])
        wait_for('picker stayed open after service loss', lambda: not bus.name_has_owner(PICKER))
        start(sys.executable, SCRIPTS / 'x11-session-fixture.py')
        wait_for('history stayed locked after the service restarted', lambda: not snapshot()['locked'])
        assert snapshot()['error'] is None
        print('Service restart: history locks during the gap and recovers without restarting Waytoys.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binaries', type=Path, help='directory containing waytoys and waytoys-paste')
    test(parser.parse_args().binaries.resolve())
