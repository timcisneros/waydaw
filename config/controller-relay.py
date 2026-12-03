"""Keep one set of stable ALSA ports while a WayDAW MIDI consumer is open."""
import fcntl
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


def has_consumers(users):
    try:
        fcntl.flock(users, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    # Keep the exclusive lock through port shutdown.
    return False


def forward(executable, output, log, users, receipt, identity, stopping, expected=None):
    with log.open('rb') as messages:
        messages.seek(0, os.SEEK_END)
        child = subprocess.Popen([executable], stdout=output, stderr=subprocess.STDOUT)
        ports = None
        deadline = time.monotonic() + 4
        try:
            while not stopping() and child.poll() is None:
                if not has_consumers(users):
                    return ports, 0
                if ports is None:
                    for line in messages:
                        ready = re.fullmatch(rb'controller_relay=ready launchpad=(\d+:\d+) xl=(\d+:\d+)\n', line)
                        if line == b'controller_relay=ready\n':
                            print('Rebuild the MIDI relay with compat/waydaw-midi/build.sh.', file=output, flush=True)
                            return None, 1
                        if not ready:
                            continue
                        ports = ready.groups()
                        break
                    if ports is not None:
                        if expected is not None and ports != expected:
                            print('controller_relay=failed: ALSA assigned different addresses', file=output, flush=True)
                            return None, 1
                        temporary = receipt.with_name(f'.controllers-{os.getpid()}')
                        temporary.write_text(identity)
                        temporary.replace(receipt)
                    elif time.monotonic() >= deadline:
                        return None, 1
                time.sleep(.1)
            return ports, 0 if stopping() else child.returncode or 1
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(2)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            receipt.unlink(missing_ok=True)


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
    identity = f'{pid}\n{birth}\nprocess-group-v1\n'
    receipt = runtime / 'controllers.state'
    # This singleton lock covers crashes and service re-creation. Joining
    # consumers use a different lock so a new consumer can share these ports.
    with (runtime / 'controllers-owner.lock').open('a') as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        receipt.unlink(missing_ok=True)
        with (runtime / 'controllers-users.lock').open('a') as users, log.open('w') as output:
            ports, result = forward(executable, output, log, users, receipt, identity, lambda: stopping)
            if ports is None:
                return result
            for attempt in range(1, 4):
                if result == 0:
                    break
                print(f'controller_relay=failed exit={result} retry={attempt}', file=output, flush=True)
                # Keep our service identity while the native ports are absent.
                # Consumers can report the outage and keep their projects open.
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    if stopping or not has_consumers(users):
                        return 0
                    time.sleep(.1)
                _, result = forward(executable, output, log, users, receipt, identity, lambda: stopping, ports)
            return result


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(run(*(Path(arg) for arg in sys.argv[1:])))
