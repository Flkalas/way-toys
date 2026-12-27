"""Compare X11 offer sizes without KWin or a Waytoys process."""
import random
import subprocess
import time

from Xlib import display

owner_args = ['xclip', '-selection', 'clipboard', '-target', 'image/png', '-verbose', '-in']
reader_args = ['xclip', '-selection', 'clipboard', '-out', '-target']
server = display.Display()
print('X11 maximum request units', server.display.info.max_request_length)
selection = server.intern_atom('CLIPBOARD')
raw = random.Random(27).randbytes(4726310)
for size in [65536, 240000, 262144, 878310, 4726310]:
    for list_types in (False, True):
        source = raw[:size]
        owner = subprocess.Popen(owner_args, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            with owner.stdin:
                owner.stdin.write(source)
            for _ in range(120):
                if server.get_selection_owner(selection):
                    break
                time.sleep(.01)
            print(size, 'list' if list_types else 'direct', end=' ')
            if list_types:
                offered = subprocess.run(reader_args+['TARGETS'], capture_output=True, timeout=3)
                print('TARGETS', offered.returncode, offered.stdout[:40], end=' ')
            actual = subprocess.run(reader_args+['image/png'], capture_output=True, timeout=3)
            print('DATA', actual.returncode, len(actual.stdout), actual.stdout == source)
        except subprocess.TimeoutExpired as exc:
            print('TIMEOUT', exc.cmd[-1])
        finally:
            time.sleep(.05)
            if owner.poll() is None:
                owner.terminate()
            owner.wait(timeout=2)
            print('owner', owner.returncode, owner.stderr.read().decode()[-380:].strip().replace('\n', ' '))
server.close()
