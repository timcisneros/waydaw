#!/usr/bin/env bash
# Process identity and bounded cleanup for session-owned processes.
waydaw_ableton_recovery_pending() {
  local runtime="$1" receipt
  for receipt in session.state bridge.state ableton.state bome.state controller-relay.state authorization.state recording-lease.json recording-realtime.json; do
    [[ ! -e "$runtime/$receipt" ]] || return 0
  done
  return 1
}

waydaw_idle_session_status() {
  local lock="$1" identity major minor inode device status
  if [[ ! -e "$lock" && ! -L "$lock" ]]; then
    printf 'stopped\n'
    return
  fi
  if [[ ! -f "$lock" ]] || ! identity="$(stat -Lc '%Hd %Ld %i' -- "$lock")"; then
    printf 'unknown\n'
    return
  fi
  read -r major minor inode <<<"$identity"
  printf -v device '%02x:%02x:%s' "$major" "$minor" "$inode"
  # Observing the kernel lock table keeps Status from contending with Start.
  status="$(awk -v device="$device" '
    $2 == "FLOCK" && $6 == device {held=1; exit}
    END {print held ? "busy" : "stopped"}
  ' /proc/locks)" || status=unknown
  printf '%s\n' "$status"
}

waydaw_hold_publication_lock() {
  local lock="$1/${3:-session}-publication.lock"
  exec 7>"$lock" || return 1
  if [[ "$2" == 0 ]]; then flock -n 7; else flock -w "$2" 7; fi
}

waydaw_app_service_name() {
  local identifier
  identifier="$(printf '%s' "$1" | sha256sum)" || return 1
  printf 'waydaw-%s-%s.service\n' "$2" "${identifier:0:12}"
}

waydaw_start_app_service() {
  local service key
  service="$(waydaw_app_service_name "$1" "$2")" || return 1
  shift 2
  local -a environment=()
  for key in DISPLAY WAYLAND_DISPLAY XAUTHORITY XDG_RUNTIME_DIR XDG_STATE_HOME XDG_CONFIG_HOME WAYDAW_BOME_PROJECT; do
    if [[ -v "$key" ]]; then environment+=("--setenv=$key=${!key}"); fi
  done
  timeout --kill-after=1 5 systemd-run --user --collect --quiet --expand-environment=no --property=Type=exec \
    --unit="$service" "${environment[@]}" "$@" 6>&- 7>&- 8>&- 9>&-
}

waydaw_session_in_preflight() {
  [[ -n "$1" && -f "$1/preflight" && ! -L "$1/preflight" ]]
}

waydaw_process_start() {
  local stat
  [[ "$1" =~ ^[0-9]+$ && -r "/proc/$1/stat" ]] || return 1
  stat="$(cat "/proc/$1/stat" 2>/dev/null)" || return 1
  stat="${stat##*) }"
  # Field 22 after removing PID/comm. The optional second argument requires
  # a matching process group. Zombies have exited, even before reaping.
  awk -v group="${2:-}" '$1 == "Z" || $1 == "X" || (group != "" && $3 != group) {exit 1} {print $20}' <<<"$stat"
}

waydaw_same_process() {
  [[ -n "$2" && "$(waydaw_process_start "$1" "${3:-}" || true)" == "$2" ]]
}

waydaw_protect_cleanup() {
  # Catch repeated signals in the supervisor. Exec'd helpers keep their
  # normal signal dispositions.
  trap ':' INT TERM HUP PIPE
}

waydaw_exit_on_signal() {
  waydaw_protect_cleanup
  case "$1" in
    129|130|143)
      # The supervising launcher reads this while recording cleanup.
      # shellcheck disable=SC2034
      desktop_exit_reason=cancelled ;;
  esac
  exit "$1"
}

waydaw_request_session_stop() {
  local pid="$1" birth="$2" cancelled="$3"
  [[ -n "$cancelled" && -e "$cancelled" ]] ||
    python3 "$ROOT_DIR/config/session-worker.py" terminate "$pid" "$birth"
}

waydaw_hold_cleanup_lock() {
  # FD 8 follows the application lock (FD 9) through worker handoff.
  exec 8>"$1/cleanup.lock"
  flock -n 8
}

waydaw_wait_session_cleanup() {
  local directory="$1" lock="$2"
  # An older supervisor may only have its application lock.
  if [[ -n "$directory" && -f "$directory/cleanup.lock" ]]; then
    lock="$directory/cleanup.lock"
  fi
  flock -w 45 "$lock" true
}

waydaw_record_cleanup() {
  local directory="$1" result_file="$2" status="$3" desktop_reason="$4"
  printf '%s\n' "$status" > "$result_file" || return 1
  if [[ -n "$desktop_reason" ]]; then
    printf '%s\n' "$desktop_reason" > "$directory/desktop.result" || true
  fi
}

waydaw_worker_running() {
  local receipt="$1"
  local -a owner=()
  [[ -f "$receipt" ]] && { mapfile -n 4 -t owner < "$receipt"; } 2>/dev/null &&
    [[ ${#owner[@]} == 3 && "${owner[0]}" =~ ^[1-9][0-9]*$ && "${owner[0]}" != 1 &&
       "${owner[1]}" =~ ^[0-9]+$ && "${owner[2]}" == process-group-v1 ]] &&
    waydaw_same_process "${owner[0]}" "${owner[1]}" "${owner[0]}"
}

waydaw_worker_exit_code() {
  local value
  if [[ ! -f "$1" || ! -r "$1" ]]; then
    printf '1\n'
    return 0
  fi
  value="$(cat -- "$1" 2>/dev/null)" || value=1
  if [[ "$value" =~ ^[0-9]{1,3}$ ]] && (( 10#$value <= 255 )); then
    printf '%s\n' "$((10#$value))"
  else
    # A missing or malformed result is a monitoring failure, never success.
    printf '1\n'
  fi
}

waydaw_wait_process_exit() {
  local pid="$1" birth="$2" deadline=$((SECONDS + $3))
  while waydaw_same_process "$pid" "$birth"; do
    (( SECONDS < deadline )) || return 1
    sleep 0.05
  done
}

waydaw_stop_owned_bridge() {
  local receipt="$1" pid birth
  local -a owner
  [[ -e "$receipt" ]] || return 0
  mapfile -t owner < "$receipt"
  if [[ ${#owner[@]} != 2 || ! "${owner[0]}" =~ ^[0-9]+$ || ! "${owner[1]}" =~ ^[0-9]+$ ]]; then
    printf 'ERROR: invalid bridge ownership record; recovery required.\n' >&2
    return 1
  fi
  pid="${owner[0]}"; birth="${owner[1]}"
  if waydaw_same_process "$pid" "$birth"; then
    kill -TERM "$pid" 2>/dev/null || true
    if ! waydaw_wait_process_exit "$pid" "$birth" 2; then
      # Recheck identity immediately before escalation; never kill a reused PID.
      if waydaw_same_process "$pid" "$birth"; then
        kill -KILL "$pid" 2>/dev/null || true
        printf 'bridge_stop=forced\n'
      fi
      if ! waydaw_wait_process_exit "$pid" "$birth" 2; then
        printf 'ERROR: owned MIDI bridge did not exit; recovery required.\n' >&2
        return 1
      fi
    fi
  fi
  rm -f -- "$receipt"
}

waydaw_stop_worker() {
  local receipt="$1" label="$2"
  [[ -e "$receipt" ]] || return 0
  # Recover bridge receipts written by the earlier PID-only launcher as well.
  if [[ "$label" == bridge && "$(wc -l < "$receipt")" == 2 ]]; then
    waydaw_stop_owned_bridge "$receipt"
  else
    python3 "$ROOT_DIR/config/session-worker.py" stop "$receipt" "$label"
  fi
}
