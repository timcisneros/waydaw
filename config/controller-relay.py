"""Keep one set of stable ALSA ports while a WayDAW MIDI consumer is open."""
import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def run(runtime, log, executable):
    stopping = False

    def stop(_signal, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    if os.getpgrp() != os.getpid():
        os.setsid()
    pid = os.getpid()
    birth = Path('/proc/self/stat').read_text().rsplit(') ', 1)[1].split()[19]
    receipt = runtime / 'controllers.state'
    # This singleton lock covers crashes and service re-creation. Joining
    # consumers use a different lock so a new consumer can share these ports.
    with (runtime / 'controllers-owner.lock').open('a') as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        receipt.unlink(missing_ok=True)
        with (runtime / 'controllers-users.lock').open('a') as users, log.open('w') as output:
            child = subprocess.Popen([executable], stdout=output, stderr=subprocess.STDOUT)
            try:
                ready = False
                deadline = time.monotonic() + 4
                while not stopping and child.poll() is None:
                    try:
                        fcntl.flock(users, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pass
                    else:
                        # Keep the exclusive lock through port shutdown.
                        return 0
                    if not ready:
                        if b'controller_relay=ready' in log.read_bytes().splitlines():
                            temporary = runtime / f'.controllers-{pid}'
                            temporary.write_text(f'{pid}\n{birth}\nprocess-group-v1\n')
                            temporary.replace(receipt)
                            ready = True
                        elif time.monotonic() >= deadline:
                            return 1
                    time.sleep(.1)
                return 0 if stopping else (child.returncode or 1)
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(2)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                receipt.unlink(missing_ok=True)


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(run(*(Path(arg) for arg in sys.argv[1:])))
