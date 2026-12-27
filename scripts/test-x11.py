#!/usr/bin/env python3
"""Exercise real X11 frontends on a private Xvfb/KWin/D-Bus desktop.

Requires Xvfb, kwin_x11, xauth, xclip, xdotool, xrandr, qdbus6, Python
dbus/gi/Pillow/Xlib and built workspace binaries. No host shortcuts are changed.
The screen-lock service is a fixture; this does not test the real lock screen.
Clipboard scopes use the caller's systemd user manager with the isolated DISPLAY.
--kglobalacceld also tests the real KDE desktop launchers, shortcuts and tray actions.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import random
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from Xlib import X, Xatom, Xutil, display
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]

def wait_for(check, timeout=10):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            value = check()
            if value:
                return value
        except (subprocess.SubprocessError, ValueError, OSError) as error:
            last = error
        time.sleep(.1)
    raise RuntimeError(f'Timed out: {last}')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--xvfb', default='Xvfb')
    parser.add_argument('--binaries', type=Path, default=ROOT/'target/debug', help='Directory of workspace binaries')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--split-monitors', action='store_true', help='Also exercise two synthetic XRandR monitors')
    parser.add_argument('--stale-wayland', action='store_true', help='Inherit a stale Wayland socket name in X11 apps')
    parser.add_argument('--kglobalacceld', type=Path, help='Start this KDE shortcut server on the private display')
    args = parser.parse_args()
    binaries = args.binaries.resolve()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    processes = []
    handles = []
    results = {}
    shutil.copyfile(__file__, out/'test-x11.py')
    source_files = [p for folder in ('crates','kwin','scripts') for p in (ROOT/folder).rglob('*') if p.is_file() and p.suffix in ('.rs','.toml','.cpp','.js','.py','.sh')]
    source_files += [ROOT/'Cargo.toml', ROOT/'Cargo.lock', ROOT/'rust-toolchain.toml']
    manifest = {str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in source_files}
    (out/'source-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    (out/'environment.json').write_text(json.dumps({'time':time.strftime('%Y-%m-%dT%H:%M:%S%z'),'command':sys.argv,'cwd':str(ROOT),'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),'os':Path('/etc/os-release').read_text(),'kernel':os.uname().release,'rustc':subprocess.check_output(['rustc','--version'],cwd=ROOT,text=True).strip(),'python':sys.version},indent=2)+'\n')
    with tempfile.TemporaryDirectory(prefix='waytoys-x11-') as temporary:
        work = Path(temporary)
        env = os.environ.copy()
        env.pop('WAYLAND_DISPLAY', None)
        env.pop('WAYLAND_SOCKET', None)
        env.update(HOME=str(work), XDG_SESSION_TYPE='x11', QT_QPA_PLATFORM='xcb', XDG_CURRENT_DESKTOP='KDE',
                   XDG_CONFIG_HOME=str(work/'config'), XDG_DATA_HOME=str(work/'data'),
                   XDG_STATE_HOME=str(work/'state'), XDG_CACHE_HOME=str(work/'cache'),
                   XDG_RUNTIME_DIR=str(work/'runtime'), LIBGL_ALWAYS_SOFTWARE='1',
                   XDG_CONFIG_DIRS='/etc/xdg', XDG_DATA_DIRS='/usr/local/share:/usr/share',
                   KDE_APPLICATIONS_AS_SERVICE='0', KDE_APPLICATIONS_AS_SCOPE='0',
                   PYTHONDONTWRITEBYTECODE='1', KWIN_COMPOSE='O2')
        (work/'runtime').mkdir(mode=0o700)
        # Only the xclip scopes may reach the real user manager. Never start
        # desktop apps or a persistent Waytoys service on the host bus.
        real_systemd = shutil.which('systemd-run')
        env['WAYTOYS_TEST_SYSTEMD_BUS'] = env.get('DBUS_SESSION_BUS_ADDRESS', '')
        env['WAYTOYS_TEST_SYSTEMD_RUNTIME'] = os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')
        (work/'bin').mkdir()
        wrapper = work/'bin/systemd-run'
        wrapper.write_text(f'''#!/bin/sh
case "$1 $2 $3 $4 $5 $6 $7" in
    "--user --scope --quiet --collect --unit waytoys-clipboard-"*" xclip") ;;
    *) exit 64 ;;
esac
export DBUS_SESSION_BUS_ADDRESS="$WAYTOYS_TEST_SYSTEMD_BUS"
export XDG_RUNTIME_DIR="$WAYTOYS_TEST_SYSTEMD_RUNTIME"
exec {shlex.quote(real_systemd)} "$@"
''')
        wrapper.chmod(0o700)
        env['PATH'] = str(work/'bin')+os.pathsep+env['PATH']

        def record_command(command):
            record = [str(x) for x in command]
            if record[0] == 'xauth':
                record[-1] = '<ephemeral cookie>'
            with (out/'commands.jsonl').open('a') as log:
                log.write(json.dumps(record,ensure_ascii=False)+'\n')
        def run(*command, **kwargs):
            record_command(command)
            return subprocess.run([str(x) for x in command], cwd=ROOT, env=env,
                                  check=True, capture_output=True, timeout=15, **kwargs)

        def start(name, *command):
            record_command(command)
            log = open(out/(name+'.log'), 'wb')
            handles.append(log)
            process = subprocess.Popen([str(x) for x in command], cwd=ROOT, env=env,
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            processes.append(process)
            return process

        def dbus(service, path, method, *values):
            return run('qdbus6', service, path, method, *values).stdout.decode().strip()

        def runtime(method='Status', *values):
            return json.loads(dbus('org.waytoys.Runtime1', '/Waytoys', 'org.waytoys.Runtime1.'+method, *values))

        def has_service(service):
            return dbus('org.freedesktop.DBus', '/org/freedesktop/DBus',
                        'org.freedesktop.DBus.NameHasOwner', service) == 'true'

        def tray(action):
            value = json.loads(run('/usr/bin/python3', ROOT/'scripts/test-tray-action.py',
                                   '--pid', runtime_process.pid, action).stdout)
            assert value['pid'] == runtime_process.pid, value
            results.setdefault('tray', []).append(value['action'])

        def install(kind, *options):
            try:
                output = run('/usr/bin/python3', ROOT/f'scripts/install-{kind}.py', *options)
            except subprocess.CalledProcessError as error:
                raise AssertionError(error.stderr.decode()) from error
            with (out/'install.log').open('ab') as log:
                log.write(output.stdout + output.stderr)

        def window(name):
            return run('xdotool', 'search', '--onlyvisible', '--name', '^'+name+'$').stdout.decode().splitlines()[-1]

        def keys(name, key):
            run('xdotool', 'windowactivate', '--sync', window(name))
            run('xdotool', 'key', '--clearmodifiers', key)
            time.sleep(.2)

        def screenshot(name):
            run('/usr/bin/python3', '-c', 'from PIL import ImageGrab; import os,sys; ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).save(sys.argv[1])', out/(name+'.png'))

        def split_monitors():
            run('xrandr', '--setmonitor', 'X11-left', '640/200x720/220+0+0', 'screen')
            run('xrandr', '--setmonitor', 'X11-right', '640/200x720/220+640+0', 'none')

        def join_monitors():
            run('xrandr', '--delmonitor', 'X11-right')
            run('xrandr', '--delmonitor', 'X11-left')

        def check_split_editor():
            split_monitors()
            config = work/'editor-checks'
            left = config/'outputs/output-X11-left.json'
            right = config/'outputs/output-X11-right.json'
            report = results['split_editor'] = {}
            def opened(name, output='left', count=1):
                wait_for(lambda: (out/f'{name}.log').read_text().count(
                    f'editor opened output=X11-{output} backend=x11') >= count)
            def edit(name, *options, output='left'):
                process = start(name, binaries/'waytoys-zones-editor', '--config-dir', config,
                                '--output', f'X11-{output}', *options)
                opened(name, output)
                return process
            def info(path):
                return json.loads(path.read_text())['custom-layouts'][0]['info']
            def click(x, y):
                run('xdotool', 'mousemove', x, y, 'click', '1')

            # A drag leaving this surface and returning with the button down
            # must not resume the cancelled resize.
            editor = edit('divider-leave')
            run('xdotool', 'mousemove', '213', '300', 'mousedown', '1',
                'mousemove', '261', '300', 'mousemove', '720', '300',
                'mousemove', '277', '300', 'mouseup', '1')
            run('xdotool', 'key', '--clearmodifiers', 'ctrl+s')
            assert editor.wait(timeout=5) == 0
            report['cancelled_divider'] = info(left)['columns-percentage']
            assert report['cancelled_divider'] == [3333, 3333, 3334], report

            editor = edit('divider-save')
            run('xdotool', 'mousemove', '213', '300', 'mousedown', '1',
                'mousemove', '277', '300', 'mouseup', '1')
            click(64, 32)
            click(470, 396)  # Stay
            click(64, 32)
            click(164, 396)  # Save and switch
            opened('divider-save', 'right')
            report['saved_divider'] = info(left)['columns-percentage']
            assert report['saved_divider'] == [4333, 2333, 3334], report
            run('xdotool', 'key', 'Tab', 's')
            click(704, 32)
            click(956, 396)  # Discard and switch back
            opened('divider-save', count=2)
            assert not right.exists()
            run('xdotool', 'key', 'Escape')
            assert editor.wait(timeout=5) == 0
            report['switch_discard'] = True

            def zone_count():
                return len({cell for row in info(left)['cell-child-map'] for cell in row})
            editor = edit('keyboard-split')
            run('xdotool', 'key', 'Tab', 's', 'ctrl+s')
            assert editor.wait(timeout=5) == 0
            report['keyboard_split'] = zone_count()
            assert report['keyboard_split'] == 4
            editor = edit('keyboard-merge')
            run('xdotool', 'key', 'Tab', 'Delete')
            click(260, 396)  # Confirm merge
            run('xdotool', 'key', 'ctrl+s')
            assert editor.wait(timeout=5) == 0
            report['keyboard_merge'] = zone_count()
            assert report['keyboard_merge'] == 3

            canvas = ROOT/'crates/waytoys-zones-editor/examples/canvas-overlap.json'
            before = left.read_bytes()
            view = edit('canvas-preview', '--preview', canvas)
            run('xdotool', 'mousemove', '64', '32', 'mousedown', '1', 'mousemove', '720', '32',
                'mousemove', '64', '32', 'mouseup', '1')
            time.sleep(.3)
            assert 'output=X11-right' not in (out/'canvas-preview.log').read_text()
            click(64, 32)
            opened('canvas-preview', 'right')
            click(950, 350)
            run('xdotool', 'key', '--clearmodifiers', 'ctrl+s')
            screenshot('canvas-preview')
            assert view.poll() is None
            run('xdotool', 'key', 'Escape')
            assert view.wait(timeout=5) == 0
            assert left.read_bytes() == before and not right.exists()
            report['read_only_preview'] = True

            editor = edit('removed-output', output='right')
            click(750, 300)
            join_monitors()
            # A save can arrive before the periodic topology check.
            run('xdotool', 'key', '--clearmodifiers', 'ctrl+s')
            report['removed_output_save'] = {'exit': editor.wait(timeout=5), 'written': right.exists()}
            assert report['removed_output_save'] == {'exit': 1, 'written': False}, report
            assert '화면 구성이 변경' in (out/'removed-output.log').read_text()
            assert left.read_bytes() == before and not right.exists()
            report['removed_output_unchanged'] = True

        try:
            number = next(n for n in range(90, 200) if not Path(f'/tmp/.X{n}-lock').exists() and not Path(f'/tmp/.X11-unix/X{n}').exists())
            env['DISPLAY'] = f':{number}'
            env['XAUTHORITY'] = str(work/'auth')
            (work/'auth').touch(mode=0o600)
            run('xauth', '-f', work/'auth', 'add', env['DISPLAY'], '.', os.urandom(16).hex())
            start('xvfb', args.xvfb, env['DISPLAY'], '-screen', '0', '1280x720x24', '-nolisten', 'tcp', '-auth', work/'auth')
            wait_for(lambda: run('xdpyinfo'))
            # No activation directories. An absent service must stay absent
            # instead of starting another desktop or portal in the host environment.
            config = work/'bus.conf'
            config.write_text('<busconfig><type>session</type>'
                              f'<listen>unix:path={work/"bus"}</listen>'
                              '<policy context="default"><allow send_destination="*"/>'
                              '<allow receive_sender="*"/><allow own="*"/></policy></busconfig>')
            bus = subprocess.Popen(['dbus-daemon', f'--config-file={config}', '--nofork', '--print-address=1'],
                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            processes.append(bus)
            env['DBUS_SESSION_BUS_ADDRESS'] = bus.stdout.readline().strip()
            assert env['DBUS_SESSION_BUS_ADDRESS'].startswith(f'unix:path={work}/bus,')
            start('lock-fixture', '/usr/bin/python3', ROOT/'scripts/x11-session-fixture.py')
            if args.kglobalacceld:
                with patch.dict(env, QT_LOGGING_RULES='*globalaccel*.debug=true'):
                    accel = start('kglobalaccel', args.kglobalacceld)
                wait_for(lambda: has_service('org.kde.kglobalaccel'))
            start('kwin', 'kwin_x11', '--replace')
            wait_for(lambda: dbus('org.kde.KWin', '/KWin', 'org.kde.KWin.supportInformation'))
            if args.kglobalacceld:
                import dbus as dbus_client
                session = dbus_client.bus.BusConnection(env['DBUS_SESSION_BUS_ADDRESS'])
                def shortcut_api():
                    proxy = session.get_object('org.kde.kglobalaccel', '/kglobalaccel')
                    return dbus_client.Interface(proxy, 'org.kde.KGlobalAccel')
                shortcuts = shortcut_api()
                def owners():
                    return {key: sorted([str(info[2]), str(info[0])] for info in shortcuts.getGlobalShortcutsByKey(code))
                            for key, code in [('Meta+V', 0x10000056), ('Meta+Shift+S', 0x12000053), ('Print', 0x01000009)]}
                # There is no plasmashell on the isolated display. Model its
                # existing clipboard action in the real shortcut daemon.
                if not owners()['Meta+V']:
                    plasma = dbus_client.Array(['plasmashell', 'show-on-mouse-pos', 'Plasma', 'Clipboard'], signature='s')
                    shortcuts.doRegister(plasma)
                    shortcuts.setShortcut(plasma, dbus_client.Array([0x10000056], signature='i'), dbus_client.UInt32(6))
                results['shortcuts_before'] = owners()
                assert results['shortcuts_before']['Meta+V'] == [['plasmashell', 'show-on-mouse-pos']]
                install('desktop', '--binary', binaries/'waytoys-settings')
                for kind in ('paste', 'capture'):
                    try:
                        install(kind, '--binary', binaries/f'waytoys-{kind}', '--shortcut')
                    finally:
                        backup = work/f'state/waytoys/{kind}-shortcut.json'
                        if backup.exists():
                            results[f'{kind}_backup'] = json.loads(backup.read_text())
                        results[f'after_{kind}'] = owners()
                results['shortcuts_assigned'] = owners()
                assert results['shortcuts_assigned'] == {
                    'Meta+V': [['org.waytoys.Paste.desktop', '_launch']],
                    'Meta+Shift+S': [['org.waytoys.Capture.desktop', '_launch']],
                    'Print': results['shortcuts_before']['Print'],
                }, results['shortcuts_assigned']
                def saved_shortcuts():
                    rc = (work/'config/kglobalshortcutsrc').read_text()
                    return all(f'org.waytoys.{name}.desktop' in rc for name in ('Paste', 'Capture'))
                wait_for(saved_shortcuts)
                accel.terminate()
                accel.wait(timeout=5)
                wait_for(lambda: not has_service('org.kde.kglobalaccel'))
                start('kglobalaccel-restart', args.kglobalacceld)
                wait_for(lambda: has_service('org.kde.kglobalaccel'))
                shortcuts = shortcut_api()
                results['shortcuts_after_restart'] = owners()
                assert results['shortcuts_after_restart'] == results['shortcuts_assigned']
            if args.stale_wayland:
                env['WAYLAND_DISPLAY'] = 'waytoys-missing-display'
                results['stale_wayland'] = True
            runtime_process = start('runtime', binaries/'waytoys', '--background', '--app-config-dir', work/'app', '--config-dir', work/'zones')
            wait_for(lambda: runtime())
            result = runtime('SetZonesEnabled', 'true')
            assert result['ready'], result
            results['runtime_ready'] = True
            if args.kglobalacceld:
                for action in ('open', 'settings'):
                    tray(action)
                    wait_for(lambda: window('Waytoys'))
                    dbus('org.waytoys.Settings1', '/Settings', 'org.waytoys.Settings1.Close', '')
                    wait_for(lambda: not has_service('org.waytoys.Settings1'))
                tray('capture')
                wait_for(lambda: window('waytoys-capture'))
                run('xdotool', 'key', 'Escape')
                wait_for(lambda: not has_service('org.waytoys.Capture1'))
            outputs = json.loads(run(binaries/'waytoys-zones-editor', '--list-outputs', '--json').stdout)
            assert outputs[0]['logical_size'] == [1280,720], outputs
            results['outputs'] = outputs
            if args.split_monitors:
                check_split_editor()

            editor = start('editor', binaries/'waytoys-zones-editor', '--config-dir', work/'zones')
            wait_for(lambda: window('waytoys-zones-editor'))
            run('xdotool', 'mousemove', '200', '250', 'click', '1')
            time.sleep(.2)
            screenshot('editor')
            run('xdotool', 'key', '--clearmodifiers', 'ctrl+s')
            assert editor.wait(timeout=5) == 0
            layout = json.loads(next((work/'zones/outputs').glob('*.json')).read_text())
            results['saved_layout'] = layout

            start('capture-probe', ROOT/'target/capture-probe')
            wait_for(lambda: window('WaytoysCaptureProbe'))
            if args.kglobalacceld:
                picker_bus = 'org.waytoys.PastePicker1'
                time.sleep(.3)
                run('xdotool', 'windowactivate', '--sync', window('WaytoysCaptureProbe'))
                run('xdotool', 'key', '--clearmodifiers', 'Super_L+v')
                first = int(wait_for(lambda: window('Waytoys Clipboard')))
                time.sleep(.6)
                toggle = results['meta_v'] = {'before': session.get_name_owner(picker_bus), 'window': first}
                toggle['active'] = int(run('xdotool', 'getactivewindow').stdout)
                toggle['focus'] = int(run('xdotool', 'getwindowfocus', '-f').stdout)
                toggle['title'] = run('xdotool', 'getactivewindow', 'getwindowname').stdout.decode().strip()
                screenshot('meta-v')
                assert toggle['active'] == first, toggle
                with patch.dict(os.environ, env), closing(display.Display(env['DISPLAY'])) as server:
                    selected = server.create_resource_object('window', first)
                    selected.change_attributes(event_mask=X.FocusChangeMask | X.StructureNotifyMask)
                    server.sync()
                    # A bare keyboard grab must not dismiss the picker.
                    assert server.screen().root.grab_keyboard(False, X.GrabModeAsync, X.GrabModeAsync,
                                                               X.CurrentTime) == X.GrabSuccess
                    try:
                        time.sleep(.35)
                        assert session.get_name_owner(picker_bus) == toggle['before']
                    finally:
                        server.ungrab_keyboard(X.CurrentTime)
                        server.sync()
                    time.sleep(.2)
                    assert session.get_name_owner(picker_bus) == toggle['before']
                    results['grab_keeps_picker'] = True
                    run('xdotool', 'key', '--clearmodifiers', 'Super_L+v')
                    time.sleep(.8)
                    server.sync()
                    toggle['events'] = []
                    while server.pending_events():
                        event = server.next_event()
                        toggle['events'].append([type(event).__name__, getattr(event, 'mode', None)])
                    if has_service(picker_bus):
                        toggle['after'] = session.get_name_owner(picker_bus)
                        toggle['same_window'] = first == int(window('Waytoys Clipboard'))
                        raise AssertionError(toggle)
                results['meta_v_toggle'] = True
                # A real change of focus should still dismiss the window.
                run('xdotool', 'key', '--clearmodifiers', 'Super_L+v')
                picker = wait_for(lambda: window('Waytoys Clipboard'))
                wait_for(lambda: run('xdotool', 'getactivewindow').stdout.decode().strip() == picker)
                run('xdotool', 'windowactivate', '--sync', window('WaytoysCaptureProbe'))
                wait_for(lambda: not has_service(picker_bus))
                results['focus_change_closes_picker'] = True
                wait_for(lambda: runtime()['ready'])
            def probe(place=None, opacity=None):
                command = ['/usr/bin/python3', ROOT/'scripts/kwin-window-probe.py', '--caption', 'WaytoysCaptureProbe']
                if place:
                    command += ['--place', *place]
                if opacity is not None:
                    command += ['--opacity', opacity]
                return json.loads(run(*command).stdout)['windows'][0]
            def geometry(place=None):
                return probe(place)['geometry']
            def begin_drag():
                geometry([300, 150, 620, 320])
                run('xdotool', 'mousemove', '400', '165', 'mousedown', '1')
                time.sleep(.1)
                run('xdotool', 'mousemove', '420', '185', 'keydown', 'Shift_L', 'mousemove', str(tx), str(ty))
                time.sleep(.35)

            def drop():
                run('xdotool', 'mouseup', '1', 'keyup', 'Shift_L')
                time.sleep(.3)
                return geometry()

            layout_path = next((work/'zones/outputs').glob('*.json'))
            preview = json.loads(run(binaries/'waytoys-zones', 'preview', layout_path, '0', '1280', '720').stdout)
            target = preview['zones'][-1]['rect']
            tx,ty = target['x']+target['width']//2,target['y']+target['height']//2
            geometry([300,150,500,320])
            run('xdotool', 'mousemove', '400', '165', 'mousedown', '1')
            time.sleep(.1)
            run('xdotool', 'mousemove', '420', '185', 'keydown', 'Shift_L', 'mousemove', str(tx), str(ty))
            time.sleep(.4)
            screenshot('zones-drag')
            run('xdotool', 'mouseup', '1')
            time.sleep(.3)
            run('xdotool', 'keyup', 'Shift_L')
            actual = geometry()
            expected = [target[k] for k in ('x','y','width','height')]
            assert all(abs(a-b)<=1 for a,b in zip(actual,expected)), (actual,expected)
            results['zones_snap'] = actual
            # Esc must restore the initial native frame without applying a zone.
            origin = geometry([300,150,500,320])
            run('xdotool', 'mousemove', '400', '165', 'mousedown', '1')
            time.sleep(.1)
            run('xdotool', 'mousemove', '420', '185', 'keydown', 'Shift_L', 'mousemove', str(tx), str(ty))
            time.sleep(.2)
            run('xdotool', 'key', 'Escape', 'mouseup', '1', 'keyup', 'Shift_L')
            time.sleep(.2)
            cancelled = geometry()
            results['zones_escape_frames'] = {'before':origin,'after':cancelled}
            assert cancelled == origin, (cancelled,origin)
            results['zones_escape'] = True

            # A real X11 dock reserves a work area. Check the independently
            # calculated CLI layout, and an oversized client at the right edge.
            with patch.dict(os.environ, env), closing(display.Display(env['DISPLAY'])) as server:
                root = server.screen().root
                panel = root.create_window(0, 0, 1280, 48, 0, X.CopyFromParent, background_pixel=0x333333)
                panel.set_wm_name('WaytoysPanelProbe')
                panel.set_wm_class('panel-probe', 'PanelProbe')
                panel.set_wm_normal_hints(flags=Xutil.USPosition)
                atom = server.intern_atom
                panel.change_property(atom('_NET_WM_WINDOW_TYPE'), Xatom.ATOM, 32,
                                      [atom('_NET_WM_WINDOW_TYPE_DOCK')])
                panel.change_property(atom('_NET_WM_STRUT_PARTIAL'), Xatom.CARDINAL, 32,
                                      [0, 0, 48, 0, 0, 0, 0, 0, 0, 1279, 0, 0])
                panel.map()
                server.sync()
                wait_for(lambda: probe()['workArea'] == [0, 48, 1280, 672])
                panel.configure(x=0, y=0)
                server.sync()
                wait_for(lambda: root.translate_coords(panel, 0, 0).y == 0)
                results['kwin_work_area'] = probe()['workArea']
                zones = json.loads(run(binaries/'waytoys-zones', 'preview', layout_path, '0', '1280', '672').stdout)
                rect = zones['zones'][-1]['rect']
                expected = [rect['x'], rect['y'] + 48, rect['width'], rect['height']]

                begin_drag()
                def preview_visible():
                    screenshot('panel-drag')
                    with Image.open(out/'panel-drag.png') as image:
                        # Window 1 has a white top border below the panel.
                        return (image.getpixel((60, 24)) == (51, 51, 51)
                                and image.getpixel((60, expected[1])) == (255, 255, 255))
                wait_for(preview_visible, timeout=4)
                actual = drop()
                results['panel_snap'] = {'actual':actual, 'expected':expected}
                assert actual == expected, (actual, expected)

                client = server.create_resource_object('window', int(window('WaytoysCaptureProbe')))
                hints = client.get_wm_normal_hints()
                client.set_wm_normal_hints(flags=Xutil.PMinSize, min_width=600, min_height=120)
                server.sync()
                begin_drag()
                wide = drop()
                results['panel_oversized'] = wide
                assert wide[2] >= 600 and wide[0]+wide[2] == 1280 and wide[1] == expected[1], wide
                # Move the reservation during the drag. The expanded frame
                # must end at the new edge, including its decoration.
                begin_drag()
                panel.configure(x=1232, y=0, width=48, height=720)
                panel.change_property(atom('_NET_WM_STRUT_PARTIAL'), Xatom.CARDINAL, 32,
                                      [0, 48, 0, 0, 0, 0, 0, 719, 0, 0, 0, 0])
                server.sync()
                wait_for(lambda: probe()['workArea'] == [0, 0, 1232, 720])
                moved = drop()
                results['panel_moved_during_drag'] = moved
                assert moved[0]+moved[2] == 1232 and moved[1:] == [16, wide[2], 688], moved
                client.set_wm_normal_hints(hints)
                panel.destroy()
                server.sync()
                wait_for(lambda: probe()['workArea'] == [0, 0, 1280, 720])
                begin_drag()
                restored = drop()
                assert restored == results['zones_snap'], restored
                results['panel_removed'] = restored

            # The Ctrl range includes spacing between adjacent columns.
            previous = preview['zones'][-2]['rect']
            combined = [previous['x'], target['y'], target['x'] + target['width'] - previous['x'], target['height']]
            union = results['ctrl_combined'] = {'expected': combined}
            for mode in ('immediate', 'queued', 'release_ctrl_first'):
                begin_drag()
                run('xdotool', 'keydown', 'Control_R')
                time.sleep(.25)
                run('xdotool', 'mousemove', previous['x'] + previous['width']//2, ty)
                time.sleep(.25)
                if mode == 'queued':
                    # Queue at least one 32ms KWin update before releasing
                    # the keys. Resume inside the 150ms reply deadline.
                    runtime_process.send_signal(signal.SIGSTOP)
                    try:
                        time.sleep(.065)
                        run('xdotool', 'mouseup', '1', 'keyup', 'Control_R', 'keyup', 'Shift_L')
                    finally:
                        runtime_process.send_signal(signal.SIGCONT)
                elif mode == 'release_ctrl_first':
                    run('xdotool', 'keyup', 'Control_R', 'mouseup', '1', 'keyup', 'Shift_L')
                else:
                    run('xdotool', 'mouseup', '1', 'keyup', 'Control_R', 'keyup', 'Shift_L')
                time.sleep(.35)
                union[mode] = geometry()
            assert union['immediate'] == union['queued'] == combined, union
            assert union['release_ctrl_first'] == [previous[k] for k in ('x','y','width','height')], union

            # Start with a non-default opacity so restoring to 1.0 cannot pass.
            opacity = results['opacity'] = {}
            def check_opacity(step, expected):
                def matches():
                    observation = probe()
                    opacity[step] = observation['opacity']
                    return abs(opacity[step] - expected) < .001
                try:
                    wait_for(matches, timeout=1.5)
                except RuntimeError as error:
                    screenshot('opacity-failure')
                    raise AssertionError((step, probe(), expected, runtime()['ready'])) from error
            def escape_drag():
                run('xdotool', 'key', 'Escape', 'mouseup', '1', 'keyup', 'Shift_L')
                time.sleep(.25)
            def preferences(**values):
                (work/'zones/preferences.json').write_text(json.dumps(values))
                assert runtime('Reload', '')['ready']

            probe(opacity=.8)
            check_opacity('initial', .8)
            begin_drag()
            check_opacity('drag', .4)
            run('xdotool', 'keyup', 'Shift_L')
            time.sleep(.2)
            check_opacity('release_shift', .8)
            run('xdotool', 'keydown', 'Shift_L')
            time.sleep(.2)
            check_opacity('press_shift_again', .4)
            screenshot('transparent-drag')
            escape_drag()
            check_opacity('escape', .8)
            begin_drag()
            assert drop() == results['zones_snap']
            check_opacity('drop', .8)

            begin_drag()
            check_opacity('before_pause', .4)
            runtime_process.send_signal(signal.SIGSTOP)
            try:
                time.sleep(.8)
                check_opacity('unresponsive', .8)
            finally:
                runtime_process.send_signal(signal.SIGCONT)
            wait_for(lambda: abs(probe()['opacity'] - .4) < .001)
            check_opacity('resumed', .4)
            runtime('SetZonesEnabled', 'false')
            check_opacity('disabled', .8)
            escape_drag()
            assert runtime('SetZonesEnabled', 'true')['ready']

            # Respect changes from another script during or after an active
            # move, even if the new value happens to equal our earlier dim.
            begin_drag()
            check_opacity('before_external', .4)
            probe(opacity=.65)
            escape_drag()
            check_opacity('external_after_escape', .65)
            probe(opacity=.8)
            begin_drag()
            run('xdotool', 'keyup', 'Shift_L')
            time.sleep(.2)
            check_opacity('released_before_external', .8)
            probe(opacity=.4)
            time.sleep(.2)
            runtime('SetZonesEnabled', 'false')
            check_opacity('external_after_disable', .4)
            escape_drag()
            assert runtime('SetZonesEnabled', 'true')['ready']
            probe(opacity=.8)

            preferences(make_dragged_window_transparent=False)
            begin_drag()
            check_opacity('preference_off', .8)
            assert drop() == results['zones_snap']
            preferences(excluded_apps=probe()['app'])
            begin_drag()
            check_opacity('excluded', .8)
            escape_drag()
            preferences(make_dragged_window_transparent=True)
            begin_drag()
            check_opacity('before_lock', .4)
            dbus('org.freedesktop.ScreenSaver', '/ScreenSaver', 'org.freedesktop.ScreenSaver.SetActive', 'true')
            wait_for(lambda: not runtime()['ready'])
            check_opacity('locked', .8)
            escape_drag()
            dbus('org.freedesktop.ScreenSaver', '/ScreenSaver', 'org.freedesktop.ScreenSaver.SetActive', 'false')
            wait_for(lambda: runtime()['ready'])
            probe(opacity=1.0)
            start('paste-probe', ROOT/'target/paste-probe', out/'pasted.jsonl')
            wait_for(lambda: window('WaytoysPasteProbe'))
            runtime('SetPasteEnabled', 'true')
            wait_for(lambda: runtime()['paste_ready'])
            keys('WaytoysPasteProbe', 'ctrl+1')
            def history():
                return json.loads(run(binaries/'waytoys-paste', '--status').stdout)['listing']
            wait_for(lambda: history().get('entries'))
            results['text_history'] = history()
            keys('WaytoysPasteProbe', 'ctrl+2')
            wait_for(lambda: len(history()['entries']) >= 2)
            before = len(history()['entries'])
            keys('WaytoysPasteProbe', 'ctrl+3')
            time.sleep(.4)
            assert len(history()['entries']) == before
            results['sensitive_excluded'] = True

            settings = start('settings', binaries/'waytoys-settings', '--app-config-dir', work/'app', '--config-dir', work/'zones')
            def settings_visible():
                if settings.poll() is not None:
                    raise AssertionError((out/'settings.log').read_text())
                return window('Waytoys')
            wait_for(settings_visible)
            results['x11_settings'] = True
            screenshot('settings')
            dbus('org.waytoys.Settings1', '/Settings', 'org.waytoys.Settings1.Close', '')
            assert settings.wait(timeout=5) == 0
            geometry([100,100,500,320])
            time.sleep(.4)
            screenshot('capture-before')

            if args.kglobalacceld:
                run('xdotool', 'key', '--clearmodifiers', 'Super_L+Shift_L+s')
            else:
                capture = start('capture', binaries/'waytoys-capture')
            wait_for(lambda: window('waytoys-capture'))
            run('xdotool', 'mousemove', '150', '150', 'mousedown', '1', 'mousemove', '450', '350')
            time.sleep(.2)
            screenshot('capture-selection')
            run('xdotool', 'mouseup', '1')
            if args.kglobalacceld:
                wait_for(lambda: not has_service('org.waytoys.Capture1'))
            else:
                assert capture.wait(timeout=8) == 0
            png = run('xclip', '-selection', 'clipboard', '-out', '-target', 'image/png').stdout
            saved = work/'Pictures/Screenshots'
            files = list(saved.glob('*.png'))
            assert len(files) == 1 and files[0].read_bytes() == png
            assert files[0].stat().st_mode & 0o077 == 0
            capture_settings = work/'app/capture.json'
            assert not capture_settings.exists()
            results['capture_auto_saved_by_default'] = True
            (out/'captured.png').write_bytes(png)
            with Image.open(out/'captured.png') as im:
                assert im.size == (300,200), im.size
                results['capture_size'] = list(im.size)
                with Image.open(out/'capture-before.png') as before_image:
                    assert im.convert('RGB').tobytes() == before_image.crop((150,150,450,350)).convert('RGB').tobytes()
            wait_for(lambda: len(history()['entries']) > before)
            keys('WaytoysPasteProbe', 'ctrl+v')
            pasted = json.loads((out/'pasted.jsonl').read_text().splitlines()[-1])
            with Image.open(out/'captured.png') as im:
                assert pasted['sha256'] == hashlib.sha256(im.convert('RGBA').tobytes()).hexdigest()
            results['qt_image_paste'] = pasted
            cancel = start('capture-cancel', binaries/'waytoys-capture')
            wait_for(lambda: window('waytoys-capture'))
            run('xdotool', 'key', 'Escape')
            assert cancel.wait(timeout=5) == 0
            assert png == run('xclip', '-selection', 'clipboard', '-out', '-target', 'image/png').stdout
            assert list(saved.glob('*.png')) == files
            results['capture_cancel_preserves_clipboard'] = True
            def unchanged_png():
                return (list(saved.glob('*.png')) == files and files[0].read_bytes() == png
                        and png == run('xclip', '-selection', 'clipboard', '-out', '-target', 'image/png').stdout)
            checked = run(binaries/'waytoys-capture', '--check')
            results['capture_check'] = checked.stdout.decode().strip()
            assert 'x11=0,0 1280x720' in results['capture_check'] and unchanged_png()
            for reason in ('right-click', 'lock', 'terminate'):
                capture = start('cancel-'+reason, binaries/'waytoys-capture')
                wait_for(lambda: window('waytoys-capture'))
                run('xdotool', 'mousemove', 180, 200, 'mousedown', 1, 'mousemove', 360, 320)
                try:
                    if reason == 'right-click':
                        run('xdotool', 'click', 3)
                    elif reason == 'lock':
                        dbus('org.freedesktop.ScreenSaver', '/ScreenSaver',
                             'org.freedesktop.ScreenSaver.SetActive', 'true')
                    else:
                        capture.terminate()
                    assert capture.wait(timeout=5) == 0
                finally:
                    run('xdotool', 'mouseup', 1)
                    if reason == 'lock':
                        dbus('org.freedesktop.ScreenSaver', '/ScreenSaver',
                             'org.freedesktop.ScreenSaver.SetActive', 'false')
                wait_for(lambda: runtime()['ready'] and runtime()['paste_ready'])
                results['capture_cancel_'+reason] = unchanged_png()
                assert results['capture_cancel_'+reason], reason
            # Only the first, direct image test above sends Ctrl+V. From here
            # on, the picker must deliver each selected item exactly once.
            def pastes():
                return [json.loads(line) for line in (out/'pasted.jsonl').read_text().splitlines()]
            consumer = window('WaytoysPasteProbe')
            def open_picker(target=consumer, source='runtime'):
                run('xdotool', 'windowactivate', '--sync', target)
                if source == 'shortcut':
                    run('xdotool', 'key', '--clearmodifiers', 'Super_L+v')
                elif source == 'tray':
                    tray('paste')
                else:
                    runtime('ShowPaste', '')
                picker = wait_for(lambda: window('Waytoys Clipboard'))
                wait_for(lambda: run('xdotool', 'getactivewindow').stdout.decode().strip() == picker)
                time.sleep(.3)
                return picker
            def picker_closed():
                return not has_service('org.waytoys.PastePicker1')
            if args.kglobalacceld:
                open_picker(source='tray')
                run('xdotool', 'key', 'Escape')
                wait_for(picker_closed)
            text_id = results['text_history']['entries'][0]['id']
            dbus('org.waytoys.Paste1', '/Paste', 'org.waytoys.Paste1.Pin', str(text_id), 'true')
            open_picker(source='shortcut' if args.kglobalacceld else 'runtime')
            screenshot('picker')
            run('xdotool', 'type', '--clearmodifiers', 'Waytoys clipboard')
            time.sleep(.3)
            run('xdotool', 'key', 'Return')
            wait_for(picker_closed)
            expected_text = 'Waytoys clipboard 한글 확인\n두 번째 줄 · 27'.encode()
            assert run('xclip', '-selection', 'clipboard', '-out', '-target', 'UTF8_STRING').stdout == expected_text
            wait_for(lambda: len(pastes()) >= 2, timeout=2)
            text_paste = pastes()[-1]
            assert text_paste == {'kind':'text', 'bytes':len(expected_text), 'sha256':hashlib.sha256(expected_text).hexdigest()}, text_paste
            results['picker_text_paste'] = text_paste
            picker = open_picker()
            # The pinned text is first, followed by the most recent image.
            run('xdotool', 'mousemove', '--window', picker, '140', '247', 'click', '1')
            wait_for(picker_closed)
            wait_for(lambda: len(pastes()) >= 3, timeout=2)
            assert pastes() == [pasted, text_paste, pasted], pastes()
            results['picker_image_paste'] = pastes()[-1]

            # Held modifiers must leave the new selection available for manual
            # paste, without typing a different shortcut or releasing the key.
            picker = open_picker()
            run('xdotool', 'keydown', 'Shift_L', 'mousemove', '--window', picker, '140', '170', 'click', '1')
            wait_for(picker_closed)
            run('xdotool', 'keyup', 'Shift_L')
            assert run('xclip', '-selection', 'clipboard', '-out', '-target', 'UTF8_STRING').stdout == expected_text
            open_picker()
            run('xdotool', 'key', 'Escape')
            wait_for(picker_closed)
            assert len(pastes()) == 3, pastes()
            results['modifier_and_escape_skip_paste'] = True

            # Exercise an actual QTextEdit, then close its top-level while the
            # picker is open. The other Qt window must never receive that paste.
            inserted = out/'inserted.jsonl'
            editor = start('text-editor', ROOT/'target/paste-probe', inserted, '--insert-text')
            editor_id = wait_for(lambda: run('xdotool', 'search', '--all', '--onlyvisible', '--pid', str(editor.pid),
                                             '--name', '^WaytoysPasteProbe$').stdout.decode().strip())
            open_picker(editor_id)
            run('xdotool', 'key', 'Return')
            wait_for(picker_closed)
            wait_for(inserted.exists)
            assert [json.loads(line) for line in inserted.read_text().splitlines()] == [text_paste]
            results['qt_text_insertion'] = True
            open_picker(editor_id)
            editor.terminate()
            editor.wait(timeout=5)
            run('xdotool', 'key', 'Down', 'Return')
            wait_for(picker_closed)
            assert len(pastes()) == 3, pastes()
            assert png == run('xclip', '-selection', 'clipboard', '-out', '-target', 'image/png').stdout
            assert '자동 붙여넣기 실패' not in (out/'runtime.log').read_text()
            results['closed_target_skips_paste'] = True
            image_id = next(e['id'] for e in history()['entries'] if (e['width'],e['height']) == (300,200))
            dbus('org.waytoys.Paste1', '/Paste', 'org.waytoys.Paste1.Copy', str(image_id))
            assert png == run('xclip', '-selection', 'clipboard', '-out', '-target', 'image/png').stdout
            results['history_image_copy'] = True
            wait_for(lambda: runtime()['ready'])

            # This fixture tests reactions to the D-Bus lock state; it does not
            # impersonate a real lock screen or lock the user's desktop.
            dbus('org.freedesktop.ScreenSaver', '/ScreenSaver', 'org.freedesktop.ScreenSaver.SetActive', 'true')
            wait_for(lambda: not runtime()['ready'])
            assert not history()['entries']
            denied = subprocess.run(['qdbus6','org.waytoys.Paste1','/Paste','org.waytoys.Paste1.Copy',str(text_id)],env=env,capture_output=True)
            assert denied.returncode != 0
            dbus('org.freedesktop.ScreenSaver', '/ScreenSaver', 'org.freedesktop.ScreenSaver.SetActive', 'false')
            wait_for(lambda: runtime()['ready'])
            results['lock_state_fixture'] = True

            probe(opacity=.8)
            if args.kglobalacceld:
                for kind in ('paste', 'capture'):
                    install(kind, '--restore-shortcut')
                results['shortcuts_restored'] = owners()
                assert results['shortcuts_restored'] == results['shortcuts_before']
            begin_drag()
            check_opacity('before_quit', .4)
            if args.kglobalacceld:
                tray('quit')
            else:
                runtime('Quit', '')
            assert runtime_process.wait(timeout=6) == 0
            check_opacity('quit', .8)
            escape_drag()
            probe(opacity=1.0)
            assert png == run('xclip', '-selection', 'clipboard', '-out', '-target', 'image/png').stdout
            results['clipboard_survives_runtime_exit'] = True
            start('runtime-restart', binaries/'waytoys', '--background', '--app-config-dir', work/'app', '--config-dir', work/'zones')
            wait_for(lambda: runtime()['ready'] and runtime()['paste_ready'])
            assert history()['pinned'] == 1
            results['pinned_after_restart'] = True

            if args.split_monitors:
                split_monitors()
                capture = start('capture-output-removed', binaries/'waytoys-capture')
                wait_for(lambda: window('waytoys-capture'))
                run('xdotool', 'mousemove', 700, 150, 'mousedown', 1, 'mousemove', 1000, 380)
                try:
                    join_monitors()
                finally:
                    run('xdotool', 'mouseup', 1)
                assert capture.wait(timeout=5) == 0
                results['capture_output_removed'] = unchanged_png()
                assert results['capture_output_removed'], (out/'capture-output-removed.log').read_text()
                wait_for(lambda: runtime()['ready'])
                split_monitors()
                outputs = json.loads(run(binaries/'waytoys-zones-editor', '--list-outputs', '--json').stdout)
                assert len(outputs) == 2, outputs
                results['split_outputs'] = outputs
                geometry([400,100,500,320])
                time.sleep(.3)
                screenshot('split-before')
                custom = work/'선택한 폴더'
                capture_settings.write_text(json.dumps({'directory': str(custom)}))
                capture = start('capture-split', binaries/'waytoys-capture')
                wait_for(lambda: window('waytoys-capture'))
                run('xdotool', 'mousemove', '600', '150', 'mousedown', '1', 'mousemove', '800', '300', 'mouseup', '1')
                assert capture.wait(timeout=8) == 0
                (out/'captured-split.png').write_bytes(run('xclip','-selection','clipboard','-out','-target','image/png').stdout)
                with Image.open(out/'captured-split.png') as im, Image.open(out/'split-before.png') as original:
                    assert im.size == (200,150)
                    assert im.convert('RGB').tobytes() == original.crop((600,150,800,300)).convert('RGB').tobytes()
                custom_files = list(custom.glob('*.png'))
                assert len(custom_files) == 1 and custom_files[0].read_bytes() == (out/'captured-split.png').read_bytes()
                assert list(saved.glob('*.png')) == files
                results['cross_monitor_capture'] = True
                results['capture_custom_folder'] = True
                capture_settings.write_text(json.dumps({'directory': str(custom), 'auto_save': False}))
                capture = start('capture-no-file', binaries/'waytoys-capture')
                wait_for(lambda: window('waytoys-capture'))
                run('xdotool', 'mousemove', 800, 300, 'mousedown', 1, 'mousemove', 560, 140, 'mouseup', 1)
                assert capture.wait(timeout=8) == 0
                clip = run('xclip','-selection','clipboard','-out','-target','image/png').stdout
                (out/'captured-no-file.png').write_bytes(clip)
                with Image.open(out/'captured-no-file.png') as im, Image.open(out/'split-before.png') as original:
                    assert im.size == (240,160)
                    assert im.convert('RGB').tobytes() == original.crop((560,140,800,300)).convert('RGB').tobytes()
                assert list(custom.glob('*.png')) == custom_files and list(saved.glob('*.png')) == files
                results['capture_opt_out'] = True

                # Moving with both modifiers across the monitor boundary
                # starts a fresh selection on the destination layout.
                (work/'zones/outputs/output-X11-right.json').write_bytes(layout_path.read_bytes())
                wait_for(lambda: runtime('Reload', '')['ready'])
                half = json.loads(run(binaries/'waytoys-zones', 'preview', layout_path, '0', '640', '720').stdout)
                destination = half['zones'][-1]['rect']
                right = [640+destination['x'], destination['y'], destination['width'], destination['height']]
                geometry([80, 160, 500, 340])
                run('xdotool', 'mousemove', 180, 175, 'mousedown', '1')
                time.sleep(.1)
                run('xdotool', 'mousemove', 200, 195, 'keydown', 'Shift_R',
                    'keydown', 'Control_R', 'mousemove', 100, 300)
                time.sleep(.35)
                run('xdotool', 'mousemove', right[0]+right[2]//2, right[1]+right[3]//2)
                time.sleep(.35)
                screenshot('cross-monitor-drag')
                run('xdotool', 'mouseup', '1', 'keyup', 'Control_R', 'keyup', 'Shift_R')
                time.sleep(.3)
                results['cross_monitor_drop'] = {'expected':right, 'actual':geometry()}
                assert results['cross_monitor_drop']['actual'] == right, results['cross_monitor_drop']

                # Exercise the standalone overlay independently of Zones.
                # A real X11 client below it must keep focus and receive clicks.
                with patch.dict(os.environ, env), closing(display.Display(env['DISPLAY'])) as server:
                    root = server.screen().root
                    witness = root.create_window(290, 300, 80, 80, 0, X.CopyFromParent,
                                                 override_redirect=True, event_mask=X.ButtonPressMask)
                    witness.map()
                    server.sync()
                    focus_steps = results['overlay_focus'] = {}
                    def focus_at(step):
                        current = server.get_input_focus().focus
                        focus_steps[step] = getattr(current, 'id', current)
                        return current
                    focus = focus_at('before_display')
                    def overlay_ready(name, mode):
                        process = start(name, binaries/'waytoys-overlay', mode)
                        log = out/(name+'.log')
                        def configured():
                            if process.poll() is not None:
                                raise AssertionError(log.read_text())
                            return all(f'surface configured output={i} logical=640x720 scale=1 buffer=640x720'
                                       in log.read_text() for i in (0, 1))
                        wait_for(configured)
                        return process

                    showing = overlay_ready('overlay-display', '--display')
                    def borders_visible():
                        screenshot('overlay-display')
                        with Image.open(out/'overlay-display.png') as image:
                            return (image.getpixel((0, 280)) == (214, 140, 255)
                                    and image.getpixel((640, 280)) == (112, 224, 176))
                    wait_for(borders_visible, timeout=4)
                    assert focus_at('display') == focus
                    run('xdotool', 'mousemove', '315', '320', 'click', '1')
                    wait_for(server.pending_events)
                    click = server.next_event()
                    assert click.type == X.ButtonPress and click.window == witness
                    showing.terminate()
                    showing.wait(timeout=4)
                    results['overlay_passthrough'] = True

                    focus = focus_at('after_click')
                    selecting = overlay_ready('overlay-select', '--select')
                    assert focus_at('select') == focus
                    run('xdotool', 'mousemove', '1000', '420', 'mousedown', '1', 'mousemove', '740', '90')
                    def selection_visible():
                        screenshot('overlay-selection')
                        with Image.open(out/'overlay-selection.png') as image:
                            return image.getpixel((810, 90)) == (238, 238, 238)
                    wait_for(selection_visible, timeout=4)
                    run('xdotool', 'mouseup', '1')
                    assert selecting.wait(timeout=5) == 0
                    log = (out/'overlay-select.log').read_text()
                    expected = 'selection output=1 x=100 y=90 width=260 height=330'
                    assert expected in log and 'overlay closed' in log, log
                    results['overlay_selection'] = expected
                    assert focus_at('after_select') == focus
                    cancelling = overlay_ready('overlay-escape', '--select')
                    run('xdotool', 'key', 'Escape')
                    assert cancelling.wait(timeout=5) == 0
                    log = (out/'overlay-escape.log').read_text()
                    assert 'selection cancelled' in log and 'selection output=' not in log
                    assert focus_at('after_escape') == focus
                    results['overlay_escape'] = True

                    resizing = overlay_ready('overlay-resize', '--display')
                    interrupted = overlay_ready('overlay-interrupted', '--select')
                    run('xdotool', 'mousemove', '1000', '420', 'mousedown', '1', 'mousemove', '740', '90')
                    wait_for(selection_visible, timeout=4)
                    join_monitors()
                    assert interrupted.wait(timeout=5) == 0
                    run('xdotool', 'mouseup', '1')
                    log = (out/'overlay-interrupted.log').read_text()
                    assert 'selection cancelled: outputs changed' in log and 'selection output=' not in log
                    results['overlay_topology_cancel'] = True
                    wait_for(lambda: 'logical=1280x720 scale=1 buffer=1280x720'
                             in (out/'overlay-resize.log').read_text())
                    assert focus_at('after_resize') == focus
                    resizing.terminate()
                    resizing.wait(timeout=4)
                    results['overlay_resize'] = True
            wait_for(lambda: runtime()['ready'])
            # Exercise large X11 selections in each direction. Compare Qt's
            # decoded pixels as well as the exact encoded clipboard contents.
            transfers = results['image_transfers'] = {}
            dbus('org.waytoys.Paste1', '/Paste', 'org.waytoys.Paste1.Pin', str(text_id), 'false')
            size = (1536, 1024)
            source = Image.frombytes('RGB', size, random.Random(27).randbytes(size[0]*size[1]*3))
            for kind in ('png', 'jpeg'):
                mime = 'image/'+kind
                encoded = out/('transfer.'+kind)
                source.save(encoded)
                data = encoded.read_bytes()
                transfer = transfers[mime] = {'bytes':len(data), 'sha256':hashlib.sha256(data).hexdigest()}
                start('owner-'+kind, 'xclip', '-verbose', '-in', '-selection', 'clipboard',
                      '-target', mime, encoded)
                item = wait_for(lambda: next((e for e in history()['entries']
                                              if e['mime'] == mime and (e['width'], e['height']) == size), None))
                assert item['size'] == len(data), item
                index = len(pastes())
                keys('WaytoysPasteProbe', 'ctrl+v')
                wait_for(lambda: len(pastes()) > index)
                direct = transfer['direct'] = pastes()[index]
                assert direct['kind'] == 'image' and (direct['width'], direct['height']) == size, direct
                if kind == 'png':
                    assert direct['sha256'] == hashlib.sha256(source.convert('RGBA').tobytes()).hexdigest()
                # Ensure selection must restore the image from history.
                dbus('org.waytoys.Paste1', '/Paste', 'org.waytoys.Paste1.Pin', str(item['id']), 'true')
                dbus('org.waytoys.Paste1', '/Paste', 'org.waytoys.Paste1.Copy', str(text_id))
                assert run('xclip', '-selection', 'clipboard', '-out', '-target', 'UTF8_STRING').stdout == expected_text
                open_picker()
                run('xdotool', 'key', 'Return')
                wait_for(picker_closed)
                wait_for(lambda: len(pastes()) >= index + 2)
                transfer['picker'] = pastes()[index+1]
                assert pastes()[index:] == [direct, direct], transfer
                keys('WaytoysPasteProbe', 'ctrl+4' if kind == 'png' else 'ctrl+5')
                wait_for(lambda: len(pastes()) >= index + 3)
                transfer['encoded'] = pastes()[index+2]
                assert transfer['encoded'] == {'kind':'encoded','mime':mime,
                                               'bytes':len(data),'sha256':transfer['sha256']}, transfer
                dbus('org.waytoys.Paste1', '/Paste', 'org.waytoys.Paste1.Pin', str(item['id']), 'false')
                wait_for(lambda: runtime()['ready'])
            results['final_runtime'] = runtime()
            results['passed'] = True
            print('X11 integration passed')
        finally:
            # Tell clipboard owners on the isolated server to relinquish data.
            # Closing Xvfb also disconnects any remaining fixture clients.
            for process in reversed(processes):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            for handle in handles:
                handle.close()
            (out/'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2)+'\n')

if __name__ == '__main__':
    main()
