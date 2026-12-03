"""MIDI discovery and ownership tests; no host ALSA ports are changed."""
from functools import partial
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("midi_routing", ROOT / "config/midi-routing.py")
midi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(midi)

INVENTORY = """client 14: 'Midi Through' [type=kernel]
    0 'Midi Through Port-0'
client 20: 'Launchpad S' [type=kernel,card=1]
    0 'Launchpad S MIDI 1'
client 24: 'Virtual Raw MIDI 2-0' [type=kernel,card=2]
    0 'VirMIDI 2-0     '
client 25: 'Virtual Raw MIDI 2-1' [type=kernel,card=2]
    0 'VirMIDI 2-1     '
client 128: 'WINE midi driver' [type=user,pid=4300]
    0 'WINE ALSA Input '
client 129: 'WINE midi driver' [type=user,pid=4200]
    0 'WINE ALSA Input '
"""


class MidiPortsTests(unittest.TestCase):
    def setUp(self):
        self.ports, self.links = midi.parse_ports(INVENTORY)
        self.selected = midi.select_ports(self.ports, 4200, {})

    def test_sequencer_bus_is_independent_of_raw_virtual_card_numbers(self):
        self.assertEqual(self.selected["bus"], "14:0")
        for card in (1, 3, 12):
            ports, _ = midi.parse_ports(INVENTORY.replace("MIDI 2-", f"MIDI {card}-"))
            self.assertEqual(midi.select_ports(ports, 4200, {})["bus"], "14:0")

    def test_bome_and_other_wine_clients_are_not_ableton(self):
        self.assertEqual(self.selected["ableton"], "129:0")
        self.assertIsNone(midi.select_ports(self.ports, 9999, {})["ableton"])

    def test_ambiguous_sequencer_buses_require_explicit_selection(self):
        ports, _ = midi.parse_ports(INVENTORY + "client 30: 'Midi Through' [type=kernel]\n    0 'Midi Through Port-0'\n")
        with self.assertRaisesRegex(midi.RoutingError, "Ambiguous midi_bus"):
            midi.select_ports(ports, 4200, {})
        self.assertEqual(midi.select_ports(ports, 4200, {"WAYDAW_MIDI_BUS_PORT": "30:0"})["bus"], "30:0")

    def test_override_cannot_select_an_unrelated_port(self):
        selected = midi.select_ports(self.ports, 4200, {"WAYDAW_MIDI_BUS_PORT": "128:0"})
        self.assertIsNone(selected["bus"])
        with self.assertRaises(midi.RoutingError):
            midi.changes(selected, set(), "bome")

    def test_connection_parser_preserves_port_and_direction(self):
        ports, links = midi.parse_ports("""client 20: 'Launchpad S' [type=kernel,card=1]
    0 'Launchpad S MIDI 1'
        Connecting To: 129:0, 2129:0
                       150:1
    1 'Launchpad second port'
        Connected From: 200:0
client 129: 'WINE midi driver' [type=user,pid=4200]
    0 'WINE ALSA Input '
        Connected From: 20:0
""")
        self.assertEqual(links, {("20:0", "129:0"), ("20:0", "2129:0"),
                                 ("20:0", "150:1"), ("200:0", "20:1")})

    def test_translated_route_connects_before_removing_bypass(self):
        plan = midi.changes(self.selected, {("20:0", "129:0")}, "bome")
        self.assertEqual(plan, [("connect", "14:0", "129:0"), ("disconnect", "20:0", "129:0")])

    def test_repeated_route_has_no_changes(self):
        self.assertEqual(midi.changes(self.selected, {("14:0", "129:0")}, "bome"), [])

    def test_direct_bome_output_bypass_is_removed_without_breaking_virtual_output(self):
        links = {("128:1", "129:0"), ("128:1", "14:0"), ("14:0", "129:0")}
        self.assertEqual(midi.changes(self.selected, links, "bome", bome_outputs=["128:1"]),
                         [("disconnect", "128:1", "129:0")])

    def test_bome_thread_group_is_used_instead_of_main_pid(self):
        ports, _ = midi.parse_ports(INVENTORY + "client 150: 'WINE midi driver' [type=user,pid=4301]\n    1 'WINE ALSA Output #4'\nclient 151: 'WINE midi driver' [type=user,pid=4401]\n    1 'WINE ALSA Output #5'\n")
        with patch.object(midi, "process", side_effect=lambda pid, root: (1, {4300: 4120, 4301: 4120}.get(pid, 9999))):
            self.assertEqual(midi.bome_ports(ports, {"owner": ["4120", "220", "process-group-v1"]}), {"inputs": ["128:0"], "outputs": ["150:1"]})

    def test_unrelated_routes_are_preserved(self):
        links = {("14:0", "129:0"), ("24:0", "128:0"), ("24:0", "129:0")}
        self.assertEqual(midi.changes(self.selected, links, "bome"), [])

    def test_clear_can_remove_virtual_route_with_launchpad_unplugged(self):
        selected = dict(self.selected, launchpad=None)
        self.assertEqual(midi.changes(selected, {("14:0", "129:0")}, "bome", clear=True),
                         [("disconnect", "14:0", "129:0")])

    def test_missing_ports_fail_before_any_change_plan(self):
        with self.assertRaisesRegex(midi.RoutingError, "launchpad"):
            midi.changes(dict(self.selected, launchpad=None), set(), "direct")

    def test_direct_input_does_not_require_a_virtual_bus(self):
        self.assertEqual(midi.changes(dict(self.selected, bus=None), set(), "direct"),
                         [("connect", "20:0", "129:0")])

    def test_direct_mode_removes_both_translated_input_paths(self):
        links = {("14:0", "129:0"), ("128:1", "129:0"), ("128:1", "14:0")}
        self.assertEqual(midi.changes(self.selected, links, "direct", bome_outputs=["128:1"]),
                         [("connect", "20:0", "129:0"), ("disconnect", "128:1", "129:0"),
                          ("disconnect", "14:0", "129:0")])

    def test_bome_project_requires_both_input_and_output_subscriptions(self):
        bome = {"inputs": ["128:0"], "outputs": ["128:1"]}
        self.assertEqual(midi.project_connections(self.selected, bome, {("20:0", "128:0")}),
                         {"input_connected": True, "output_connected": False})
        self.assertTrue(all(midi.project_connections(self.selected, bome,
                         {("20:0", "128:0"), ("128:1", "14:0")}).values()))

    def test_reconnect_restores_only_the_open_bome_input(self):
        bome = {"inputs": ["128:0"], "outputs": ["128:1"]}
        project = {"input_connected": False, "output_connected": True}
        self.assertEqual(midi.reconnect_input(self.selected, bome, project),
                         [("connect", "20:0", "128:0")])
        self.assertEqual(midi.reconnect_input(self.selected, bome, dict(project, input_connected=True)), [])

    def test_reconnect_refuses_missing_output_and_ambiguous_inputs(self):
        project = {"input_connected": False, "output_connected": True}
        for inputs, output in (([], True), (["128:0", "150:0"], True), (["128:0"], False)):
            with self.assertRaisesRegex(midi.RoutingError, "Cannot restore Bome input"):
                midi.reconnect_input(self.selected, {"inputs": inputs, "outputs": ["128:1"]},
                                     dict(project, output_connected=output))

    def test_bome_route_uses_the_stable_launchpad_input_without_physical_hardware(self):
        selected = dict(self.selected, launchpad=None, launchpad_input="132:0")
        bome = {"inputs": ["128:0"], "outputs": ["128:1"]}
        links = {("132:0", "128:0"), ("128:1", "14:0"), ("14:0", "129:0")}
        self.assertTrue(all(midi.project_connections(selected, bome, links).values()))
        self.assertEqual(midi.changes(selected, links, "bome"), [])

    def test_stable_launchpad_removes_a_physical_bypass_to_live(self):
        selected = dict(self.selected, launchpad_input="132:0")
        links = {("20:0", "129:0"), ("132:0", "129:0"), ("14:0", "129:0")}
        self.assertEqual(midi.changes(selected, links, "bome"),
                         [("disconnect", "132:0", "129:0"), ("disconnect", "20:0", "129:0")])
        self.assertEqual(midi.changes(selected, links, "direct"),
                         [("disconnect", "14:0", "129:0"), ("disconnect", "20:0", "129:0")])


class MidiOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root, self.runtime, self.proc = base / "checkout", base / "waydaw", base / "proc"
        for path in (self.root, self.runtime, self.proc):
            path.mkdir()
        self.prefix = base / "prefix"
        self.prefix.mkdir()
        log = base / "log/session.log"
        log.parent.mkdir()
        self.session = ["4100", "100", str(self.prefix), str(self.root), str(log)]
        self.owner = ["4110", "110", "process-group-v1"]
        (self.runtime / "session.state").write_text("\n".join(self.session))
        (self.runtime / "ableton.state").write_text("\n".join(self.owner))
        self.add_process(4100, 100, 4100, ["bash", str(self.root / "bin/waydaw"), "start"])
        self.add_process(4110, 110, 4110, ["python3", str(self.root / "config/session-worker.py"),
                                        "run", str(self.runtime / "ableton.state")])
        self.add_process(4200, 120, 4110, ["C:\\ProgramData\\Ableton\\Live 12 Suite\\Program\\Ableton Live 12 Suite.exe"])

    def add_process(self, pid, birth, group, argv, prefix=None):
        node = self.proc / str(pid)
        node.mkdir(exist_ok=True)
        fields = ["S", "1", str(group)] + ["0"] * 16 + [str(birth)]
        (node / "stat").write_text(f"{pid} (fixture) " + " ".join(fields))
        (node / "cmdline").write_bytes(b"\0".join(os.fsencode(s) for s in argv))
        (node / "environ").write_bytes(os.fsencode("WINEPREFIX=" + str(prefix or self.prefix)))

    def test_matching_guarded_application(self):
        result = midi.guarded_application(self.root, self.runtime, proc_root=self.proc)
        self.assertEqual((result["pid"], result["birth"]), (4200, 120))

    def test_inspection_and_direct_routing_work_after_bome_quits(self):
        receipt = self.runtime / "bome.state"
        receipt.write_text("4120\n130\nprocess-group-v1\nwaiting\n")
        (Path(self.session[4]).parent / "bome.result").write_text("0\n")
        self.add_process(4120, 130, 4120, ["python3", str(self.root / "config/session-worker.py"),
                                        "run", str(receipt)])
        ports, _ = midi.parse_ports(INVENTORY)
        del ports["128:0"]
        direct = ("20:0", "129:0")
        translated = ("14:0", "129:0")
        links = {translated}

        def apply(command, **_):
            if command[1] == "-d":
                links.remove(tuple(command[2:]))
            else:
                links.add(tuple(command[1:]))
            return Mock(returncode=0)

        with patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.runtime.parent),
                        WAYDAW_LAUNCHPAD_PORT="", WAYDAW_MIDI_BUS_PORT=""), \
             patch.object(midi, "__file__", str(self.root / "config/midi-routing.py")), \
             patch.object(midi, "guarded_application", wraps=partial(midi.guarded_application, proc_root=self.proc)), \
             patch.object(midi, "bome_ports", wraps=partial(midi.bome_ports, proc_root=self.proc)), \
             patch.object(midi, "snapshot", side_effect=lambda: (ports, set(links))), \
             patch.object(midi.subprocess, "run", side_effect=apply) as run, \
             patch("builtins.print") as output:
            self.assertEqual(midi.main(["inspect"]), 0)
            self.assertEqual(json.loads(output.call_args.args[0])["bome_output_ports"], [])
            for command in (["check"], ["route", "--reconnect", "--apply"]):
                with self.assertRaisesRegex(midi.RoutingError, "Bome has stopped"):
                    midi.main(command)
            run.assert_not_called()
            self.assertEqual(midi.main(["route", "--mode", "direct", "--apply"]), 0)
            self.assertEqual([call.args[0] for call in run.call_args_list],
                             [["aconnect", *direct], ["aconnect", "-d", *translated]])
        self.assertEqual(links, {direct})

    def test_finished_bome_receipt_still_requires_the_original_worker(self):
        receipt = self.runtime / "bome.state"
        receipt.write_text("4120\n130\nprocess-group-v1\nwaiting\n")
        self.add_process(4120, 131, 4120, ["python3", str(self.root / "config/session-worker.py"),
                                        "run", str(receipt)])
        with self.assertRaisesRegex(midi.RoutingError, "Application worker identity changed"):
            midi.guarded_application(self.root, self.runtime, "bome", proc_root=self.proc)

    def test_reused_supervisor_is_rejected(self):
        self.session[1] = "999"
        (self.runtime / "session.state").write_text("\n".join(self.session))
        with self.assertRaisesRegex(midi.RoutingError, "reused"):
            midi.guarded_application(self.root, self.runtime, proc_root=self.proc)

    def test_cancelled_session_is_rejected(self):
        (Path(self.session[4]).parent / "cancelled").touch()
        with self.assertRaisesRegex(midi.RoutingError, "stopping"):
            midi.guarded_application(self.root, self.runtime, proc_root=self.proc)

    def test_unrelated_worker_command_is_rejected(self):
        (self.proc / "4110/cmdline").write_bytes(b"python3\0unrelated.py")
        with self.assertRaisesRegex(midi.RoutingError, "worker"):
            midi.guarded_application(self.root, self.runtime, proc_root=self.proc)

    def test_application_in_another_prefix_is_rejected(self):
        (self.proc / "4200/environ").write_bytes(b"WINEPREFIX=/other/prefix")
        with self.assertRaisesRegex(midi.RoutingError, "one running"):
            midi.guarded_application(self.root, self.runtime, proc_root=self.proc)

    def test_selects_the_stable_input_only_from_the_guarded_relay_group(self):
        ports, _ = midi.parse_ports(INVENTORY + """client 132: 'WayDAW Controllers' [type=user,pid=5011]
    0 'WayDAW Launchpad S'
client 134: 'WayDAW Controllers' [type=user,pid=5070]
    0 'WayDAW Launchpad S'
""")
        (self.runtime / "controller-relay.state").write_text("5010\n10\nprocess-group-v1\n")
        with patch.object(midi, "process", side_effect=lambda pid, root: (10, 5010 if pid != 5070 else 5070)):
            selected = midi.select_session_ports(ports, {"pid": 4200}, self.runtime)
        self.assertEqual(selected["launchpad"], "20:0")
        self.assertEqual(selected["launchpad_input"], "132:0")


class LaunchControlReconnectTests(unittest.TestCase):
    def setUp(self):
        self.app = {"pid": 4200, "birth": 120}
        self.route = {"owner": [4200, 120], "address": "28:0", "destination": "129:0",
                      "usb_path": "/sys/devices/controller"}
        self.connected = {"route": self.route, "disconnected": False}
        self.disconnected = {"route": self.route, "disconnected": True}
        self.baseline = {("20:0", "128:0"), ("128:1", "14:0"), ("14:0", "129:0")}

    def test_only_the_verified_usb_main_port_is_selected(self):
        ports, _ = midi.parse_ports(INVENTORY + """client 28: 'Launch Control XL' [type=kernel,card=3]
    0 'Launch Control XL Launch Contro'
    1 'Launch Control XL HUI'
client 180: 'Launch Control XL' [type=user,pid=8800]
    0 'Launch Control XL Launch Contro'
""")
        with tempfile.TemporaryDirectory() as temporary:
            sysfs = Path(temporary)
            usb = sysfs / "usb"
            interface = usb / "interface"
            interface.mkdir(parents=True)
            (usb / "idVendor").write_text("1235\n")
            (usb / "idProduct").write_text("0061\n")
            (sysfs / "card3").mkdir()
            (sysfs / "card3/device").symlink_to(interface)
            self.assertEqual(midi.launch_control_input(ports, sysfs),
                             {"address": "28:0", "usb_path": str(usb)})
            (usb / "idProduct").write_text("0020\n")
            with self.assertRaisesRegex(midi.RoutingError, "USB identity"):
                midi.launch_control_input(ports, sysfs)

    def test_observe_connected_port_then_physical_disappearance(self):
        with patch.object(midi, "guarded_application", return_value=self.app), \
             patch.object(midi, "ableton_input", return_value="129:0"), \
             patch.object(midi, "snapshot", side_effect=[({}, self.baseline | {("28:0", "129:0")}),
                                                        ({}, self.baseline)]), \
             patch.object(midi, "launch_control_route", side_effect=[self.route, None]), \
             patch.object(midi.subprocess, "run") as run:
            self.assertEqual(midi.maintain_launch_control(ROOT, ROOT, None), ("ready", self.connected))
            self.assertEqual(midi.maintain_launch_control(ROOT, ROOT, self.connected),
                             ("disconnected", self.disconnected))
            run.assert_not_called()

    def test_reconnect_restores_only_the_original_live_subscription(self):
        with patch.object(midi, "guarded_application", return_value=self.app), \
             patch.object(midi, "snapshot", side_effect=[({}, self.baseline), ({}, self.baseline),
                                                        ({}, self.baseline | {("28:0", "129:0")})]), \
             patch.object(midi, "launch_control_route", return_value=self.route), \
             patch.object(midi.subprocess, "run") as run:
            self.assertEqual(midi.maintain_launch_control(ROOT, ROOT, self.disconnected),
                             ("restored", self.connected))
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], ["aconnect", "28:0", "129:0"])

    def test_reconnect_refuses_unobserved_disconnect_and_changed_endpoints(self):
        with patch.object(midi, "guarded_application", return_value=self.app), \
             patch.object(midi, "snapshot", return_value=({}, self.baseline)), \
             patch.object(midi, "launch_control_route", return_value=self.route) as route, \
             patch.object(midi.subprocess, "run") as run:
            self.assertEqual(midi.maintain_launch_control(ROOT, ROOT, self.connected), ("waiting", self.connected))
            for change in ({"address": "32:0"}, {"usb_path": "/sys/devices/other"}, {"owner": [4200, 121]},
                           {"destination": "132:0"}):
                route.return_value = {**self.route, **change}
                self.assertEqual(midi.maintain_launch_control(ROOT, ROOT, self.disconnected),
                                 ("restart_required", self.disconnected))
            run.assert_not_called()

    def test_replaced_relay_restores_only_the_original_live_subscription(self):
        original = {"owner": self.route["owner"], "address": "130:1",
                    "destination": self.route["destination"], "generation": [9000, 24]}
        prior = {"route": original, "disconnected": False}
        replacement = {**original, "generation": [9100, 37]}
        with patch.object(midi, "guarded_application", return_value=self.app), \
             patch.object(midi, "snapshot", side_effect=[({}, self.baseline), ({}, self.baseline),
                                                        ({}, self.baseline | {("130:1", "129:0")}),
                                                        ({}, self.baseline)]), \
             patch.object(midi, "launch_control_relay_route", return_value=replacement) as route, \
             patch.object(midi.subprocess, "run") as run:
            self.assertEqual(midi.maintain_launch_control(ROOT, ROOT, prior, relay=True),
                             ("restored", {"route": replacement, "disconnected": False}))
            route.return_value = {**replacement, "address": "132:1"}
            self.assertEqual(midi.maintain_launch_control(ROOT, ROOT, prior, relay=True),
                             ("restart_required", prior))
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], ["aconnect", "130:1", "129:0"])


class MidiCommandTests(unittest.TestCase):
    def setUp(self):
        runtime = tempfile.TemporaryDirectory()
        self.addCleanup(runtime.cleanup)
        self.log_directory = Path(runtime.name) / "logs/current"
        self.log_directory.mkdir(parents=True)
        self.app = {"pid": 4200, "owner": ["4120", "1", "process-group-v1"],
                    "session": ["4100", "10", "/fixture-prefix", str(ROOT),
                                str(self.log_directory / "session.log")]}
        environment = patch.dict(os.environ, XDG_RUNTIME_DIR=runtime.name,
                                 WAYDAW_LAUNCHPAD_PORT="", WAYDAW_MIDI_BUS_PORT="")
        environment.start()
        self.addCleanup(environment.stop)

    def test_reconnect_apply_resubscribes_then_verifies_the_full_route(self):
        ports, _ = midi.parse_ports(INVENTORY)
        bome_input = ("20:0", "128:0")
        direct = ("20:0", "129:0")
        translated = ("14:0", "129:0")
        initial = {("128:1", "14:0"), direct}
        reconnected = initial | {bome_input}
        both_routes = reconnected | {translated}
        final = both_routes - {direct}
        bome = {"inputs": ["128:0"], "outputs": ["128:1"]}
        with patch.object(midi, "snapshot", side_effect=[(ports, links) for links in
                          (initial, initial, reconnected, both_routes, final)]), \
             patch.object(midi, "bome_ports", return_value=bome), \
             patch.object(midi, "guarded_application", return_value=self.app), \
             patch.object(midi.subprocess, "run", return_value=Mock(returncode=0)) as run, \
             patch("builtins.print"):
            self.assertEqual(midi.main(["route", "--reconnect", "--apply"]), 0)
            self.assertEqual([call.args[0] for call in run.call_args_list],
                             [["aconnect", *bome_input], ["aconnect", *translated], ["aconnect", "-d", *direct]])

    def test_route_preserves_the_existing_link_if_the_replacement_loses_connectivity(self):
        inventory = INVENTORY + "client 150: 'WINE midi driver' [type=user,pid=4300]\n    1 'WINE ALSA Output #1'\n"
        ports, _ = midi.parse_ports(inventory)
        direct = ("20:0", "129:0")
        translated = ("14:0", "129:0")
        bome_input = ("20:0", "128:0")
        bome_output = ("150:1", "14:0")
        bome = {"inputs": ["128:0"], "outputs": ["150:1"]}
        cases = (
            ("direct", direct, "Replacement MIDI route"),
            ("bome", translated, "Replacement MIDI route"),
            ("bome", bome_input, "Bome project subscriptions"),
            ("bome", bome_output, "Bome project subscriptions"),
        )
        for mode, lost, error in cases:
            with self.subTest(mode=mode, lost=lost):
                existing, replacement = (translated, direct) if mode == "direct" else (direct, translated)
                links = {existing, bome_input, bome_output}

                def apply(command, **_):
                    if command[1] == "-d":
                        links.remove(tuple(command[2:]))
                    else:
                        links.add(tuple(command[1:]))
                        links.remove(lost)
                    return Mock(returncode=0)

                with patch.object(midi, "snapshot", side_effect=lambda: (ports, set(links))), \
                     patch.object(midi, "bome_ports", return_value=bome), \
                     patch.object(midi, "guarded_application", return_value=self.app), \
                     patch.object(midi.subprocess, "run", side_effect=apply) as run, \
                     patch("builtins.print"):
                    with self.assertRaisesRegex(midi.RoutingError, error):
                        midi.main(["route", "--mode", mode, "--apply"])
                    self.assertEqual([call.args[0] for call in run.call_args_list], [["aconnect", *replacement]])
                    self.assertIn(existing, links)

    def test_reconnect_refuses_a_missing_relay_owner(self):
        ports, _ = midi.parse_ports(INVENTORY)
        links = {("128:1", "14:0"), ("14:0", "129:0")}
        for filename in ("controller-relay.ready", "controller-relay.result", "controller-relay.log"):
            with self.subTest(filename=filename):
                marker = self.log_directory / filename
                marker.touch()
                with patch.object(midi, "snapshot", return_value=(ports, links)), \
                     patch.object(midi, "guarded_application", return_value=self.app), \
                     patch.object(midi, "bome_ports", return_value={"inputs": ["128:0"], "outputs": ["128:1"]}), \
                     patch.object(midi.subprocess, "run") as run:
                    with self.assertRaisesRegex(midi.RoutingError, "relay ownership record is missing"):
                        midi.main(["route", "--reconnect", "--apply"])
                    run.assert_not_called()
                marker.unlink()

    def test_route_refuses_an_unavailable_session_log_directory(self):
        self.log_directory.rmdir()
        with patch.object(midi, "snapshot", return_value=midi.parse_ports(INVENTORY)), \
             patch.object(midi, "guarded_application", return_value=self.app), \
             patch.object(midi.subprocess, "run") as run:
            with self.assertRaisesRegex(midi.RoutingError, "Cannot verify the session's MIDI input mode"):
                midi.main(["route", "--mode", "direct", "--apply"])
            run.assert_not_called()

    def test_clear_disconnects_only_verified_sources_when_relay_ownership_is_unavailable(self):
        ports, _ = midi.parse_ports(INVENTORY + """client 132: 'WayDAW Controllers' [type=user,pid=5011]
    0 'WayDAW Launchpad S'
""")
        runtime = Path(os.environ["XDG_RUNTIME_DIR"]) / "waydaw"
        runtime.mkdir()
        receipt = runtime / "controller-relay.state"
        (self.log_directory / "controller-relay.ready").touch()
        physical = ("20:0", "129:0")
        bus = ("14:0", "129:0")
        relay = ("132:0", "129:0")
        unrelated = ("14:0", "128:0")

        for owner, verified in ((None, False), ("5010\n11\nprocess-group-v1\n", False),
                                ("5010\n10\nprocess-group-v1\n", True)):
            with self.subTest(owner=owner):
                if owner is not None:
                    receipt.write_text(owner)
                links = {physical, bus, relay, unrelated}

                def disconnect(command, **_):
                    self.assertEqual(command[:2], ["aconnect", "-d"])
                    links.remove(tuple(command[2:]))
                    return Mock(returncode=0)

                with patch.object(midi, "snapshot", side_effect=lambda: (ports, set(links))), \
                     patch.object(midi, "guarded_application", return_value=self.app), \
                     patch.object(midi, "process", return_value=(10, 5010)), \
                     patch.object(midi.subprocess, "run", side_effect=disconnect), \
                     patch("builtins.print"):
                    self.assertEqual(midi.main(["clear", "--mode", "direct", "--apply"]), 0)
                self.assertEqual(links, {unrelated} if verified else {unrelated, relay})

    def test_missing_bome_project_prevents_route_mutation_and_ready_check(self):
        ports, _ = midi.parse_ports(INVENTORY)
        with patch.object(midi, "snapshot", return_value=(ports, {("14:0", "129:0")})), \
             patch.object(midi, "guarded_application", return_value=self.app), \
             patch.object(midi.subprocess, "run") as run, patch("builtins.print"):
            self.assertEqual(midi.main(["check"]), 1)
            with self.assertRaisesRegex(midi.RoutingError, "Bome project ports"):
                midi.main(["route", "--apply"])
            run.assert_not_called()

    def test_clear_skips_ambiguous_sources_and_disconnects_verified_links(self):
        cases = (
            ("launchpad", "20:0", "14:0", "direct",
             "client 30: 'Launchpad Mini MK3' [type=kernel,card=3]\n    0 'Launchpad Mini MK3 MIDI 1'\n"),
            ("midi_bus", "14:0", "20:0", "bome",
             "client 30: 'Midi Through' [type=kernel]\n    0 'Midi Through Port-0'\n"),
        )
        for label, ambiguous, verified, mode, extra_port in cases:
            with self.subTest(source=label):
                ports, _ = midi.parse_ports(INVENTORY + extra_port)
                preserved = {("14:0", "128:0"), (ambiguous, "129:0"), ("30:0", "129:0")}
                links = preserved | {(verified, "129:0")}

                def disconnect(command, **_):
                    links.remove(tuple(command[2:]))
                    return Mock(returncode=0)

                with patch.object(midi, "snapshot", side_effect=lambda: (ports, set(links))), \
                     patch.object(midi, "guarded_application", return_value=self.app), \
                     patch.object(midi.subprocess, "run", side_effect=disconnect) as run, \
                     patch("builtins.print"):
                    with self.assertRaisesRegex(midi.RoutingError, f"Ambiguous {label}"):
                        midi.main(["route", "--mode", mode, "--apply"])
                    run.assert_not_called()
                    self.assertEqual(midi.main(["clear", "--mode", mode, "--apply"]), 0)
                    self.assertEqual(links, preserved)
                    self.assertEqual(run.call_args.args[0], ["aconnect", "-d", verified, "129:0"])

    def test_clear_requires_an_unambiguous_live_input(self):
        ports, _ = midi.parse_ports(INVENTORY + """client 130: 'WINE midi driver' [type=user,pid=4200]
    0 'WINE ALSA Input '
""")
        with patch.object(midi, "snapshot", return_value=(ports, {("14:0", "129:0")})), \
             patch.object(midi, "guarded_application", return_value=self.app), \
             patch.object(midi.subprocess, "run") as run:
            with self.assertRaisesRegex(midi.RoutingError, "Ambiguous ableton"):
                midi.main(["clear", "--apply"])
            run.assert_not_called()

    def test_clear_continues_when_the_relay_changes_during_cleanup(self):
        original_ports, _ = midi.parse_ports(INVENTORY + """client 132: 'WayDAW Controllers' [type=user,pid=5011]
    0 'WayDAW Launchpad S'
""")
        runtime = Path(os.environ["XDG_RUNTIME_DIR"]) / "waydaw"
        runtime.mkdir()
        (runtime / "controller-relay.state").write_text("5010\n10\nprocess-group-v1\n")
        physical = ("20:0", "129:0")
        relay = ("132:0", "129:0")
        bus = ("14:0", "129:0")
        unrelated = ("14:0", "128:0")

        for disappears in (True, False):
            with self.subTest(disappears=disappears):
                ports = dict(original_ports)
                links = {physical, relay, bus, unrelated}

                def disconnect(command, **_):
                    self.assertEqual(command[:2], ["aconnect", "-d"])
                    connection = tuple(command[2:])
                    links.remove(connection)
                    if connection == physical:
                        if disappears:
                            ports.pop(relay[0])
                            links.remove(relay)
                        else:
                            # A replacement reuses the address and port name.
                            ports[relay[0]] = {**ports[relay[0]], "pid": 5012}
                    return Mock(returncode=0)

                with patch.object(midi, "snapshot", side_effect=lambda: (dict(ports), set(links))), \
                     patch.object(midi, "guarded_application", return_value=self.app), \
                     patch.object(midi, "process", return_value=(10, 5010)), \
                     patch.object(midi.subprocess, "run", side_effect=disconnect) as run, \
                     patch("builtins.print"):
                    args = ["clear", "--mode", "direct", "--apply"]
                    if disappears:
                        self.assertEqual(midi.main(args), 0)
                    else:
                        with self.assertRaisesRegex(midi.RoutingError, "did not reach the requested state"):
                            midi.main(args)
                    self.assertEqual([call.args[0] for call in run.call_args_list],
                                     [["aconnect", "-d", *physical], ["aconnect", "-d", *bus]])
                self.assertEqual(links, {unrelated} if disappears else {unrelated, relay})

    def test_clear_reports_a_new_verified_link_after_the_original_plan(self):
        ports, _ = midi.parse_ports(INVENTORY)
        bus = ("14:0", "129:0")
        physical = ("20:0", "129:0")
        unrelated = ("14:0", "128:0")
        for has_plan in (False, True):
            with self.subTest(has_plan=has_plan):
                initial = {unrelated, bus} if has_plan else {unrelated}
                snapshots = [(ports, initial)] * (2 if has_plan else 1)
                snapshots.append((ports, {physical, unrelated}))
                with patch.object(midi, "snapshot", side_effect=snapshots), \
                     patch.object(midi, "guarded_application", return_value=self.app), \
                     patch.object(midi.subprocess, "run", return_value=Mock(returncode=0)) as run, \
                     patch("builtins.print"):
                    with self.assertRaisesRegex(midi.RoutingError, "Verified MIDI routes remain after cleanup"):
                        midi.main(["clear", "--mode", "direct", "--apply"])
                    commands = [["aconnect", "-d", *bus]] if has_plan else []
                    self.assertEqual([call.args[0] for call in run.call_args_list], commands)

    def test_inspect_accepts_ableton_only_session_and_uses_runtime_fallback(self):
        ports, links = midi.parse_ports(INVENTORY)
        with tempfile.TemporaryDirectory() as state, \
             patch.dict(os.environ, {"XDG_RUNTIME_DIR": "", "XDG_STATE_HOME": state}), \
             patch.object(midi, "snapshot", return_value=(ports, links)), \
             patch.object(midi, "guarded_application", return_value=self.app) as discover, \
             patch("builtins.print"):
            self.assertEqual(midi.main(["inspect"]), 0)
            discover.assert_called_once_with(ROOT, Path(state) / "waydaw")

    def test_dry_run_and_failed_check_do_not_change_alsa(self):
        ports, links = midi.parse_ports(INVENTORY)
        with patch.object(midi, "snapshot", return_value=(ports, links)), \
             patch.object(midi, "guarded_application", return_value=self.app), \
             patch.object(midi.subprocess, "run") as run, patch("builtins.print"):
            self.assertEqual(midi.main(["route"]), 0)
            self.assertEqual(midi.main(["check"]), 1)
            run.assert_not_called()

    def test_session_change_aborts_before_connecting(self):
        ports, links = midi.parse_ports(INVENTORY)
        links |= {("20:0", "128:0"), ("128:1", "14:0")}
        with patch.object(midi, "bome_ports", return_value={"inputs": ["128:0"], "outputs": ["128:1"]}), \
             patch.object(midi, "snapshot", return_value=(ports, links)), \
             patch.object(midi, "guarded_application", side_effect=[self.app, {**self.app, "pid": 4300}, {"pid": 9999}]), \
             patch.object(midi.subprocess, "run") as run, patch("builtins.print"):
            with self.assertRaisesRegex(midi.RoutingError, "Session changed"):
                midi.main(["route", "--apply"])
            run.assert_not_called()

    def test_port_renumbering_aborts_before_connecting(self):
        ports, links = midi.parse_ports(INVENTORY)
        changed, _ = midi.parse_ports(INVENTORY.replace("client 14:", "client 34:"))
        links |= {("20:0", "128:0"), ("128:1", "14:0")}
        with patch.object(midi, "bome_ports", return_value={"inputs": ["128:0"], "outputs": ["128:1"]}), \
             patch.object(midi, "snapshot", side_effect=[(ports, links), (changed, links)]), \
             patch.object(midi, "guarded_application", return_value=self.app), \
             patch.object(midi.subprocess, "run") as run, patch("builtins.print"):
            with self.assertRaisesRegex(midi.RoutingError, "ports changed"):
                midi.main(["route", "--apply"])
            run.assert_not_called()

    def test_route_detects_a_replacement_launchpad_at_the_same_address(self):
        original, _ = midi.parse_ports(INVENTORY)
        replacement, _ = midi.parse_ports(INVENTORY.replace("Launchpad S", "Launchpad Mini MK3"))
        link = ("20:0", "129:0")
        for replaced_before_apply in (True, False):
            with self.subTest(replaced_before_apply=replaced_before_apply):
                before_apply = replacement if replaced_before_apply else original
                snapshots = [(original, set()), (before_apply, set()), (replacement, {link})]
                with patch.object(midi, "snapshot", side_effect=snapshots), \
                     patch.object(midi, "guarded_application", return_value=self.app), \
                     patch.object(midi.subprocess, "run", return_value=Mock(returncode=0)) as run, \
                     patch("builtins.print"):
                    phase = "before routing" if replaced_before_apply else "while routing"
                    with self.assertRaisesRegex(midi.RoutingError, f"MIDI ports changed {phase}"):
                        midi.main(["route", "--mode", "direct", "--apply"])
                    commands = [] if replaced_before_apply else [["aconnect", *link]]
                    self.assertEqual([call.args[0] for call in run.call_args_list], commands)

    def test_reconnect_rejects_a_recreated_bome_input_at_the_same_address(self):
        inventory = INVENTORY + "client 150: 'WINE midi driver' [type=user,pid=4300]\n    1 'WINE ALSA Output #1'\n"
        original, _ = midi.parse_ports(inventory)
        replacement, _ = midi.parse_ports(inventory.replace("pid=4300]", "pid=4301]", 1))
        links = {("150:1", "14:0"), ("14:0", "129:0")}
        bome = {"inputs": ["128:0"], "outputs": ["150:1"]}
        with patch.object(midi, "snapshot", side_effect=[(original, links), (replacement, links),
                          (replacement, links | {("20:0", "128:0")})]), \
             patch.object(midi, "bome_ports", return_value=bome), \
             patch.object(midi, "guarded_application", return_value=self.app), \
             patch.object(midi.subprocess, "run", return_value=Mock(returncode=0)) as run, \
             patch("builtins.print"):
            with self.assertRaisesRegex(midi.RoutingError, "MIDI ports changed before routing"):
                midi.main(["route", "--reconnect", "--apply"])
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
