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
  if [[ -s "$directory/controllers.owner" ]]; then
    ! cmp -s -- "$directory/controllers.owner" "${receipt%/*}/controllers.state" ||
      ! waydaw_worker_running "${receipt%/*}/controllers.state"
    return
  fi
  result="$directory/controller-relay.result"
  [[ ! -e "$result" && ! -L "$result" ]] || return 0
  # Readiness records participation even if the worker's receipt disappears.
  [[ -f "$directory/controller-relay.ready" || -e "$receipt" || -L "$receipt" ]] || return 1
  ! waydaw_worker_running "$receipt" || [[ -e "$result" || -L "$result" ]]
}

waydaw_join_controller_relay() {
  local runtime_dir="$1" log_dir="$2"
  local binary="$ROOT_DIR/.local-tools/waydaw-midi/relay"
  local log="$runtime_dir/controllers.log"
  [[ -x "$binary" ]] || return 1
  exec 6>"$runtime_dir/controllers-users.lock"
  flock -s -w 5 6 || return 1
  (
    flock -x -w 5 5 || exit 1
    if ! waydaw_worker_running "$runtime_dir/controllers.state"; then
      # An existing service can be between native relay processes.
      if [[ "$(waydaw_idle_session_status "$runtime_dir/controllers-owner.lock")" == stopped ]]; then
        waydaw_start_app_service "$runtime_dir" controllers python3 "$ROOT_DIR/config/controller-relay.py" \
          "$runtime_dir" "$log" "$binary" || exit 1
      fi
      local deadline=$((SECONDS + 5))
      until waydaw_worker_running "$runtime_dir/controllers.state"; do
        (( SECONDS < deadline )) || exit 1
        sleep .05
      done
    fi
    touch "$log_dir/controller-relay.ready" &&
      cp -- "$runtime_dir/controllers.state" "$log_dir/controllers.owner"
  ) 5>"$runtime_dir/controllers-start.lock"
}

waydaw_maintain_launch_control_xl() {
  local root="$1" relay_enabled="$2" report status
  local -a input=()
  local config_file="${XDG_CONFIG_HOME:-$HOME/.config}/waydaw/launch-control-xl-reconnect"
  if [[ "$relay_enabled" == 1 ]]; then
    input=(--relay)
  else
    [[ -f "$config_file" && ! -L "$config_file" ]] || return 0
  fi
  if report="$(timeout --kill-after=1 2 python3 "$root/config/midi-routing.py" \
      maintain-xl --apply --xl-state "$waydaw_xl_state" "${input[@]}" 9>&- 8>&- 6>&- 2>/dev/null)"; then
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
  local root="$1" mode="$2" relay_enabled="$3" runtime_dir="$4" report status
  local -a reconnect=()
  (( SECONDS >= waydaw_midi_next_check )) || return 0
  waydaw_midi_next_check=$((SECONDS + 2))
  waydaw_maintain_launch_control_xl "$root" "$relay_enabled"
  if [[ "$mode" != bome || ! -f "$runtime_dir/bome-session.state" ]]; then
    waydaw_midi_input_verified=0
    waydaw_midi_status=""
    return 0
  fi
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
