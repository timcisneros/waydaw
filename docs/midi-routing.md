# Hardware MIDI routing

The validated path uses ALSA sequencer ports:

```text
Launchpad S → Bome MIDI Router/translators → Midi Through Port-0 → Ableton
```

Keep only MIDI Through enabled as a Track input in Ableton's Tempo & MIDI
settings. Disable the physical Launchpad and Bome's `WINE ALSA Output #N`
input there. Receiving Bome output both directly and through MIDI Through
duplicates notes. Bome's Wine port name can change after reopening ports;
the guarded route helper identifies its owning process instead of that suffix.

The Linux MIDI Through sequencer port relays sequencer events. VirMIDI connects
raw MIDI and sequencer clients; sending sequencer events into it does not make
them reappear as sequencer output. Both Windows applications use Wine's ALSA
sequencer path here, so this setup needs neither `snd-virmidi` nor Bome's
Windows BMIDI kernel driver. Audio continues to use PipeWire JACK/WineASIO.

## Load a Bome project automatically

Copy [the pass-through template](../config/bome-launchpad-s.bmtp) to a writable
project directory and open it in Bome. It preserves MIDI messages and has no
custom translators. Add mappings appropriate to your controller workflow.
Keep its output set to `Midi Through Port-0`. Verify those names exist with
`aconnect -l`; changing hardware requires updating the project.

Store one absolute Linux project path in
`${XDG_CONFIG_HOME:-~/.config}/waydaw/bome-project`, for example:

```text
/home/your-user/Documents/WayDAW MIDI/Launchpad S.bmtp
```

`WAYDAW_BOME_PROJECT=/absolute/path/project.bmtp` overrides that file. An empty
environment value disables automatic project loading. A configured missing,
unreadable, relative, or multiline path fails preflight before Wine starts.
The launcher converts the path using the selected prefix's `winepath`, then
uses Bome's `/project` option. Explicit arguments to `bin/bome` take precedence.
GUI initialization and successful argument delivery still require a real MIDI
signal test to establish project processing.

## Keep the route exclusive during a full session

Put `bome` in `${XDG_CONFIG_HOME:-~/.config}/waydaw/midi-route`, or set
`WAYDAW_MIDI_ROUTE=bome`, and launch both Bome and Live. You can start
them independently or use **Start with Bome**. Live checks the route every
two seconds while both apps are open. It waits for the project to open its physical input and
MIDI Through output, connects the bus to the guarded Ableton instance, and
removes physical/direct Bome bypasses into that instance. Before each
disconnection, it confirms the replacement link into Live and the Bome
project's input and output subscriptions. Connections to other applications
remain untouched. It does not create Bome translators or routes inside a project.

After verifying a complete route once, maintenance can also resubscribe a
reconnected Launchpad to Bome's already-open input. It requires one unambiguous
owned Bome input and the existing MIDI Through output. Before that initial
verification, it waits for the project instead of opening an input on its behalf.
For an explicit manual repair, use `bin/bome-validation-route --reconnect --apply`.
This repairs an ALSA subscription; it does not rescan Wine's MIDI device list.
If Wine cannot enumerate newly added hardware, restart the full session after
saving. Hardware already connected at startup and later replugged is the
tested reconnect case.

Missing hardware, a stopped Bome, or an unavailable route leaves Ableton open
for audio work and saving. State changes appear in the session log as
`midi_routing=waiting` or `midi_routing=ready`. Set
`WAYDAW_MIDI_ROUTE=off` (or an empty value) to disable maintenance. Allow
startup to finish and check the route before playing or recording.

## Launch Control XL alongside the Launchpad

### Changing USB sockets during a session

WayDAW can keep fixed ALSA sender ports for the supported Launchpad S
(`1235:0020`) and Launch Control XL (`1235:0061`). One transient user service
follows each USB device as it receives a new ALSA address. It exposes both
names before Wine starts and keeps them available while either Live or Bome
is open, including when the physical devices are unplugged. The main XL MIDI port is the one relayed.
After an ALSA input overflow, the relay keeps those ports and resumes forwarding
fresh input. It sends releases for notes it was tracking on either controller
and retries any releases that ALSA rejects.
If a Note On send returns an error, the relay still tracks the note for
release because some subscribed receivers may already have received it.
The relay exits after its last app releases it. It retries rejected note
releases for up to half a second and logs any that remain pending at exit. If the
native relay fails during a session, both `waydaw ableton status` and
`waydaw bome status` report `session=degraded` and `controller_relay=failed`.
Live also reports the outage in its log and sends a desktop notification when
`notify-send` is available. Both apps stay open.

The shared service tries up to three replacements while an app still needs the
relay. A replacement must reclaim the original ALSA addresses. Wine matches
incoming events to those addresses. WayDAW can then restore the previously
verified Launchpad input into Bome and the Launch Control XL input into Live.
Use `waydaw ableton status` and `bin/bome-validation-check` to confirm recovery.
If the relay stays degraded, save your work, close both apps and launch again
so Wine can enumerate fresh ports. Closing Live with an unresolved relay
failure returns a nonzero exit code.

With Live and Bome closed, build or rebuild the relay using your distribution's
ALSA development headers and enable it in your local configuration.

```sh
./compat/waydaw-midi/build.sh
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/waydaw"
mkdir -p "$config_dir"
touch "$config_dir/controller-relay"
```

In Live, enable **Remote** on `WayDAW Launch Control XL`. Switch off
**Track** and **Remote** on the direct physical XL input to avoid receiving
each message twice. For **Start with Bome**, configure the Launchpad input in
your Bome project as `WayDAW Launchpad S`. Keep its output on
`Midi Through Port-0`. Enable **Track** for MIDI Through in Live and select it
on the Launchpad track. For direct Launchpad use, select
`WayDAW Launchpad S` as the track input and enable **Track** for that input.

The route check reports the Bome and Live subscriptions. The controller
relay log shows when each physical device connects or disconnects. A relay
session requires a verified session-owned relay to establish MIDI connections.
`clear-live-routes` verifies each link before disconnecting it. It can still
remove verified links into Live when a Launchpad or MIDI Through source is
ambiguous or the relay disappears. If another verified link appears during
cleanup and remains connected at the final check, the command reports incomplete
cleanup. Rerun it once the port changes have settled.
During the physical socket-swap test, both USB sockets and both hardware ALSA
addresses changed while the Live and Bome subscriptions stayed in place.
Live recorded fresh volume, pan, and mute automation from the XL and a new
Launchpad note through Bome.

If you remove the relay configuration flag, select the original hardware
inputs in Live and in your Bome project at the next start.

### Direct XL input and same-socket reconnect

Connect both controllers before opening WayDAW. Use **Start with Bome** for
the Launchpad route. In Live's **Tempo & MIDI** settings, enable **Remote** on
the Launch Control XL main input. Use that input for direct MIDI mappings and
keep **Remote** off on the separate HUI input. On the Launchpad's MIDI track,
select `Midi Through Port-0` as the track input.

In a test Set, enter MIDI Map mode and assign an XL control to the selected
mixer parameter. The tested template sent CC 13 from the leftmost fader for
track 3 volume, CC 49 from the bottom-left knob for pan, and note 41 from the
first button below the faders for track activation. These messages were on
MIDI channel 1. Save the Set to keep the assignments.

These commands enable automatic reconnection for the tested unit
(USB ID `1235:0061`). Run them while WayDAW is closed.

```sh
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/waydaw"
mkdir -p "$config_dir"
touch "$config_dir/launch-control-xl-reconnect"
```

After WayDAW verifies an existing direct connection, it watches for the XL
to disappear and restores the main input when the same USB port and ALSA
address return. Leave the XL unplugged for at least five seconds so the
supervisor can observe the disconnect. Wait a few seconds after reconnecting
before moving a control. If the session log reports `restart_required`, save
and restart Live so Wine can enumerate the new address. Removing the marker
disables the automatic repair. The XL and Launchpad have separate routes in
this setup.

On the tested desktop, the main XL input returned to the same Live session
after a physical unplug and reconnect. Live recorded the fader, pan, and
track activation changes and saved an additional Launchpad note through
Bome. The three XL mappings also persisted through Save and reopen.

## Inspect and change routes manually

| Command | Effect |
| --- | --- |
| `bin/midi-route-inspect` | Read-only inventory scoped to the running guarded Ableton application. |
| `bin/bome-validation-check` | Read-only check of the Bome input/output subscriptions and exclusive Ableton input; exits nonzero when incomplete. |
| `bin/bome-validation-route` | Preview the connections and bypass removals. |
| `bin/bome-validation-route --apply` | Apply the preview after verifying process ownership and port identity again. |
| `bin/launchpad-route-temp` | Preview direct Launchpad input, removing the translated path; add `--apply` to change it. |
| `bin/apply-live-routes` | Apply direct Launchpad input. Enable that input in Ableton first when using this mode. |
| `bin/clear-live-routes` | Remove the known physical/bus connections into the guarded Ableton application. |

The helpers discover names and process ownership instead of hard-coded client
numbers or the first Wine process. If multiple matching devices exist, select
their current addresses with `WAYDAW_LAUNCHPAD_PORT` and
`WAYDAW_MIDI_BUS_PORT`. Overrides must still refer to the expected device type.
They refuse a stale, cancelled, foreign-prefix, or unowned session. Hardware
absence is tolerated when clearing routes. Commands never load kernel modules
or start Wine.

After Bome closes, you can still inspect the running Live session and switch to
direct input. Checking or applying the translated route requires a running Bome.

A passing ALSA check proves subscriptions and excludes the known bypasses. It
does not prove Bome processed a message, Ableton recorded it, or notes remained
balanced. Compare physical and forwarded note-on/off events, record a MIDI
clip, and repeat after reconnecting the controller and after a reboot.
