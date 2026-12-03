"""Discover ALSA ports and route only to applications in the guarded session."""
import argparse
import json
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys

sys.dont_write_bytecode = True


class RoutingError(ValueError):
    pass


def parse_ports(text):
    ports, links = {}, set()
    client = port = direction = None
    for line in text.splitlines():
        header = re.match(r"^client (\d+): '(.*)' \[([^]]+)\]", line)
        if header:
            pid = re.search(r"\bpid=(\d+)\b", header[3])
            client = {"client": int(header[1]), "client_name": header[2],
                      "pid": int(pid[1]) if pid else None}
            if header[3].startswith("type=kernel,"):
                card = re.search(r"\bcard=(\d+)\b", header[3])
                if card:
                    client["card"] = int(card[1])
            port = direction = None
            continue
        entry = re.match(r"^\s+(\d+)\s+'(.*)'\s*$", line)
        if entry and client:
            port = f"{client['client']}:{int(entry[1])}"
            ports[port] = dict(client, address=port, name=entry[2].strip())
            direction = None
            continue
        if not port:
            continue
        if "Connecting To:" in line:
            direction = "out"
        elif "Connected From:" in line:
            direction = "in"
        elif not re.match(r"^\s+\d+:\d+", line):
            direction = None
        if direction:
            for a, b in re.findall(r"\b(\d+):(\d+)\b", line):
                other = f"{int(a)}:{int(b)}"
                links.add((port, other) if direction == "out" else (other, port))
    return ports, links


def process(pid, proc_root):
    node = proc_root / str(pid)
    if pid <= 1 or node.stat().st_uid != os.getuid():
        raise RoutingError("Session process is not owned by this user")
    fields = (node / "stat").read_text().rsplit(") ", 1)[1].split()
    if fields[0] in {"Z", "X"}:
        raise RoutingError("Session process has exited")
    return int(fields[19]), int(fields[2])


def guarded_application(root, runtime, role="ableton", proc_root=Path("/proc")):
    launcher = "waydaw"
    session_path = runtime / "session.state"
    if role == "bome" and (runtime / "bome-session.state").exists():
        launcher = "bome-session"
        session_path = runtime / "bome-session.state"
        session = session_path.read_text().splitlines()
        if (len(session) != 6 or not Path(session[5]).is_absolute()
                or Path(session[2]) != Path.home().joinpath("WinePrefixes").resolve() / "bome-waydaw"):
            raise RoutingError("The dedicated Bome session scope is invalid")
        receipt = Path(session[5]) / "bome-worker.state"
    else:
        session = session_path.read_text().splitlines()
        if len(session) != 5:
            raise RoutingError("The Ableton session record is invalid")
        receipt = runtime / f"{role}.state"
    owner = receipt.read_text().splitlines()
    bome_stopped = role == "bome" and len(owner) == 4 and owner[3] == "waiting"
    if (session[3] != str(root.resolve())
            or (len(owner) != 3 and not bome_stopped) or owner[2] != "process-group-v1"):
        raise RoutingError("Guarded-session ownership does not match this checkout")
    prefix = Path(session[2])
    if not prefix.is_absolute() or str(prefix.resolve()) != str(prefix):
        raise RoutingError("Guarded prefix is not canonical")
    if process(int(session[0]), proc_root)[0] != int(session[1]):
        raise RoutingError("Supervisor PID was reused")
    supervisor_args = (proc_root / session[0] / "cmdline").read_bytes().split(b"\0")
    if (os.fsencode(root / "bin" / launcher) not in supervisor_args
            or (launcher == "waydaw" and b"start" not in supervisor_args)):
        raise RoutingError("Supervisor is not the guarded WayDAW launcher")
    group, birth = map(int, owner[:2])
    if process(group, proc_root) != (birth, group):
        raise RoutingError("Application worker identity changed")
    worker_args = (proc_root / owner[0] / "cmdline").read_bytes().split(b"\0")
    expected = [os.fsencode(root / "config/session-worker.py"), b"run", os.fsencode(receipt)]
    if not any(worker_args[i:i + 3] == expected for i in range(len(worker_args))):
        raise RoutingError("Application worker is not the expected session owner")
    log_dir = Path(session[5]) if launcher == "bome-session" else Path(session[4]).parent
    if not log_dir.is_absolute() or (log_dir / "cancelled").exists():
        raise RoutingError("Session is stopping")
    names = ({"ableton live 12 suite.exe", "ableton live 12 standard.exe", "ableton live 12 intro.exe"}
             if role == "ableton" else {"miditranslator.exe", "bome midi translator pro.exe"})
    matches = []
    for node in proc_root.iterdir():
        if not node.name.isdecimal():
            continue
        try:
            pid = int(node.name)
            identity = process(pid, proc_root)
            if identity[1] != group:
                continue
            argv = (node / "cmdline").read_bytes().split(b"\0")
            if not argv or PureWindowsPath(os.fsdecode(argv[0])).name.casefold() not in names:
                continue
            env = dict(os.fsdecode(item).split("=", 1) for item in
                       (node / "environ").read_bytes().split(b"\0") if b"=" in item)
            if env.get("WINEPREFIX") == str(prefix):
                matches.append((pid, identity[0]))
        except (OSError, ValueError, IndexError):
            continue
    if bome_stopped and matches:
        raise RoutingError("Bome still has a running application after its worker finished")
    if not bome_stopped and len(matches) != 1:
        raise RoutingError(f"Expected one running guarded {role} application")
    if (session_path.read_text().splitlines() != session or receipt.read_text().splitlines() != owner):
        raise RoutingError("Guarded session changed during discovery")
    pid, birth = (None, None) if bome_stopped else matches[0]
    return {"pid": pid, "birth": birth, "session": session, "owner": owner}


def choose(label, candidates, override=None, *, skip_ambiguous=False):
    if override:
        candidates = [p for p in candidates if p["address"] == override]
    if len(candidates) == 1:
        return candidates[0]["address"]
    if candidates and not skip_ambiguous:
        raise RoutingError(f"Ambiguous {label} ports; select an explicit WAYDAW_{label.upper()}_PORT")
    return None


def select_ports(ports, application_pid, environment, *, clear=False):
    bus_override = environment.get("WAYDAW_MIDI_BUS_PORT")
    launchpads = [port for port in ports.values()
                  if port["client_name"].startswith("Launchpad") and "MIDI" in port["name"]]
    buses = [port for port in ports.values()
             if port["client_name"] == "Midi Through" and port["name"].startswith("Midi Through Port-")
             and (bus_override or port["name"] == "Midi Through Port-0")]
    return {
        "launchpad": choose("launchpad", launchpads, environment.get("WAYDAW_LAUNCHPAD_PORT"),
                            skip_ambiguous=clear),
        "bus": choose("midi_bus", buses, bus_override, skip_ambiguous=clear),
        "ableton": ableton_input(ports, application_pid),
    }


def ableton_input(ports, pid):
    return choose("ableton", [port for port in ports.values() if port["pid"] == pid
                              and port["client_name"].casefold() == "wine midi driver"
                              and port["name"] == "WINE ALSA Input"])


def launch_control_input(ports, sound_root=Path("/sys/class/sound")):
    candidates = [port for port in ports.values()
                  if port["client_name"] == "Launch Control XL" and "card" in port
                  and port["address"].endswith(":0")
                  and port["name"].startswith("Launch Control XL Launch Contro")]
    if not candidates:
        return None
    if len(candidates) != 1:
        raise RoutingError("Launch Control XL main input is ambiguous")
    source = candidates[0]
    device = (sound_root / f"card{source['card']}" / "device").resolve(strict=True)
    usb = next((path for path in (device, *device.parents)
                if (path / "idVendor").is_file() and (path / "idProduct").is_file()), None)
    if (usb is None or (usb / "idVendor").read_text().strip() != "1235"
            or (usb / "idProduct").read_text().strip() != "0061"):
        raise RoutingError("Launch Control XL USB identity could not be verified")
    return {"address": source["address"], "usb_path": str(usb)}


def launch_control_route(ports, app):
    destination = ableton_input(ports, app["pid"])
    source = launch_control_input(ports)
    if destination is None or source is None:
        return None
    return {"owner": [app["pid"], app["birth"]], "destination": destination, **source}


def launch_control_relay_route(ports, app, runtime):
    destination = ableton_input(ports, app["pid"])
    source = session_relay_port(ports, app, runtime, "Launch Control XL")
    if destination is None or source is None:
        return None
    return {"owner": [app["pid"], app["birth"]], "destination": destination,
            "address": source["address"],
            "generation": [source["pid"], process(source["pid"], Path("/proc"))[0]]}


def maintain_launch_control(root, runtime, prior, *, relay=False):
    def discover(ports, app):
        if relay:
            return launch_control_relay_route(ports, app, runtime)
        return launch_control_route(ports, app)

    app = guarded_application(root, runtime)
    ports, links = snapshot()
    route = discover(ports, app)
    if route is None:
        if (prior is not None and prior["route"]["owner"] == [app["pid"], app["birth"]]
                and prior["route"]["destination"] == ableton_input(ports, app["pid"])):
            return "disconnected", {**prior, "disconnected": True}
        return "waiting", None

    source, destination = route["address"], route["destination"]
    receipt = {"route": route, "disconnected": False}
    if (source, destination) in links:
        return "ready", receipt
    if prior is None:
        return "waiting", prior
    original = prior["route"].copy()
    replaced = relay and original.get("generation") != route["generation"]
    if not prior["disconnected"] and not replaced:
        return "waiting", prior
    # Wine associates the input with the original ALSA sender address.
    if relay:
        original["generation"] = route["generation"]
    if original != route:
        return "restart_required", prior
    current, _ = snapshot()
    if guarded_application(root, runtime) != app or discover(current, app) != route:
        raise RoutingError("Launch Control XL or Live changed before reconnect")
    subprocess.run(["aconnect", source, destination], check=False, capture_output=True, timeout=2)
    current, links = snapshot()
    if (guarded_application(root, runtime) != app or discover(current, app) != route
            or (source, destination) not in links):
        raise RoutingError("Launch Control XL reconnect could not be verified")
    return "restored", receipt


def bome_ports(ports, application, proc_root=Path("/proc")):
    # ALSA records the creating thread ID, which can be Bome's Java event
    # thread rather than its main PID. Verify its guarded process group.
    group = int(application["owner"][0])
    result = {"inputs": [], "outputs": []}
    for port in ports.values():
        if (port["pid"] is None or port["client_name"].casefold() != "wine midi driver"
                or not (port["name"] == "WINE ALSA Input"
                        or port["name"].startswith("WINE ALSA Output"))):
            continue
        try:
            if process(port["pid"], proc_root)[1] == group:
                direction = "inputs" if port["name"] == "WINE ALSA Input" else "outputs"
                result[direction].append(port["address"])
        except (OSError, ValueError, IndexError):
            continue
    return {name: sorted(addresses) for name, addresses in result.items()}


def session_relay_port(ports, app, runtime, device):
    directory = Path(app["session"][4]).parent if "session" in app else None
    shared = directory / "controllers.owner" if directory is not None else None
    if shared is not None and shared.exists():
        receipt = runtime / "controllers.state"
        if receipt.read_bytes() != shared.read_bytes():
            raise RoutingError("The WayDAW controller relay owner changed")
    else:
        receipt = runtime / "controller-relay.state"
    try:
        owner = receipt.read_text().splitlines()
    except FileNotFoundError as error:
        # This session may have started with the relay even if its ownership
        # record is gone. Reconnecting must preserve the selected input mode.
        relay_files = {"controller-relay.ready", "controller-relay.result", "controller-relay.log"}
        if directory is None:
            return None
        try:
            used_relay = any(entry.name in relay_files for entry in directory.iterdir())
        except OSError as log_error:
            raise RoutingError("Cannot verify the session's MIDI input mode") from log_error
        if used_relay:
            raise RoutingError("The WayDAW controller relay ownership record is missing") from error
        return None
    if len(owner) != 3 or owner[2] != "process-group-v1":
        raise RoutingError("The WayDAW controller relay is unavailable")
    group, birth = map(int, owner[:2])
    if process(group, Path("/proc")) != (birth, group):
        raise RoutingError("The controller relay owner changed")
    inputs = [port for port in ports.values() if port["client_name"] == "WayDAW Controllers"
              and port["name"] == f"WayDAW {device}" and port["pid"]]
    owned = [port for port in inputs if process(port["pid"], Path("/proc"))[1] == group]
    if len(owned) != 1:
        raise RoutingError(f"Expected one session-owned {device} relay port")
    return owned[0]


def select_session_ports(ports, app, runtime, *, clear=False):
    selected = select_ports(ports, app["pid"], os.environ, clear=clear)
    try:
        relay_input = session_relay_port(ports, app, runtime, "Launchpad S")
    except (OSError, ValueError, IndexError):
        # Clear can disconnect the known physical and bus sources while the
        # relay is unavailable. Relay inputs still require verified ownership.
        if clear:
            return selected
        raise
    if relay_input is not None:
        selected["launchpad_input"] = relay_input["address"]
    return selected


def project_connections(selected, bome, links):
    source = selected.get("launchpad_input", selected["launchpad"])
    return {"input_connected": any((source, dst) in links for dst in bome["inputs"]),
            "output_connected": any((src, selected["bus"]) in links for src in bome["outputs"])}


def reconnect_input(selected, bome, project):
    # Only resubscribe an existing, owned input. Never create an application
    # port or replace the project's MIDI output selection.
    if project["input_connected"]:
        return []
    source = selected.get("launchpad_input", selected["launchpad"])
    if not project["output_connected"] or len(bome["inputs"]) != 1 or not source:
        raise RoutingError("Cannot restore Bome input: expected one open input and its MIDI Through output")
    return [("connect", source, bome["inputs"][0])]


def known_live_sources(selected):
    return dict.fromkeys((selected["launchpad"], selected.get("launchpad_input"), selected["bus"]))


def live_input_link(selected, mode):
    source = selected["bus"] if mode == "bome" else selected.get("launchpad_input", selected["launchpad"])
    return source, selected["ableton"]


def changes(selected, links, mode, clear=False, bome_outputs=()):
    input_key = "launchpad_input" if "launchpad_input" in selected else "launchpad"
    required = {"ableton"} if clear else {"ableton", input_key}
    if not clear and mode == "bome":
        required.add("bus")
    missing = [name for name in sorted(required) if selected[name] is None]
    if missing:
        raise RoutingError("Required MIDI ports not found: " + ", ".join(missing))
    sources = known_live_sources(selected)
    if clear:
        return [("disconnect", src, selected["ableton"]) for src in sources
                if src is not None and (src, selected["ableton"]) in links]
    desired = {live_input_link(selected, mode)}
    remove = {(src, selected["ableton"]) for src in (*sources, *bome_outputs) if src} - desired
    # Establish the replacement path before removing an existing route.
    return [("connect", *pair) for pair in sorted(desired - links)] + [
        ("disconnect", *pair) for pair in sorted(remove & links)]


def snapshot():
    result = subprocess.run(["aconnect", "-l"], capture_output=True, text=True, check=True, timeout=5)
    return parse_ports(result.stdout)


def port_metadata_changed(original, current, addresses):
    return any(original.get(address) != current.get(address) for address in addresses)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect", "check", "route", "clear", "maintain-xl"))
    parser.add_argument("--mode", choices=("direct", "bome"), default="bome")
    parser.add_argument("--apply", action="store_true", help="apply the displayed connections/disconnections")
    parser.add_argument("--reconnect", action="store_true",
                        help="restore a lost Launchpad subscription into Bome's already-open input")
    parser.add_argument("--xl-state", default="null", help=argparse.SUPPRESS)
    parser.add_argument("--relay", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.reconnect and (args.command != "route" or args.mode != "bome"):
        parser.error("--reconnect requires route --mode bome")
    if args.relay and args.command != "maintain-xl":
        parser.error("--relay requires maintain-xl")
    root = Path(__file__).resolve().parents[1]
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or os.environ.get("XDG_STATE_HOME")
                   or Path.home() / ".local/state") / "waydaw"
    if args.command == "maintain-xl":
        if not args.apply:
            parser.error("maintain-xl requires --apply")
        status, receipt = maintain_launch_control(root, runtime, json.loads(args.xl_state), relay=args.relay)
        print(status, json.dumps(receipt, separators=(",", ":")), sep="\n")
        return 0
    ports, links = snapshot()
    app = guarded_application(root, runtime)
    clear = args.command == "clear"
    selected = select_session_ports(ports, app, runtime, clear=clear)
    bome = None
    bome_addresses = {"inputs": [], "outputs": []}
    needs_bome = args.command in {"check", "route"} and args.mode == "bome"
    if not clear and (needs_bome or (runtime / "bome-session.state").exists() or (runtime / "bome.state").exists()):
        bome = guarded_application(root, runtime, "bome")
        if needs_bome and bome["pid"] is None:
            raise RoutingError("Bome has stopped in this WayDAW session")
        bome_addresses = bome_ports(ports, bome)
    outputs = bome_addresses["outputs"]
    project = project_connections(selected, bome_addresses, links)
    report = {"mode": args.mode, "ports": selected, "ableton_pid": app["pid"],
              "connections": sorted(links), "applied": False,
              "bome_output_ports": outputs,
              "bome_project": project,
              "scope": "ALSA routes only; verify Bome project processing with an actual MIDI signal"}
    if args.command == "inspect":
        report["inventory"] = list(ports.values())
        print(json.dumps(report, indent=2))
        return 0
    plan = changes(selected, links, args.mode, clear=clear, bome_outputs=outputs)
    input_plan = reconnect_input(selected, bome_addresses, project) if args.reconnect else []
    plan = input_plan + plan
    report["changes"] = plan
    project_ready = args.mode == "direct" or all(project.values()) or bool(input_plan)
    report["ready"] = not clear and not plan and project_ready
    if args.command == "check":
        print(json.dumps(report, indent=2))
        return 0 if report["ready"] else 1
    if args.apply:
        if not clear and not project_ready:
            raise RoutingError("Bome project ports are not connected: route Launchpad input to MIDI Through in Bome first")
        route_addresses = (*selected.values(), *bome_addresses["inputs"], *outputs)
        for change in plan:
            action, src, dst = change
            if guarded_application(root, runtime) != app:
                raise RoutingError("Session changed before MIDI routing")
            if bome is not None and guarded_application(root, runtime, "bome") != bome:
                raise RoutingError("Bome session changed before MIDI routing")
            current_ports, current_links = snapshot()
            if clear and (src, dst) not in current_links:
                continue
            current = select_session_ports(current_ports, app, runtime, clear=clear)
            if clear:
                # Check this link's endpoints. Loss of a different source
                # leaves verified disconnections in the original plan valid.
                if (dst != current["ableton"] or src not in known_live_sources(current)
                        or port_metadata_changed(ports, current_ports, (src, dst))):
                    continue
            elif current != selected or port_metadata_changed(ports, current_ports, route_addresses):
                raise RoutingError("MIDI ports changed before routing")
            if bome is not None and bome_ports(current_ports, bome) != bome_addresses:
                raise RoutingError("Bome ports changed before routing")
            if needs_bome:
                current_project = project_connections(current, bome_addresses, current_links)
                if not current_project["output_connected"] or (
                    not current_project["input_connected"] and change not in input_plan
                ):
                    raise RoutingError("Bome project subscriptions changed before MIDI routing")
            if not clear and action == "disconnect" and live_input_link(current, args.mode) not in current_links:
                raise RoutingError("Replacement MIDI route is missing before disconnecting the existing route")
            command = ["aconnect"] + (["-d"] if action == "disconnect" else []) + [src, dst]
            result = subprocess.run(command, capture_output=True, text=True, timeout=5)
            if result.returncode:
                _, current_links = snapshot()
                if ((src, dst) in current_links) != (action == "connect"):
                    raise RoutingError(f"Could not {action} MIDI route {src} -> {dst}")
        current_ports, actual = snapshot()
        current = select_session_ports(current_ports, app, runtime, clear=clear)
        if not clear and (current != selected or port_metadata_changed(ports, current_ports, route_addresses)):
            raise RoutingError("MIDI ports changed while routing")
        if guarded_application(root, runtime) != app:
            raise RoutingError("Session changed while routing")
        if bome is not None and (guarded_application(root, runtime, "bome") != bome
                                or bome_ports(current_ports, bome) != bome_addresses):
            raise RoutingError("Bome session or ports changed while routing")
        if any(((src, dst) in actual) != (action == "connect") for action, src, dst in plan):
            raise RoutingError("MIDI routing did not reach the requested state")
        if clear and current["ableton"] is not None and changes(current, actual, args.mode, clear=True):
            raise RoutingError("Verified MIDI routes remain after cleanup")
        report["applied"] = True
        report["ports"] = current
        report["connections"] = sorted(actual)
        report["bome_project"] = project_connections(current, bome_addresses, actual)
        report["ready"] = (not clear and not changes(selected, actual, args.mode, bome_outputs=outputs)
                           and (args.mode == "direct" or all(report["bome_project"].values())))
        if not clear and not report["ready"]:
            raise RoutingError("MIDI routing changed before verification")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as error:
        print(json.dumps({"ready": False, "error": str(error)}), file=sys.stderr)
        raise SystemExit(1)
