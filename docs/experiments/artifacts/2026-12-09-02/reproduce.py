#!/usr/bin/env python3
"""Drive the Waytoys shortcut, keyboard selection and Qt paste on private Wayland."""

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

import dbus


ARTIFACTS = Path(__file__).resolve().parent
ROOT = ARTIFACTS.parents[3]
RUNTIME = 'org.waytoys.Runtime1'
PASTE = 'org.waytoys.Paste1'
PICKER = 'org.waytoys.PastePicker1'
KEY_CTRL, KEY_META, KEY_1, KEY_V, KEY_DOWN, KEY_ENTER = 29, 125, 2, 47, 108, 28
ORIGINAL = 'Waytoys clipboard 한글 확인\n두 번째 줄 · 27'
CURRENT = b'Waytoys newer clipboard fixture'


def wait_for(description, check, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(.04)
    raise TimeoutError(description)


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def build_input(work, protocol):
    header, code = work / 'fake-input-client.h', work / 'fake-input-protocol.c'
    subprocess.run(['wayland-scanner', 'client-header', protocol, header], check=True)
    subprocess.run(['wayland-scanner', 'private-code', protocol, code], check=True)
    wayland = shlex.split(subprocess.check_output(['pkg-config', '--cflags', '--libs', 'wayland-client'], text=True))
    subprocess.run(['cc', '-I', work, ARTIFACTS / 'input.c', code, '-o', work / 'input', *wayland], check=True)


def build_probe(work):
    qt = shlex.split(subprocess.check_output(['pkg-config', '--cflags', '--libs', 'Qt6Widgets'], text=True))
    subprocess.run(['c++', '-std=c++17', ROOT / 'scripts/paste-probe.cpp', '-o', work / 'probe', *qt], check=True)


def test(binaries, protocol, xvfb, click_paste):
    with tempfile.TemporaryDirectory(prefix='waytoys-qt-paste-') as directory, ExitStack() as cleanup:
        work = Path(directory)
        build_probe(work)
        if xvfb is None:
            build_input(work, protocol)
        socket = work / 'wayland-test'
        env = {**os.environ, 'XDG_RUNTIME_DIR': directory, 'WAYLAND_DISPLAY': str(socket),
               'XDG_SESSION_TYPE': 'wayland', 'XDG_CURRENT_DESKTOP': 'KDE',
               'QT_QPA_PLATFORM': 'wayland', 'ICED_BACKEND': 'tiny-skia', 'PYTHONDONTWRITEBYTECODE': '1'}
        for variable in ('DISPLAY', 'WAYLAND_SOCKET', 'XAUTHORITY', 'SESSION_MANAGER'):
            env.pop(variable, None)
        for part in ('CONFIG', 'DATA', 'CACHE', 'STATE'):
            folder = work / part.lower()
            folder.mkdir()
            env[f'XDG_{part}_HOME'] = str(folder)

        # Only the wl-copy scope uses the real user manager. wl-copy still
        # connects to the private compositor via its absolute socket path.
        env['WAYTOYS_TEST_HOST_BUS'] = os.environ['DBUS_SESSION_BUS_ADDRESS']
        env['WAYTOYS_TEST_HOST_RUNTIME'] = os.environ['XDG_RUNTIME_DIR']
        systemd_run = shutil.which('systemd-run')
        launcher = work / 'systemd-run'
        launcher.write_text('#!/bin/sh\n'
                            'export DBUS_SESSION_BUS_ADDRESS="$WAYTOYS_TEST_HOST_BUS"\n'
                            'export XDG_RUNTIME_DIR="$WAYTOYS_TEST_HOST_RUNTIME"\n'
                            f'exec {shlex.quote(systemd_run)} "$@"\n')
        launcher.chmod(0o700)
        env['PATH'] = str(work) + os.pathsep + env['PATH']

        def start(*argv, **kwargs):
            child = subprocess.Popen(argv, env=env, **kwargs)
            cleanup.callback(stop, child)
            return child

        def run(*argv):
            return subprocess.check_output(argv, env=env, timeout=12)

        daemon = start('dbus-daemon', '--session', '--nofork', '--print-address=1', stdout=subprocess.PIPE, text=True)
        env['DBUS_SESSION_BUS_ADDRESS'] = daemon.stdout.readline().strip()
        daemon.stdout.close()
        bus = dbus.bus.BusConnection(env['DBUS_SESSION_BUS_ADDRESS'])

        def call(name, path, method, signature='', *args):
            return bus.call_blocking(name, path, name, method, signature, args, timeout=5)

        def snapshot():
            return json.loads(call(PASTE, '/Paste', 'List', 'ssu', '', 'all', 0))

        def key(*keys):
            if xvfb:
                x11_keys = {KEY_META: 'Super_L', KEY_V: 'v', KEY_CTRL: 'Control_L', KEY_1: '1',
                            KEY_DOWN: 'Down', KEY_ENTER: 'Return'}
                run('xdotool', 'key', '--clearmodifiers', '+'.join(x11_keys[key] for key in keys))
            else:
                run(work / 'input', socket, *(str(key) for key in keys))

        def windows(caption, *args):
            return json.loads(run(sys.executable, ROOT / 'scripts/kwin-window-probe.py',
                                  '--caption', caption, *args))['windows']

        def open_picker():
            if env.get('WAYTOYS_TRACE_PASTE'):
                start(binaries / 'waytoys-paste')
            else:
                key(KEY_META, KEY_V)
            wait_for('Meta+V did not open the picker', lambda: bus.name_has_owner(PICKER))
            return wait_for('picker did not map', lambda: windows('Waytoys Clipboard'))[0]

        def set_clipboard(data):
            clipboard = start('wl-copy', '--foreground', '--type', 'text/plain', stdin=subprocess.PIPE)
            clipboard.stdin.write(data)
            clipboard.stdin.close()

        if xvfb:
            number = next(n for n in range(90, 200) if not Path(f'/tmp/.X{n}-lock').exists()
                          and not Path(f'/tmp/.X11-unix/X{n}').exists())
            env['DISPLAY'] = f':{number}'
            authority = work / 'Xauthority'
            authority.touch(mode=0o600)
            env['XAUTHORITY'] = str(authority)
            run('xauth', 'add', env['DISPLAY'], '.', os.urandom(16).hex())
            start(xvfb, env['DISPLAY'], '-screen', '0', '1280x720x24', '-nolisten', 'tcp', '-auth', authority)
            wait_for('Xvfb socket did not appear', Path(f'/tmp/.X11-unix/X{number}').exists)
            kwin_backend = ('--x11-display', env['DISPLAY'])
        else:
            kwin_backend = ('--virtual',)
        compositor = start('kwin_wayland', *kwin_backend, '--socket', socket.name,
                           '--no-lockscreen', '--no-kactivities')
        wait_for('private Wayland socket did not start', socket.exists)
        wait_for('global shortcuts did not start', lambda: bus.name_has_owner('org.kde.kglobalaccel'))
        start(sys.executable, ROOT / 'scripts/x11-session-fixture.py')
        run(sys.executable, ROOT / 'scripts/install-paste.py', '--binary', binaries / 'waytoys-paste', '--shortcut')
        start(binaries / 'waytoys', '--background')
        wait_for('runtime did not start', lambda: bus.name_has_owner(RUNTIME))
        wait_for('collector did not start', lambda: bus.name_has_owner(PASTE))
        collector = call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'GetConnectionUnixProcessID', 's', PASTE)
        cleanup.callback(subprocess.run, ['systemctl', '--user', 'stop', f'waytoys-clipboard-paste-{collector}-*.scope'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        call(RUNTIME, '/Waytoys', 'SetPasteEnabled', 's', 'true')
        wait_for('collector did not unlock', lambda: snapshot()['ready'] and not snapshot()['locked'])

        result = work / 'pastes.jsonl'
        probe = start(work / 'probe', result, *(['--insert-text'] if click_paste else []))
        wait_for('Qt consumer did not map', lambda: windows('WaytoysPasteProbe'))
        windows('WaytoysPasteProbe', '--place', '25', '25', '600', '280')
        if xvfb:
            nested = run('xdotool', 'search', '--onlyvisible', '--pid', str(compositor.pid)).splitlines()[0].decode()
            run('xdotool', 'windowfocus', '--sync', nested)
        if click_paste:
            set_clipboard(ORIGINAL.encode())
        else:
            key(KEY_CTRL, KEY_1)
        original = wait_for('source text did not reach history', lambda: snapshot()['listing']['entries'])[0]
        set_clipboard(CURRENT)
        wait_for('second copy did not reach history', lambda: len(snapshot()['listing']['entries']) == 2)
        assert [entry['preview'] for entry in snapshot()['listing']['entries']] == [CURRENT.decode(), ORIGINAL]

        open_picker()
        time.sleep(1)
        assert bus.name_has_owner(PICKER) and probe.poll() is None
        if env.get('WAYTOYS_TRACE_PASTE'):
            start(binaries / 'waytoys-paste')
        else:
            key(KEY_META, KEY_V)
        wait_for('second Meta+V did not close the picker', lambda: not bus.name_has_owner(PICKER))
        assert not result.exists(), 'picker toggle unexpectedly pasted text'
        print('Meta+V maps the picker and a second press closes it; the original window stays open.', flush=True)

        if click_paste:
            call(PASTE, '/Paste', 'Pin', 'xb', original['id'], True)
            x, y, _, _ = open_picker()['geometry']
            time.sleep(.2)
            run('xdotool', 'mousemove', str(x + 140), str(y + 198), 'click', '1')
        else:
            open_picker()
            key(KEY_DOWN)
            key(KEY_ENTER)
        wait_for('selecting an entry did not close the picker', lambda: not bus.name_has_owner(PICKER))
        data = run('wl-paste', '--no-newline', '--type', 'text/plain;charset=utf-8')
        assert data == ORIGINAL.encode(), 'restored selection differs from the chosen older entry'
        print('Picker selection replaced the newer clipboard with the older entry.', flush=True)
        if not click_paste:
            key(KEY_CTRL, KEY_V)
        wait_for('Qt consumer did not receive the selected text', result.exists)
        received = json.loads(result.read_text().splitlines()[-1])
        assert received == {'kind': 'text', 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}, received
        if click_paste:
            print(f'Click inserted text in the original Wayland window: {json.dumps(received)}', flush=True)
            open_picker()
            key(KEY_DOWN)
            key(KEY_ENTER)
            wait_for('Enter did not close the picker', lambda: not bus.name_has_owner(PICKER))
            wait_for('Enter did not insert a second item', lambda: len(result.read_text().splitlines()) == 2)
            expected = data + CURRENT
            received = json.loads(result.read_text().splitlines()[-1])
            assert received == {'kind': 'text', 'bytes': len(expected),
                                'sha256': hashlib.sha256(expected).hexdigest()}, received
            print(f'Enter appended the second item in the original Wayland window: {json.dumps(received)}', flush=True)
        else:
            print(f'Ctrl+V in the original Wayland window: {json.dumps(received)}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binaries', type=Path)
    parser.add_argument('protocol', type=Path, nargs='?', help='KWin fake-input.xml')
    parser.add_argument('--xvfb', type=Path, help='Send keys through a nested KWin window in a private X server')
    parser.add_argument('--click-paste', action='store_true', help='Verify automatic insertion after clicking the picker')
    args = parser.parse_args()
    if bool(args.protocol) == bool(args.xvfb):
        parser.error('supply either the protocol XML or --xvfb')
    if args.click_paste and not args.xvfb:
        parser.error('--click-paste requires --xvfb for pointer input')
    test(args.binaries.resolve(), args.protocol, args.xvfb.resolve() if args.xvfb else None, args.click_paste)
