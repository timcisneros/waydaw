"""Start Wine and arm its optional controller cache after native preferences begin."""
from contextlib import ExitStack
from datetime import datetime
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


def preferences_ready(startup, started_at, unlocked, initializing):
    for identity, line in startup.events():
        stamp, _, message = line.partition(b': info: ')
        is_unlock = message.startswith(b'Licensing: Unlocked ')
        if not is_unlock and message not in (b'Default App: Begin InitApplication',
                                             b'Default App: Begin LoadPrefs'):
            continue
        try:
            if datetime.fromisoformat(stamp.decode('ascii')).timestamp() < started_at:
                continue
        except (UnicodeError, ValueError):
            continue
        if is_unlock:
            unlocked.add(identity)
        elif message == b'Default App: Begin InitApplication':
            initializing.add(identity)
        elif identity in unlocked and identity in initializing:
            return True
    return False


def wait_for_preferences(startup, started_at, gate, child, timeout):
    unlocked, initializing = set(), set()
    deadline = time.monotonic() + timeout
    while child.poll() is None and time.monotonic() < deadline:
        try:
            if preferences_ready(startup, started_at, unlocked, initializing):
                gate.touch(mode=0o600, exist_ok=False)
                print('startup_volume_cache=armed after preferences started', flush=True)
                return
        except FileNotFoundError:
            pass  # Live may be rotating the startup log.
        except OSError:
            return  # Wine continues with native volume queries.
        time.sleep(0.06)


def launch(prefix, mount, command):
    child = None

    def stop(signum, _frame):
        if child is not None and child.poll() is None:
            child.send_signal(signum)
        raise SystemExit(128 + signum)

    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(signum, stop)

    env = os.environ.copy()
    env.pop('WAYDAW_STARTUP_VOLUME_GATE', None)
    stock_env = env.copy()
    stock_env.pop('WAYDAW_TEST_VOLUME_CACHE', None)

    def launch_stock():
        nonlocal child
        print('WARN: startup volume cache unavailable before Wine start. Using the validated Wine runner.',
              file=sys.stderr, flush=True)
        child = subprocess.Popen(command, env=stock_env)
        return child.wait()

    with ExitStack() as lifetime:
        try:
            from recording_profile import LiveStartup, LIVE_STARTUP_TIMEOUT

            startup = LiveStartup(prefix, LiveStartup.snapshot(prefix))
            directory = lifetime.enter_context(tempfile.TemporaryDirectory(
                prefix='waydaw-volume-cache-', dir=env['XDG_RUNTIME_DIR']))
        except (ImportError, OSError, KeyError):
            return shell_status(launch_stock())
        gate = Path(directory) / 'ready'
        entered = Path(directory) / 'wine-entered'
        env['WAYDAW_STARTUP_VOLUME_GATE'] = str(gate)
        # Acknowledge entry inside the real namespace immediately before exec.
        # Once Wine may have started, preserve its result and never launch twice.
        entrypoint = ['/bin/sh', '-c', ': > "$1" || exit; shift; exec "$@"',
                      'waydaw-volume-cache', str(entered), *command]
        started_at = time.time()
        try:
            child = subprocess.Popen([*mount, *entrypoint], env=env)
        except OSError:
            return shell_status(launch_stock())
        wait_for_preferences(startup, started_at, gate, child, LIVE_STARTUP_TIMEOUT)
        status = child.wait()
        if status > 0 and not entered.exists():
            status = launch_stock()
        return shell_status(status)


def shell_status(status):
    return status if status >= 0 else 128 - status


if __name__ == '__main__':
    delimiter = sys.argv.index('--', 2)
    sys.exit(launch(Path(sys.argv[1]), sys.argv[2:delimiter + 1], sys.argv[delimiter + 1:]))
