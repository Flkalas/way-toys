"""Isolate loss during a large X11 clipboard offer, with and without the collector."""
import json
from pathlib import Path
import random
import subprocess
import sys
import time
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '2026-12-27-01'))
from desktop import desktop, wait_for, RUNTIME

bin_path, xvfb, destination = sys.argv[1:]
out = Path(destination)
out.mkdir(parents=True, exist_ok=True)
with desktop(Path(bin_path), xvfb, 'x11') as d:
    # Keep the reader's ordinary stdout pipe, logging sizes and formats only.
    d.env['WAYTOYS_TEST_SIZES'] = str((out/'reader.log').resolve())
    helper = d.work/'xclip'
    helper.write_text("""#!/usr/bin/python3
import os
import subprocess
import sys
if '-out' not in sys.argv:
    os.execv('/usr/bin/xclip', sys.argv)
result = subprocess.run(['/usr/bin/xclip', *sys.argv[1:]], capture_output=True)
with open(os.environ['WAYTOYS_TEST_SIZES'], 'a') as log:
    print(sys.argv[-1], 'received', len(result.stdout), 'exit', result.returncode, file=log)
sys.stdout.buffer.write(result.stdout)
sys.exit(result.returncode)
""")
    helper.chmod(0o700)
    consumer = d.bin/'waytoys-paste'
    runtime = d.start(d.bin/'waytoys', '--background')
    wait_for('runtime', lambda:d.bus.name_has_owner(RUNTIME))
    wait_for('collector', lambda:d.bus.name_has_owner('org.waytoys.Paste1'))
    def snapshot():
        return json.loads(d.run(consumer, '--status'))
    def record(enabled):
        d.runtime('SetPasteEnabled', str(enabled).lower())
        wait_for('enabled', lambda:snapshot()['enabled'] == enabled and snapshot()['ready'])
    record(False)
    for enabled in (False, True):
        record(enabled)
        for attempt in range(4):
            name = f'owner-{int(enabled)}-{attempt}'
            size = (1536,1024-attempt)
            source = Image.frombytes('RGB',size,random.Random(27).randbytes(size[0]*size[1]*3))
            path = d.work/'transfer.png'
            source.save(path)
            started = time.monotonic()
            with (out/(name+'.log')).open('wb') as log:
                owner = d.start('xclip','-verbose','-in','-selection','clipboard','-target','image/png',path,
                                stdout=log,stderr=subprocess.STDOUT)
            received = False
            with (out/'reader.log').open('a') as log: print(name, file=log)
            error = None
            if enabled:
                while time.monotonic()-started < 5:
                    state = snapshot()
                    error = state['error']
                    received = any((e['width'],e['height'])==size for e in state['listing']['entries'])
                    if received or owner.poll() is not None:
                        break
                    time.sleep(.1)
            else:
                time.sleep(.05)
                try:
                    types = d.run('xclip','-selection','clipboard','-out','-target','TARGETS')
                    copied = d.run('xclip','-selection','clipboard','-out','-target','image/png')
                    received = b'image/png' in types and copied == path.read_bytes()
                except subprocess.SubprocessError as exc:
                    error = str(exc)
            time.sleep(.4)
            if enabled: error = snapshot()['error']
            print(name, 'bytes',path.stat().st_size, 'received',received,'time',round(time.monotonic()-started,3),
                  'owner status',owner.poll(),'error',error, flush=True)
            if owner.poll() is None:
                owner.terminate()
            owner.wait(timeout=2)
            time.sleep(.12)
    d.runtime('Quit','')
    assert runtime.wait(timeout=6) == 0
