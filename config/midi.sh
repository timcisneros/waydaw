#!/usr/bin/env bash
# Optional MIDI route maintenance; sourced by the guarded supervisor.
waydaw_midi_next_check=0
waydaw_midi_status=""
waydaw_midi_input_verified=0
waydaw_xl_state=null
waydaw_xl_status=""
waydaw_midi_mode() {
  local mode="off" config_file="${XDG_CONFIG_HOME:-$HOME/.config}/waydaw/midi-route"
  if [[ ${WAYDAW_MIDI_ROUTE+x} ]]; then
    mode="${WAYDAW_MIDI_ROUTE:-off}"
  elif [[ -e "$config_file" || -L "$config_file" ]]; then
    [[ -f "$config_file" && -r "$config_file" ]] || {
      printf 'ERROR: MIDI route configuration is not a readable file.\n' >&2; return 1;
    }
    mode="$(cat -- "$config_file")" || return 1
  fi
  case "$mode" in
    off|bome) printf '%s\n' "$mode" ;;
    *) printf 'ERROR: MIDI route configuration must be off or bome.\n' >&2; return 1 ;;
  esac
}

waydaw_controller_relay_failed() {
  local log_file="$1" receipt="$2" directory result
  [[ -n "$log_file" ]] || return 1
  directory="${log_file%/*}"
  result="$directory/controller-relay.result"
  [[ ! -e "$result" && ! -L "$result" ]] || return 0
  # Readiness records participation even if the worker's receipt disappears.
  [[ -f "$directory/controller-relay.ready" || -e "$receipt" || -L "$receipt" ]] || return 1
  ! waydaw_worker_running "$receipt" || [[ -e "$result" || -L "$result" ]]
}

waydaw_maintain_launch_control_xl() {
  local root="$1" report status
  local config_file="${XDG_CONFIG_HOME:-$HOME/.config}/waydaw/launch-control-xl-reconnect"
  [[ -f "$config_file" && ! -L "$config_file" ]] || return 0
  if report="$(timeout --kill-after=1 2 python3 "$root/config/midi-routing.py" \
      maintain-xl --apply --xl-state "$waydaw_xl_state" 9>&- 8>&- 2>/dev/null)"; then
    status="${report%%$'\n'*}"
    waydaw_xl_state="${report#*$'\n'}"
    if [[ "$status" != "$waydaw_xl_status" ]]; then
      printf 'midi_launch_control_xl=%s\n' "$status" || true
      waydaw_xl_status="$status"
    fi
  fi
  return 0
}

waydaw_maintain_midi_routes() {
  local root="$1" mode="$2" with_bome="$3" report status
  local -a reconnect=()
  (( SECONDS >= waydaw_midi_next_check )) || return 0
  waydaw_midi_next_check=$((SECONDS + 2))
  [[ "${4:-0}" == 1 ]] || waydaw_maintain_launch_control_xl "$root"
  [[ "$mode" == bome && "$with_bome" == 1 ]] || return 0
  # The Python helper checks session and application ownership before every
  # change. Unavailable ports must leave Ableton open for audio and saving.
  status=waiting
  [[ "$waydaw_midi_input_verified" != 1 ]] || reconnect=(--reconnect)
  if report="$(timeout --kill-after=1 2 python3 "$root/config/midi-routing.py" route --mode bome --apply "${reconnect[@]}" 9>&- 8>&- 2>&1)"; then
    status=ready
    waydaw_midi_input_verified=1
  fi
  if [[ "$status" != "$waydaw_midi_status" ]]; then
    printf 'midi_routing=%s\n' "$status" || true
    [[ "$status" != waiting ]] || printf '%s\n' "$report" || true
    waydaw_midi_status="$status"
  fi
  return 0
}
