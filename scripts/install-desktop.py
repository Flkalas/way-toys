#!/usr/bin/env python3
"""Install the Waytoys settings desktop entry and the shared application icon.

The settings window uses the Wayland app_id / X11 class org.waytoys.Waytoys, so
KDE takes its window and task manager icon from this entry. The tray uses the
same icon name once the icon is installed.
"""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from waytoys_icon import NAME, install_icon

MARKER = '# Managed by Waytoys\n'

def absolute_env(name, default):
    value = Path(os.environ.get(name) or default)
    if not value.is_absolute():
        raise RuntimeError(f'{name} must be absolute')
    return value

def atomic(path, data, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise RuntimeError(f'Refusing symlink: {path}')
    fd, temporary = tempfile.mkstemp(prefix='.waytoys-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, default=Path(__file__).resolve().parents[1]/'target/debug/waytoys-settings')
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise RuntimeError('Settings binary is not executable')
    if any(c in str(binary) for c in '\n\r\x00'):
        raise RuntimeError('Unsupported executable path')
    # Desktop Exec has its own quoting rules; no shell is involved.
    executable = str(binary).replace('\\', '\\\\').replace('"', '\\"').replace('`', '\\`').replace('$', '\\$').replace('%', '%%')
    executable = executable.replace('\\', '\\\\')
    data_home = absolute_env('XDG_DATA_HOME', Path.home()/'.local/share')
    icon = install_icon(data_home)
    entry = data_home/'applications'/f'{NAME}.desktop'
    if entry.exists() and not entry.read_text().startswith(MARKER):
        raise RuntimeError(f'Unmanaged desktop entry preserved: {entry}')
    atomic(entry, MARKER + f'''[Desktop Entry]
Type=Application
Name=Waytoys
Comment=Zones, region capture and clipboard history settings
Comment[ko]=Zones, 영역 캡처, 클립보드 기록 설정
Exec="{executable}"
Icon={NAME}
Terminal=false
Categories=Utility;Settings;
StartupNotify=false
''')
    environment = dict(os.environ)
    environment.setdefault('XDG_MENU_PREFIX', 'plasma-')
    subprocess.run(['kbuildsycoca6', '--noincremental'], check=True, env=environment)
    print(f'Installed {entry} -> {binary}')
    print(f'Installed {icon}')

if __name__ == '__main__':
    main()
