#!/bin/sh
mkdir -p .artifacts/overlay-wayland
(
set -eu
tools_dir="$PWD/.artifacts/overlay-tools"
export XDG_CONFIG_DIRS="$tools_dir/etc/xdg:/etc/xdg" XDG_DATA_DIRS="$tools_dir/usr/share:/usr/local/share:/usr/share"
export PATH="$tools_dir/usr/bin:$PWD/../way-toys/.artifacts/x11-tools/usr/bin:$PATH"
export LD_LIBRARY_PATH="$tools_dir/usr/lib/x86_64-linux-gnu"
export LIBGL_ALWAYS_SOFTWARE=1
python3 - <<'PY'
import os, tempfile, subprocess
with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(XDG_RUNTIME_DIR=tmp,XDG_CONFIG_HOME=tmp+'/config',XDG_DATA_HOME=tmp+'/data',XDG_CACHE_HOME=tmp+'/cache')
    subprocess.run(['dbus-run-session','--','sh','scripts/reproduce-nested-overlay-headless.sh','.artifacts/overlay-wayland/outputs'],check=True)
PY
) > .artifacts/overlay-wayland/run.log 2>&1; result=$?; tail -n18 .artifacts/overlay-wayland/run.log; exit "$result"
