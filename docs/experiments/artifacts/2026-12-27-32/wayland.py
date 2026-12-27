#!/usr/bin/env python3
"""Rerun the existing nested Wayland probes with no D-Bus service activation."""
from pathlib import Path
import argparse
import os
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('probe', choices=('text', 'images', 'images-direct', 'images-no-ime'))
    parser.add_argument('--binaries', type=Path, required=True)
    parser.add_argument('--xvfb', type=Path, required=True)
    args = parser.parse_args()
    if args.probe == 'text':
        probe, flags = '2026-12-09-02/reproduce.py', ['--click-paste']
    else:
        probe = '2026-12-14-01/clipboard.py'
        flags = []
        if args.probe != 'images-no-ime':
            flags.append('--fcitx')
        if args.probe != 'images-direct':
            flags.append('--shortcut')
    with tempfile.TemporaryDirectory(prefix='waytoys-wayland-home-') as tmp:
        home = Path(tmp)
        bus = home/'dbus-daemon'
        bus.write_text('''#!/bin/sh
set -eu
test "$1" = "--session"
shift
case "$XDG_RUNTIME_DIR" in
    /tmp/waytoys-qt-paste-*|/tmp/waytoys-image-paste-*) ;;
    *) exit 64 ;;
esac
cat > "$XDG_RUNTIME_DIR/bus.conf" <<EOF
<busconfig><type>session</type><listen>unix:path=$XDG_RUNTIME_DIR/bus</listen>
<policy context="default"><allow send_destination="*"/><allow receive_sender="*"/>
<allow own="*"/></policy></busconfig>
EOF
exec /usr/bin/dbus-daemon --config-file="$XDG_RUNTIME_DIR/bus.conf" "$@"
''')
        bus.chmod(0o700)
        scope = home/'systemd-run'
        scope.write_text('''#!/bin/sh
set -eu
case "$1 $2 $3 $4 $5 $6 $7 $8" in
    "--user --scope --quiet --collect --unit waytoys-clipboard-paste-"*" wl-copy --type") ;;
    *) exit 64 ;;
esac
case "$WAYLAND_DISPLAY" in
    /tmp/waytoys-qt-paste-*/wayland-test|/tmp/waytoys-image-paste-*/wayland-test) ;;
    *) exit 64 ;;
esac
exec /usr/bin/systemd-run "$@"
''')
        scope.chmod(0o700)
        env = dict(os.environ, HOME=tmp, PATH=tmp+os.pathsep+os.environ['PATH'],
                   LIBGL_ALWAYS_SOFTWARE='1', TMPDIR='/tmp', PYTHONDONTWRITEBYTECODE='1',
                   KDE_APPLICATIONS_AS_SCOPE='0', KDE_APPLICATIONS_AS_SERVICE='0',
                   XDG_CONFIG_DIRS='/etc/xdg', XDG_DATA_DIRS='/usr/local/share:/usr/share')
        env.pop('WAYTOYS_TRACE_PASTE', None)
        return subprocess.call([sys.executable, '-B', '-u', Path(__file__).resolve().parents[1]/probe,
                                args.binaries, '--xvfb', args.xvfb, *flags], env=env)


if __name__ == '__main__':
    sys.exit(main())
