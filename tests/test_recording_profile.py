from datetime import datetime
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'config'))
import recording_profile as profile


PREFERENCES = Path('drive_c/users/steamuser/AppData/Roaming/Ableton/Live 12.4.16/Preferences')
BEGIN = 'Default App: Begin InitApplication'
RECOVERY = 'Message Box: Live unexpectedly quit while you were working. Would you like to recover your work?'
NEW = 'Default App: Begin OnNew'
OPEN = 'Default App: Begin ExchangeDocument'


def append_live(log, *messages):
    with log.open('a') as stream:
        for message in messages:
            stream.write(f'2026-11-30T18:06:04.000000: info: {message}\n')


class RecordingProfileTest(unittest.TestCase):
    def test_volume_cache_requires_fresh_unlock_and_preferences_in_the_same_log(self):
        helper = Path(profile.__file__).with_name('ableton-volume-cache-launch.py')
        ready = runpy.run_path(str(helper))['preferences_ready']
        prefs = 'Default App: Begin LoadPrefs'
        unlock = 'Licensing: Unlocked test product'
        started = datetime.fromisoformat('2026-11-30T18:06:04').timestamp()
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory)
            log = prefix / PREFERENCES / 'Log.txt'
            log.parent.mkdir(parents=True)
            append_live(log, unlock, BEGIN, prefs)
            startup = profile.LiveStartup(prefix, profile.LiveStartup.snapshot(prefix))
            unlocked, initializing = set(), set()
            append_live(log, BEGIN, prefs)
            self.assertFalse(ready(startup, started, unlocked, initializing))

            other = log.parent.parent.with_name('Live 12.4.2') / 'Preferences/Log.txt'
            other.parent.mkdir(parents=True)
            append_live(other, unlock)
            append_live(log, prefs)
            self.assertFalse(ready(startup, started, unlocked, initializing))

            append_live(log, unlock, prefs)
            self.assertTrue(ready(startup, started, unlocked, initializing))

    def test_recovery_requires_fresh_initialization_and_a_complete_message(self):
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory)
            log = prefix / PREFERENCES / 'Log.txt'
            log.parent.mkdir(parents=True)
            append_live(log, BEGIN, RECOVERY)
            startup = profile.LiveStartup(prefix, profile.LiveStartup.snapshot(prefix))
            append_live(log, RECOVERY)
            self.assertEqual(startup.poll(), 'starting-live')
            append_live(log, BEGIN)
            with log.open('a') as stream:
                stream.write(f'2026-11-30T18:06:05.000000: info: {RECOVERY}')
            self.assertEqual(startup.poll(), 'starting-live')
            with log.open('a') as stream:
                stream.write('\n')
            self.assertEqual(startup.poll(), 'waiting-for-recovery')
            append_live(log, OPEN)
            self.assertEqual(startup.poll(), 'waiting-for-audio')
            with log.open('a') as stream:
                stream.write('2026-11-30T18:07:01.000000: error: ASIO: '
                             'WineASIO Driver: Open failed (ASIOInit) with Error: ASE_NotPresent\n')
            startup.poll()
            self.assertIn('ASE_NotPresent', startup.audio_error)
            append_live(log, 'ASIO: WineASIO Driver: Start: finished')
            startup.poll()
            self.assertIsNone(startup.audio_error)

    def test_recovery_wait_resets_audio_deadline_or_cancels(self):
        for outcome in ('recover', 'decline', 'cancel'):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as directory:
                runtime = Path(directory)
                prefix = runtime / 'prefix'
                log = prefix / PREFERENCES / 'Log.txt'
                log.parent.mkdir(parents=True)
                log.touch()
                owner = (11, 22)
                app = {'pid': 33, 'birth': 44, 'session': ['11', '22']}
                journal = runtime / 'recording-lease.json'
                (runtime / 'session.state').write_text(f'11\n22\n{prefix}\ncheckout\n{runtime}/session.log\n')
                (runtime / 'live-startup-offsets.json').write_text(json.dumps(profile.LiveStartup.snapshot(prefix)))
                journal.write_text(json.dumps({'version': 1, 'owner': list(owner), 'phase': 'applied',
                                               'original': 0, 'working': 1024, 'endpoint': {}}))
                append_live(log, BEGIN, RECOVERY)
                elapsed = 0
                attempted = []

                def advance(_):
                    nonlocal elapsed
                    elapsed += 1
                    if elapsed == 100:
                        self.assertIn('live_startup=waiting-for-recovery',
                                      (runtime / 'recording-profile.status').read_text())
                        self.assertEqual(attempted, [])
                        if outcome == 'cancel':
                            (runtime / 'cancelled').touch()
                        else:
                            append_live(log, OPEN if outcome == 'recover' else NEW)

                def no_audio(_):
                    attempted.append(elapsed)
                    return []

                with (patch.object(profile.runpy, 'run_path', return_value={'guarded_application': lambda *_: app}),
                      patch.object(profile.realtime, 'process_stat', return_value=(owner[1], 'S')),
                      patch.object(profile.realtime, 'audio_threads', side_effect=no_audio),
                      patch.object(profile.time, 'monotonic', side_effect=lambda: elapsed),
                      patch.object(profile.time, 'sleep', side_effect=advance),
                      patch('builtins.print')):
                    if outcome == 'cancel':
                        profile.activate(runtime, owner, journal)
                    else:
                        with self.assertRaisesRegex(RuntimeError, 'audio did not initialize'):
                            profile.activate(runtime, owner, journal)
                if outcome == 'cancel':
                    self.assertEqual(attempted, [])
                else:
                    self.assertEqual(attempted[0], 100)
                    self.assertEqual(attempted[-1], 100 + profile.AUDIO_READY_TIMEOUT)

    def test_activation_waits_for_stable_audio_thread_identities(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            owner = (11, 22)
            app = {'pid': 33, 'birth': 44, 'session': ['11', '22']}
            endpoint = {'id': 77}
            journal = runtime / 'recording-lease.json'
            log = runtime / PREFERENCES / 'Log.txt'
            log.parent.mkdir(parents=True)
            append_live(log, BEGIN, NEW)
            (runtime / 'session.state').write_text(f'11\n22\n{runtime}\ncheckout\n{runtime}/session.log\n')
            (runtime / 'live-startup-offsets.json').write_text('{}')
            journal.write_text(json.dumps({'version': 1, 'owner': list(owner), 'phase': 'applied',
                                           'original': 0, 'working': 1024, 'endpoint': endpoint}))
            initial = [{'role': 'AudioCalc', 'tid': tid, 'birth': 90, 'priority': 10}
                       for tid in range(50, 64)]
            initial.append({'role': 'data-loop.0', 'tid': 64, 'birth': 90, 'priority': 9})
            stable = [{**initial[0], 'tid': 65, 'birth': 91}, *initial[1:]]

            with (patch.object(profile.runpy, 'run_path', return_value={'guarded_application': lambda *_: app}),
                  patch.object(profile.realtime, 'process_stat', return_value=(owner[1], 'S')),
                  patch.object(profile.realtime, 'audio_threads', side_effect=(initial, stable, stable, stable)),
                  patch.object(profile.realtime, 'thread_live', return_value=True),
                  patch.object(profile.os, 'sched_getscheduler', return_value=os.SCHED_OTHER),
                  patch.object(profile.os, 'sched_getaffinity', return_value=set(range(8))),
                  patch.object(profile.realtime, 'apply') as apply,
                  patch.object(profile, 'read_graph', return_value=[]),
                  patch.object(profile, 'command', return_value=''),
                  patch.object(profile, 'inspect_clock', return_value=(78, 98)),
                  patch.object(profile.PipeWire, 'read', return_value=1024),
                  patch.object(profile.time, 'sleep') as wait,
                  patch('builtins.print')):
                profile.activate(runtime, owner, journal)

            wait.assert_called_once()
            apply.assert_called_once()
            self.assertEqual(apply.call_args.args[:4], (app, stable, owner, runtime / 'recording-realtime.json'))
