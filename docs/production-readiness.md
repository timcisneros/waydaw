# Production-readiness plan

The first release target is the measured KDE Plasma Wayland/XWayland setup,
with the pinned Proton/DXVK path, PipeWire JACK compatibility, and WineASIO.
The recording qualification below applies to this setup and its tested
recording workflow. Other compositors, display layouts, and Wine builds
require separate validation.

## Implementation sequence

1. Unify terminal, desktop, and full-session startup behind `bin/waydaw`.
   Keep Bome and Ableton in the copied prefix and reject duplicate sessions.
2. Separate read-only runner selection and inspection from real preparation.
   Refuse working-prefix aliases/overlaps and unsafe directory symlinks.
   Publish preference backups exclusively, reject backup symlinks, and replace
   updated preferences atomically while preserving the original backup.
3. Make missing fixes fail before Wine launches; supervise exit, interruption,
   emergency Stop, and cleanup using the matching prefix-scoped wineserver.
   Preserve incomplete-session records until Stop succeeds. Verify DXVK again
   after Bome's explicit GUI-initialization acknowledgement. Bound startup and
   group termination, retaining a verifiable process-group owner for each
   launcher. Cancel and terminate groups before Wine shutdown, including during
   crash recovery and when a wrapper has not yet started Wine. Wait briefly for
   pending workers to release the lock after supervisor death. Keep cleanup
   independent of stdout readers and the logging relay.
4. Verify behavior in isolated fixtures and CI; make the shim and readiness
   helper builds reproducible with the same compiler/toolchain.
5. Document installation, runtime identity, acceptance evidence, and rollback.

These software changes are implemented. The initially missing prefixes were
recreated from the Ableton 12.4.2 installer on 2026-11-16. That reconstruction
verified the editor, normal exit, the native DXVK renderer on Intel
Iris Xe, and WineASIO initialization through PipeWire JACK. Subsequent local
validation used authorized Live 12.4.16 and confirmed a real 48 kHz recording,
Max for Live signal processing, native save/reopen/export, and seven physical
Launchpad pad pairs forwarded unchanged through Bome. Later reboot/reconnect recovery checks and isolated source/project restoration
are recorded in [reliability validation](reliability-validation-20261118.md).
Earlier sustained tests exposed gaps at 1,024 and 2,048 samples. The
subsequent four-hour physical qualification passed at 1,024 frames and
48 kHz with per-session scheduling, temporary ALSA headroom, and short
overlapping native takes. The [recording evidence](reliability-validation-20261118.md)
covers this machine and workflow. Representative third-party plugins and
external interfaces remain separate acceptance work.

The reconstruction uses pinned upstream DXVK 2.7.1. The historical debug DLLs
carried Wine builtin markers and fell back to a renderer that Ableton
blacklisted on this host. Hash verification alone did not establish an active
DXVK backend. Preflight and launch now also reject that marker, and require
`d3d10core.dll` alongside `d3d11.dll` and `dxgi.dll` for Live's D3D10 consumers.

The restored installation also needed genuine Microsoft C++ runtime DLLs.
Successful redistributable installation alone was insufficient: verify the
installed architecture and files rather than accepting Wine builtin stubs.
The installation evidence records the extracted Microsoft payload hashes.

Realtime ASIO streaming caused exit 137 on this host. Limiting only JACK's
`rt.prio` did not disable PipeWire's realtime data thread. The machine-specific
fallback uses a separate JACK configuration under
`~/.config/waydaw/pipewire/jack.conf` with ordinary thread scheduling.
`bin/waydaw` passes that directory only to its own processes. This remains the
ordinary scheduling path for machines without the local recording profile.

## Qualified recording profile

Build the Linux helper with `./compat/waydaw-recording/build.sh` and the
distribution's PipeWire development headers. The local profile also uses
Python's D-Bus bindings and the existing system RTKit service. While
WayDAW is stopped, enable the profile by writing the following data to
`~/.config/waydaw/recording-profile.json`. These endpoint values are specific
to the measured desktop.

```json
{
  "version": 1,
  "sink_name": "alsa_output.pci-0000_00_1f.3.analog-stereo",
  "alsa_path": "front:0"
}
```

Both installed KDE entries use the profile through the guarded supervisor.
`./bin/waydaw status` reports `recording_profile=active` after it verifies
the owned Live node and the physical 1,024-frame, 48 kHz playback clock.
The profile applies 1,024 frames of headroom to the verified idle ALSA sink
and grants Live's 14 AudioCalc threads priority 10 and its audio data loop
priority 9 with a 200,000 us realtime budget. The **Start with Bome** action
uses the same audio profile and the existing supervised Bome route.

The qualified long-recording workflow uses two equivalent native capture
tracks with monitoring off and the MIDI track armed throughout. Every
14 minutes, arm the next capture track, let both record for at least four
seconds, then disarm the previous track. Each native take stays under
15 minutes. Preserve both saved lanes for editing and use one lane at a time
for monitoring or rendering their overlap.

When a different playback device is selected or the qualified sink is busy,
the launcher reports `recording_profile=stock` and the reason in
`./bin/waydaw status` and the session log. KDE also shows a notification
when available. Close Live normally, free the qualified output, and start
a fresh session to activate the recording profile.

If Live offers to recover a Set, `./bin/waydaw status` shows
`recording_profile=pending` and `live_startup=waiting-for-recovery`.
Choose recovery or decline in Live. The 36-second audio readiness check
starts when Live continues into document startup. WayDAW reads the new
entries in Live's startup log and leaves the Set and recovery files to
Live. If audio initialization times out, WayDAW reports the last failed
audio check in the session log and desktop error dialog. A separate
60-second startup limit applies if Live never reaches the recovery prompt
or document startup.

At Stop, including cancellation at the recovery prompt, the supervisor
releases its realtime settings and restores the original headroom on the
same device. Each session has a recovery record for interrupted writes
or cleanup.
To roll back to stock scheduling, close WayDAW and move the local JSON profile
out of the configuration directory. The next regular KDE launch uses the
ordinary profile. For a code rollback, stop WayDAW and restore
`bin/waydaw`, `bin/waydaw-desktop`, and `config/recording_profile.py`
from the same prior version.

## Ableton startup performance

The Live 12.4.16 baseline used five cold starts and five immediate relaunches
with an untouched default Set, AC power, and the guarded 1,024-frame, 48 kHz
profile. Each start followed a clean shutdown of Wine. The timing starts
before the terminal command and ends when the editor visibly switches from
Session View to Arrangement View in response to the test input. Median
elapsed time was 23.60 seconds cold and 22.96 seconds on immediate relaunch.

A timed launch reached the Wine command in 0.94 seconds. Most of the interval
before Live's first initialization marker followed that command. An execution
trace shows `wineboot --init`, the Wine service manager, and Plug and Play
during this interval. Main-thread snapshots also caught Wine waiting for the
desktop process to reach input idle and querying volume information. In the
disposable prefix, a bare Wine command took 3.01 seconds with no Wine server
running. Running a second command on that existing server took 0.43 seconds.

Live's main thread spent roughly 4.5 seconds in the preferences phase before
MIDI device enumeration. File samples show imports of bundled MIDI Remote
Scripts, including shared frameworks and separate controller packages.
After application initialization, file samples show the main thread
enumerating Max for Live patches and fonts before it closes the splash.
During these two intervals the Live process used about 2.5 and 3.2 seconds of
CPU time, respectively. The main thread also waited on pipes. The preferences
stack included Wine server file calls.

| Timing series | Cold median | Immediate relaunch median |
| --- | ---: | ---: |
| Normal Wine logging | 23.60 s | 22.96 s |
| Routine Wine messages suppressed | 22.95 s | 23.21 s |

Each series contains five completed runs of each kind. Suppressing routine
messages failed the relaunch comparison. One attempted baseline run stopped
when RTKit exited during audio setup. WayDAW released the profile and lock,
and a subsequent complete pair supplied the final timing samples.

Temporarily reducing the bundled controller packages in the disposable prefix
cut the discovery interval from 4.73 to 1.94 seconds. It also reduced the
shipped controller catalog. All packages were restored after measurement.
The temporary Python initialization probe yielded no marker. Reducing the
font catalog left the post-initialization interval near 4.4 seconds.
Disabling the shortcut builder also left bare Wine boot close to 3 seconds.

The installed Ableton prefix had 42.41 MB in `system.reg`. Most of it came
from Wine retaining enumeration records for Bluetooth devices long after they
left BlueZ's current inventory. In a separate prefix with the same Wine build,
removing stale entries lowered the median time for a bare cold Wine command
from 3.00 to 2.12 seconds over five runs each. With the large registry still
in place, disabling the Bluetooth driver yielded 2.97 seconds. The registry
size accounted for most of the difference.

The installed repair removed 27,841 stale device instances that matched the
generated record layout, reducing the registry to 4.52 MB. It preserved
devices in the current BlueZ inventory, entries with additional properties,
all other registry sections, and the other hives. Wine Bluetooth remains
enabled. The repair was a one-time change to the stopped Ableton prefix.
Wine can still accumulate new entries as it discovers nearby devices.

Five cold launches and five immediate relaunches on the installed prefix
measured the following median times under the same power and audio settings.

| Milestone | Cold before | Cold after | Relaunch before | Relaunch after |
| --- | ---: | ---: | ---: | ---: |
| First Live initialization marker | 8.13 s | 7.28 s | 8.28 s | 7.28 s |
| First visible editor response | 23.60 s | 22.16 s | 22.96 s | 22.34 s |

The controller-script and Max intervals still took about 4.5 seconds each.
The registry repair shortened Wine startup. A copied-prefix comparison moved
all 1,393 controller files and 18,070 Max package files to a memory filesystem.
The preferences interval ranged from 4.46 to 4.65 seconds on disk and 4.32 to
4.48 seconds in memory. The Max and splash interval ranged from 4.48 to 4.67
seconds on disk and 4.54 to 4.63 seconds in memory. These runs showed similar
times with the full catalogs intact. The original resource trees were restored
and their hashes verified.

In a separate post-repair sample, the 4.68-second controller interval used
2.72 seconds of Live process CPU and 1.84 seconds of Wine server CPU.
Both processes reported zero storage reads during that interval. The
4.67-second Max and splash interval used 3.84 and 1.06 seconds of CPU,
respectively. These are per-process CPU measurements and can overlap.
Read waits on pipes shared with the Wine server were captured in both
intervals. Server stacks sampled file opening, handle transfer, and the
allocation of a synchronization object during a file open. These observations
identify work to investigate while keeping both bundled catalogs in place.

On the pinned Wine client, a separate request trace measured 87,710
synchronous calls during the 4.71-second controller interval. They occupied
2.29 seconds on Live's main thread. The trace recorded 6,785 drive queries
against Wine's Mount Point Manager. All 70 sampled opens of that device
in the controller interval came from `NtQueryVolumeInformationFile`.
A Win32 fixture calling `GetFileInformationByHandle` on one unchanged
file produced the same nine Wine requests for each query, including
another open and close of the Mount Point Manager. The trace used a
copied prefix and counted requests without capturing file contents.

The optional Live startup cache reuses the verified C: volume metadata for
bundled MIDI Remote Scripts handles on Live's initial thread. It checks
that Wine and Linux identify the same handle path and requires the
qualified drive mappings. A mapping or volume change returns the cache
to Wine's normal lookup. All controller packages remain available.
Bome and the other WayDAW helpers use the original Wine runner.

The first build comparison isolated the query cost by toggling the cache
in the same module. The controller interval fell from about 4.45 to
2.69 seconds. That comparison used a relocated Wine runtime. Live offered
authorization and skipped recovery for a disposable Set whose identical
recovery files worked at the installed path. Moving a byte-identical
copy of the original Wine runtime reproduced both symptoms.

WayDAW mounts just the patched Unix client read-only at the installed
runtime path in Live's private mount namespace. The mount keeps the
original loader, Wine server, and canonical library path. An initial
private mount marked `/dev` with `nodev`, which blocked the ALSA
sequencer and the Intel render device. That trial used software
rendering. The qualified launch explicitly preserves the host `/dev`
mount, with the existing permissions. The complete Bome route and
Intel renderer were verified again on that path.

An earlier cache began answering volume queries before Live initialized.
The native unlock confirmation was missing in those runs. With the
cache auditing its answers against the native lookup, Live confirmed
its unlock and the compared replies agreed byte for byte. WayDAW now
arms the cache only after the same fresh native log records that Live
unlocked, started initialization, and began loading preferences. Until
then Wine handles each query through its normal path. An unavailable
startup log leaves the cache idle for the session.

The final comparison alternated the original runner and the gated
cache. Each configuration supplied five cold launches and five
immediate relaunches after Wine exited. Both used the same disposable
default Set, Intel graphics, guarded 1,024-frame 48 kHz audio, and AC
power settings. All twenty timed launches confirmed the native unlock.
The first visible response was the same Session-to-Arrangement switch.

| Median milestone | Original cold | Cache cold | Original relaunch | Cache relaunch |
| --- | ---: | ---: | ---: | ---: |
| First visible editor response | 21.78 s | 21.08 s | 22.27 s | 21.28 s |
| First Live initialization marker | 7.22 s | 7.37 s | 7.32 s | 7.35 s |
| Controller setup interval | 4.36 s | 3.13 s | 4.37 s | 3.09 s |
| End of initialization to splash close | 4.47 s | 4.56 s | 4.54 s | 4.48 s |

One original-runner relaunch did not record an unlock. Its pair was
preserved separately and repeated. RTKit exited during a separate
preparatory launch. The supervisor restored the audio settings and
released the lock before measurement resumed.

The post-initialization trace counted 48,884 Wine requests in 4.60 seconds.
They occupied 1.43 seconds on the main thread and included 3,380 font
opens, 1,450 bundled Max file opens, and thousands of mapping calls.
Temporarily omitting the bundled Max for Live patcher directory in the
copied prefix removed 201 opens. The interval measured 4.63 seconds with
the directory present, 4.50 without it, and 5.59 after restoring it.
The 3,380 font opens occurred in each run. This control did not identify
a material delay that could be removed while preserving the catalog.

The local cache build is in `compat/ableton-startup-cache/`. WayDAW
checks the original Wine client and server, verifies the candidate digest
from `${XDG_CONFIG_HOME:-$HOME/.config}/waydaw/ableton-volume-cache.sha256`,
and checks whether Bubblewrap can create the private mount. A failed
check selects the original runner. If the namespace fails before entering
Wine, the launcher retries once with the original runner. After Wine may
have started, WayDAW preserves the exit status and launches it only once.
To roll back the cache, close Live and
Bome normally, then move the digest file out of the configuration
directory. The next start uses the original runner. Use
`./bin/waydaw start --print-launch-config` to confirm the selected command
before starting a session.

Run `./compat/ableton-startup-cache/build.sh` to build against the pinned
source and verify the result with the qualified local Wine runner. The
builder refuses to overwrite an existing runtime. CI builds the same module
with `--compile-only OUTPUT_DIRECTORY`; that mode needs the build tools
and upstream source access, and does not need an installed Wine runtime.

A copied-prefix comparison of the two Wine synchronization backends shortened
controller setup by 0.20 to 0.27 seconds with futex synchronization, while Max
setup took 0.03 to 0.38 seconds longer. An isolated benchmark of 20,000
open/read/close operations put the warm medians within 0.01 seconds across
the two backends and Wine's server fallback. The installed backend stays on
the qualified configuration.

Live confirmed its unlock through KDE's **Start with Bome** action and the
terminal launch with Bome. A Launchpad device inquiry
received its hardware reply through Bome, and a capture from Live's
output verified metronome playback. A KDE launch with the playback
sink occupied reported the busy sink and selected stock audio. A fresh
launch after the sink went idle activated guarded audio. A separate
KDE rollback launch loaded the original Wine module. Each session
closed and released the lock.

After enabling the verified digest on the validated machine, a cold
launch through the normal KDE entry confirmed the unlock, mounted the
qualified cache, and activated guarded audio. Live closed normally and
released the session lock and temporary cache files.

Both native recovery choices passed on the disposable Startup Timing
Set using the final cache. Recover followed a 40-second wait. Live
confirmed its unlock, closed the splash, and activated guarded audio.
Stopping each session restored the audio settings and released the lock.
The original Set and recovery files matched their saved copies. An
earlier attempt without the native unlock confirmation kept the cache idle.

The pre-repair registry is held privately with its verified digest. To roll
back after later use, first stop Live and Bome, verify that this prefix's
Wine server has exited, and save a copy of the current registry. Restoring
the earlier hive also restores its earlier system registry values. Keep
both copies if other applications have made changes since the repair.

## First-machine setup

1. Start with KDE Plasma Wayland and working XWayland. Install host dependencies
   through the distribution's package manager: Bash, coreutils (`realpath`,
   `sha256sum`, `timeout`), util-linux (`flock`), systemd user tools (`busctl`,
   `systemctl`), Python 3, and PipeWire JACK compatibility (`pw-jack`). MinGW's
   `x86_64-w64-mingw32-gcc` is needed to build the shim and Bome readiness
   helper. Optional diagnostics use `jack_lsp`, `aconnect`, `pw-link`, and
   `qpwgraph`. `a2jmidid` is optional;
   the supervisor starts one bridge only when no existing bridge is found.
   Node.js is required for the isolated KWin compatibility check, not for launch.
2. Check out the intended WayDAW commit in a writable location. Record its full
   SHA (`git rev-parse HEAD`). Do not update that checkout during a session.
3. Acquire the runner archive named in `config/validated-runtime.sh` from its
   recorded URL. Verify its SHA-256 before extracting it. These commands only
   read the runtime manifest and create the runner directory:

   ```sh
   source ./config/validated-runtime.sh
   mkdir -p .local-runners
   curl --fail --location "$WAYDAW_RUNNER_URL" -o ".local-runners/$WAYDAW_RUNNER_ARTIFACT"
   printf '%s  %s\n' "$WAYDAW_RUNNER_SHA256" ".local-runners/$WAYDAW_RUNNER_ARTIFACT" | sha256sum --check
   tar -tf ".local-runners/$WAYDAW_RUNNER_ARTIFACT" | head
   mkdir -p .local-runners/kron4ek-proton-exp-11.0
   tar -xf ".local-runners/$WAYDAW_RUNNER_ARTIFACT" \
     -C .local-runners/kron4ek-proton-exp-11.0 --strip-components=1
   ```

   Extract the verified archive so the executables end up at
   `.local-runners/kron4ek-proton-exp-11.0/bin/wine` and `bin/wineserver`.
   Account for the archive's top-level directory; do not extract into `/usr`.
   The manifest pins the archive, not arbitrary files later edited in an
   extracted runner. Restore from the verified archive when runner integrity
   is uncertain.
4. Restore your own stopped, licensed Ableton/Bome prefix into
   `~/WinePrefixes/ableton12-winebase-protonexp-test`. Preserve the legacy
   `~/WinePrefixes/ableton12` as a separate backup/reference. A filesystem copy
   with copy-on-write reflinks is suitable; do not use hard-link farms or
   symlink application/system directories into the working prefix. A blank
   prefix will not work: this project does not redistribute or install the
   proprietary applications, activations, plugins, or WineASIO.
5. Acquire the upstream DXVK archive recorded in the manifest and verify it:

   ```sh
   source ./config/validated-runtime.sh
   curl --fail --location "$WAYDAW_DXVK_URL" -o ".local-runners/$WAYDAW_DXVK_ARTIFACT"
   printf '%s  %s\n' "$WAYDAW_DXVK_SHA256" ".local-runners/$WAYDAW_DXVK_ARTIFACT" | sha256sum --check
   mkdir -p .local-runners/dxvk-2.7.1
   tar -xf ".local-runners/$WAYDAW_DXVK_ARTIFACT" \
     -C .local-runners/dxvk-2.7.1 --strip-components=1
   ```

   Finish Wine bootstrap, WineASIO registration, and the native DLL overrides
   for `d3d11`, `dxgi`, and `d3d10core` using the selected runner before
   installing the graphics files. Stop that prefix's Wine server, then copy
   the archive's `x64/d3d11.dll`, `x64/dxgi.dll`, and `x64/d3d10core.dll` into
   copied-prefix `drive_c/windows/system32`, replacing destination symlinks
   rather than following them. Verify all three manifest hashes. The launcher
   can repair them only when the stopped working-prefix reference has the
   exact same files. Other DXVK builds require a separate compatibility check.
6. Build the shim with `./compat/ableton-sizing-shim/build.sh` and the Bome
   readiness helper with `./compat/waydaw-launch/build.sh`. The helper is
   required for `--with-bome`; preflight rejects a missing build. These builds
   do not execute Wine or modify a prefix. The tracked
   shim is available, but a reproducible source build should be recorded for a
   release. Rebuilding changes the local artifact; review its hash before use.
7. Run `./bin/waydaw check --with-bome` (or omit Bome), then
   `WAYDAW_ABLETON_RUNNER=proton-exp ./bin/wineasio-check`. Set up audio and MIDI
   in the selected prefix. `check` only proves prerequisite availability.
   For Bome's bundled Windows Java runtime, install and register Arial,
   Courier New, Times New Roman, and Tahoma in the copied prefix during stopped
   maintenance. Verify readable menus and dialogs after a cold launch. Missing
   Windows fonts can make Java select an unrelated host font; this machine
   selected the TeX `drmit10` math font until the standard fonts were installed.
   Preserve the font installers, checksums, and registration data with recovery
   artifacts. Keep Bome's Windows virtual-MIDI driver disabled under Wine and
   configure native Linux MIDI ports and project aliases separately. Follow
   [MIDI routing setup](midi-routing.md) to load a Bome project automatically and
   opt into guarded route maintenance using the existing MIDI Through port.
8. Install the desktop entry with `./bin/install-waydaw-desktop`. It creates
   `com.timcis.WayDAW.desktop` under the user's XDG applications directory.
   Menu launches use `bin/waydaw-desktop` with `Terminal=false`; successful
   startup is silent. That frontend records early startup output and displays
   failures, including session cleanup errors, in a dialog while keeping the
   same guarded supervisor. If Wine's `Ableton Live 12 Suite.desktop` exists,
   the installer redirects it too, preserving its menu identity and icon and
   saving the first original in `waydaw/desktop-install.json` under the XDG state
   directory. Both entries use the checkout's absolute path; rerun the installer
   after moving it or after Wine regenerates its shortcut.

## Release evidence

Create one release record identifying the WayDAW commit, runner archive and
checksum, built shim/helper hashes and compiler version, DXVK hashes, Ableton/Bome/plugin
versions, distro/kernel, Plasma/KWin/XWayland, GPU/driver, monitor resolution
and scaling, PipeWire/WirePlumber, WineASIO, audio interface, sample rate, and
buffer size. The manifest records only the established software baseline;
host-specific fields must come from the acceptance machine.

All items below must pass on that recorded environment before a release tag:

- Legitimate authorization completes in the copied prefix and survives closing,
  relaunching, and rebooting. Do not infer this from an interactive dialog.
  Browser `ableton://authorize` callbacks and offline `.auz` files must return to
  the running guarded instance without starting the legacy installation. Stop
  must cancel a pending delivery before Wine shutdown. No callback URL or token
  may appear in WayDAW's logs. Delivery acknowledgement alone does not establish
  successful authorization; check the application and a cold relaunch.
- Terminal and KDE menu launches produce the same runner, prefix, and guards.
- Bome GUI initialization acknowledges before Ableton launches, including on a
  cold Wine start. A stalled or early-exiting Bome blocks Ableton. Confirm Bome
  project loading and MIDI routing separately; `WaitForInputIdle` does not
  establish application-specific readiness.
  After startup, test a failed Bome exit and loss of its process-group owner:
  status must report `session=degraded` and a desktop notification must warn
  when `notify-send` is available, while Ableton stays open for saving. A normal
  Bome quit reports `bome=stopped` without an error alert. Confirm Stop still
  succeeds if notification delivery fails or stalls. Simulate failure to publish
  the Bome health record: Status must use the session's worker result or verify
  its PID, birth time, and process group, and report degraded health when those
  records cannot verify Bome. Pause normal-exit result publication: status must
  remain healthy, then report Bome stopped after publication. Stop during the
  result-to-waiting transition must complete without forcing the Bome owner.
  Status queries must not write records, signal processes, or send notifications.
  Only application executable
  names qualify for Bome discovery; an installer alone must fail preflight.
  Test both Ableton-only and Bome sessions. Verify File/Edit menus, plugin
  windows, resize, safe-fit maximize, restore, and normal close.
- Record audio and MIDI into a representative project, save it, quit, reopen,
  and export. Confirm recorded files and export content, not merely UI activity.
- Exercise the actual VST2/VST3 set and Max for Live devices used in production.
  Confirm plugin state persists when reopening the project.
- Validate Launchpad/Bome/MIDI Through routes after reboot and device reconnect.
  No stuck notes, duplicate notes, or unexpected feedback loops.
- Run the representative project for at least four hours at the intended sample
  rate/buffer. Record xruns/dropouts and CPU behavior, separating startup events
  from steady playback/recording. Require zero unexplained steady-state dropouts
  for the tested workload; record actual latency measurements if latency matters.
- Test duplicate Start, a failed launch, terminal closure, normal exit, and
  emergency Stop. Test supervisor death and cleanup failure: Start must remain
  blocked until explicit recovery succeeds with the recorded checkout/prefix.
  Confirm Bome-induced graphics DLL changes block Ableton launch. Test delayed
  launchers, cancellation during startup, and bounded group termination using
  isolated fixtures rather than disrupting live
  MIDI services. After cleanup, the copied-prefix wineserver is stopped, the
  WayDAW KWin script is unloaded, and any bridge started by WayDAW is stopped.
  A pre-existing bridge and unrelated Wine prefixes remain running.
- Isolated regressions must also cover backup symlinks, atomic preference
  updates, disconnected stdout, a terminated logging relay, and recovery while
  a pending worker still holds the inherited session lock. Failed tests must
  reap their own fixture processes before deleting the temporary prefix.
- Verify a backup restore and a rollback to the previous known-good commit and
  prefix. Re-run the core recording/save/reopen/export checks after restoration.
- Run `./bin/verify-proton-runner-mode`, `node tests/test_kwin_controller.cjs`,
  and CI. Keep the acceptance record and
  relevant session log paths with the release. Do not mark unchecked items as
  passing because automated fixture tests pass.

The current sizing band is designed around the measured desktop. Fractional
scaling, smaller displays, monitor changes, and other GPU drivers need their own
acceptance record. Preflight does not currently certify those combinations.

## Updates and rollback

Save Ableton and Bome work and close the session normally before maintenance.
Confirm `./bin/waydaw status` is stopped. If the session is hung,
`./bin/waydaw stop` is emergency termination and may lose unsaved work.

If Status reports `session=recovery-required`, use its `recorded_checkout` and
`recorded_prefix` values to run Stop from that checkout with the same
`WAYDAW_ABLETON_RUNNER_PREFIX`. Recovery keeps the marker when any shutdown
step fails, and subsequent Start remains blocked. Stop verifies the matching
wineserver has exited before unloading the KWin controller. If Wine exit cannot
be confirmed, it retains the controller and reports failure. Do not remove the
records by hand to force a restart; resolve the reported error and retry Stop.
After supervisor death, recovery waits up to five seconds for workers still
publishing ownership to release the lock. If that deadline expires, Stop reports
the contention and leaves the recovery record intact without beginning cleanup.

Cleanup diagnostics go directly to the session log. Disconnecting stdout leaves
file logging active; if the logging relay itself exits, shutdown still records
its result directly in the log and session completion record.

The supervisor records process-group owner PIDs and start times in
`$XDG_RUNTIME_DIR/waydaw/{ableton,bome,bridge}.state` (or the state-directory
fallback when `XDG_RUNTIME_DIR` is absent). Each owner remains alive after its
command exits, so cleanup can still identify and terminate descendants. Stop
checks owner identity before sending SIGTERM, escalates after two seconds, and
verifies exit within another two seconds, before shutting down Wine. It leaves
pre-existing bridges and reused PIDs untouched. A missing owner with remaining
group members causes recovery to fail and preserve its record for inspection.
Legacy PID-only bridge records are also supported for recovery.

Bome's readiness helper uses Microsoft's
[WaitForInputIdle](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-waitforinputidle)
initialization barrier. A successful acknowledgement establishes GUI
initialization; project loading and MIDI routing still require acceptance checks.

Back up the complete stopped copied prefix, projects, and any external sample
or plugin content it references. Record the current commit and runtime manifest.
Test runner, DXVK, Ableton, plugin, desktop, and audio updates in a separate
prefix selected by `WAYDAW_ABLETON_RUNNER_PREFIX`; change one component at a
time. Do not promote an update until the relevant acceptance checks pass.

For rollback, stop the session; restore the matching prefix snapshot and known-
good checkout/runtime artifacts; reinstall the desktop entry from that checkout;
then run preflight and the recording/save/reopen/export checks. Never restore a
prefix while its Wine processes are running.
Before switching to a checkout older than authorization-handler support, run
the current `bin/install-waydaw-desktop --uninstall` so its managed handlers are
restored before the older installer reads the installation record.

To remove menu integration, run `./bin/install-waydaw-desktop --uninstall`.
It restores the saved original Ableton shortcut when the installed entry is
unchanged. It preserves independently edited entries and retains the first
original in the installation record across uninstall/reinstall cycles for recovery.
Session logs remain under `${XDG_STATE_HOME:-~/.local/state}/waydaw/logs`.
Prefixes, activations, samples, project files, and installed host packages are
not removed by uninstalling the desktop entry.
