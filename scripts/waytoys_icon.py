"""Shared Waytoys application icon installation for the user-local data dir.

The SVG uses KDE's current-color-scheme classes, so Plasma draws it with the
active color scheme's highlight color and follows later scheme changes.
"""
import os
from pathlib import Path
import tempfile

NAME = 'org.waytoys.Waytoys'
SOURCE = Path(__file__).resolve().parents[1]/'data/icons'/f'{NAME}.svg'

def install_icon(data_home):
    directory = Path(data_home)/'icons/hicolor/scalable/apps'
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory/f'{NAME}.svg'
    if destination.is_symlink():
        raise RuntimeError(f'Refusing symlink: {destination}')
    fd, temporary = tempfile.mkstemp(prefix='.waytoys-', dir=directory)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(SOURCE.read_bytes())
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    # Icon loaders compare theme directory timestamps to refresh their caches.
    os.utime(Path(data_home)/'icons/hicolor')
    return destination
