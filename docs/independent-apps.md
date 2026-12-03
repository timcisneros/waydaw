# Independent WayDAW sessions

Use **WayDAW** for Ableton Live, **FL Studio (WayDAW)** for FL Studio, and
**Bome MIDI Translator Pro (WayDAW)** for Bome. Each KDE entry has its own
**Status** and **Stop** action. Use an app's normal Quit after saving your work.
Use Stop to cancel a launch or recover an abandoned WayDAW session.

| App | Installed Wine prefix | Wine runtime |
| --- | --- | --- |
| Ableton Live | `~/WinePrefixes/ableton12-winebase-protonexp-test` | Pinned WayDAW Proton runner |
| FL Studio | `~/WinePrefixes/fl-studio-waydaw` | Installed FL Studio Wine runtime |
| Bome MIDI Translator Pro | `~/WinePrefixes/bome-waydaw` | Pinned WayDAW Proton runner |

## Install or update

1. Save and quit all three apps before switching from the shared-session version.
2. Keep the existing Live and FL Studio prefixes. Install the purchased Bome
   Windows build in `~/WinePrefixes/bome-waydaw` with the same pinned Proton runner
   used by WayDAW. Select the application, help, and presets. The ALSA route uses
   Wine's existing sequencer support. Restore your Bome registration and import
   your exported `.bmts` settings in the new Bome installation.
3. Set `~/.config/waydaw/bome-project` to the absolute path of the Bome project you
   want to open automatically. Keep the project in your normal project location.
4. Run `./bin/waydaw check --with-bome`, then install the desktop entries.

```sh
./bin/install-waydaw-desktop
./bin/install-waydaw-desktop --install-fl-studio
./bin/install-waydaw-desktop --install-bome
```

Use **Start with Bome** on the **WayDAW** entry to open Live and Bome together.
The equivalent terminal command is `./bin/waydaw ableton start --with-bome`.
WayDAW reuses an already-open, healthy Bome session from the same checkout.
The configured default project is checked when starting a new Bome session.
Run `./bin/waydaw check --with-bome` to verify the settings for a fresh launch.
Each app can stay open when the other closes. The terminal commands use the
same supervisors as the menu entries.

```sh
./bin/waydaw ableton start -- /absolute/path/to/project.als
./bin/waydaw fl-studio start -- /absolute/path/to/project.flp
./bin/waydaw bome start -- /absolute/path/to/project.bmtp
./bin/waydaw ableton status
./bin/waydaw fl-studio status
./bin/waydaw bome status
```

### X11 focus fix for the pinned Proton runner

The pinned Proton X11 driver could wait indefinitely for another X11 client's
pointer grab. This blocked Live's startup and prevented Bome's Java window
thread from servicing its message queue. The rebuilt driver checks once and
continues processing window events. WayDAW verifies the module and runner
hashes and mounts the driver only inside Live and Bome launches.

Build the driver with the X11, Vulkan, EGL, and OpenGL development packages used by CI,
then select it locally for the managed apps.

```sh
target="$PWD/.local-runners/kron4ek-proton-exp-11.0-x11-focus"
./compat/ableton-startup-cache/build.sh --x11-focus "$target"
config="${XDG_CONFIG_HOME:-$HOME/.config}/waydaw"
mkdir -p "$config"
sha256sum "$target/lib/wine/x86_64-unix/winex11.so" | cut -d ' ' -f 1 > "$config/proton-x11-focus.sha256"
./bin/waydaw check --with-bome
```

To disable the driver, quit Live and Bome and move `proton-x11-focus.sha256`
out of the WayDAW configuration directory. Their next launches use the
original Proton module.

## Shared audio and MIDI

Live checks the qualified PipeWire output when it starts. When FL Studio is
already linked to that output, Live uses the stock audio profile and logs the
busy-output reason. Quit FL Studio and open a fresh Live session on the idle,
qualified output to use the guarded recording profile. Run
`./bin/waydaw ableton status` to see the current result. [Recording setup and qualification](production-readiness.md)

For a shared-output recording with the guarded profile, start Bome and Live
while the qualified output is idle. Confirm that Live reports
`recording_profile=active` at 1,024 frames and 48 kHz. Then start FL Studio on
the same output and check Live's profile again.

The optional controller relay exposes stable ALSA ports while either Live or
Bome is open. FL Studio has its own MIDI preferences. With the Bome MIDI route
enabled, Live uses the MIDI Through return for the Launchpad and the relay
directly for the Launch Control XL. Inspect the active route with
`./bin/bome-validation-check`. [MIDI setup and reconnect behavior](midi-routing.md)

## Validation on the installed machine

All three apps ran together in their separate prefixes. Live reported the
stock profile while FL Studio held the built-in output. A fresh KDE Start with
Bome reused the running Bome session and activated the guarded profile at
1024 frames and 48 kHz with 15 protected threads once the output was idle.
FL Studio saved and reopened its test project. Its supervisor crash and scoped
recovery left Live and Bome running. Stopping Live left FL Studio and Bome running.

Both controllers were unplugged and reconnected while all three apps stayed
open. The two virtual ports kept their addresses. A Launchpad note-on and
note-off reached MIDI Through via Bome. The XL fader, knob, and button reached
Live's subscribed relay port.

Repeat launches initially stalled with either launcher version and with the
controllers disconnected. Both apps reached Wine's unbounded X11 grab wait
in the debugger. With the focus fix selected, Bome opened its test project,
Live restored its disposable Set, and the Launchpad inquiry returned through
Bome while the original grab was still held. Live saved and reopened the
recovered Set, and both DAWs played their native test projects.

Bome saved a new preset in the disposable routing project and reopened it in
the dedicated prefix. Bome's scoped supervisor recovery left Live and the
controller relay running. The configured Bome project kept its original
checksum.

A separate three-app test stopped the native relay worker while Live, FL
Studio, and Bome remained open. Live and Bome reported degraded MIDI. The
replacement reclaimed the original ALSA addresses, the Launchpad hardware
reply passed through Bome again, and the Launch Control XL subscription was
restored. A subsequent physical reconnect delivered a Launchpad note and XL
control changes to the original sessions. KDE Start with Bome reused the same
Bome session, and both terminal and KDE Stop checks preserved sibling sessions.

Live retained its guarded 1,024-frame, 48 kHz profile when FL Studio started
playback on the same physical output after Live’s launch. In a recording
pilot, the return stream contained 1,024 silent frames during the Record
transition. A control with FL Studio closed showed a similar gap during
calibration, and tracing placed the first deadline miss in Live’s audio
callback. The callback took 26.3 ms against a 21.3 ms period. The hardware
error counter stayed unchanged in that control.

A later pilot used the guarded launch order above, with FL Studio looping
playback on the built-in output. Both reference streams stayed clean for
175 seconds. Live saved three mono 24-bit PCM segments with two byte-identical
overlaps and 8,584,192 frames of continuous coverage. Three Launchpad hardware
replies passed through Bome, and Live saved all 21 expected MIDI notes. The
audio counters stayed unchanged through native Stop, Save, and a 30-second hold.

### Four-hour concurrent qualification

On December 3, 2026, Bome and Live started while the built-in output was idle.
FL Studio then looped playback on the same physical output. The hardware
output was muted during the generated-audio test. Live used its guarded
profile at 1,024 frames and 48 kHz with 1,024 frames of ALSA headroom and
15 protected audio threads. All 527 shared-output checks found both DAWs
on the same physical device.

Both reference streams logged 14,425 consecutive clean seconds. Live saved
692,575,232 frames of mono 24-bit PCM covering 4 hours and 28.65 seconds.
All 17 handoff overlaps matched byte for byte. Bome delivered all 241 expected
Launchpad hardware replies, and Live saved all 1,687 expected MIDI notes in
order.

Native Stop, Save, and the 30-second post-Save hold passed with unchanged
audio error counters. Cleanup restored the original device headroom,
released the temporary recording settings, and closed all three sessions.
The qualification applies to the tested Fedora/KDE setup and guarded launch
order above.

## Rollback

Save work, close the apps, and verify that each status reports `session=stopped`.
Run `./bin/waydaw <app> stop` to recover any app that reports
`session=recovery-required`, using the checkout recorded by that app.

`./bin/install-waydaw-desktop --uninstall-bome` removes the managed Bome entry.
`./bin/install-waydaw-desktop --uninstall-fl-studio` removes the FL Studio entry.
To revert the entire rollout, uninstall the managed entries, then use the prior
checkout, rebuild its controller relay with `./compat/waydaw-midi/build.sh`,
and reinstall its desktop entries. The Bome
installation in the older Live prefix is available to that checkout. Preserve
both copies of Bome's settings and keep registration files in private storage.
