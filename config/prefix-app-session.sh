#!/usr/bin/env bash
# Supervision for an app in its own fixed Wine prefix.
# shellcheck disable=SC2154
source "$ROOT_DIR/config/session-lifecycle.sh"
source "$ROOT_DIR/config/prefix-safety.sh"
runtime_dir="${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}}/waydaw"
log_root="${XDG_STATE_HOME:-$HOME/.local/state}/waydaw/logs"
lock="$runtime_dir/$app.lock"
receipt="$runtime_dir/$receipt_name"

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

read_session() {
  [[ -f "$receipt" ]] || return 1
  mapfile -t session < "$receipt" || return 1
  [[ ${#session[@]} == 6 && "${session[0]}" =~ ^[0-9]+$ &&
     "${session[1]}" =~ ^[0-9]+$ && "${session[3]}" == /* ]]
}

active_session() {
  waydaw_same_process "${session[0]}" "${session[1]}" &&
    tr '\0' '\n' < "/proc/${session[0]}/cmdline" | grep -Fx -- "${session[3]}/bin/$launcher" >/dev/null
}

clear_session() {
  local directory="$1" server="$2"
  # Stop the worker before touching the server. The idle-prefix check ran
  # before the ownership record was published.
  touch "$directory/cancelled" || return 1
  waydaw_stop_worker "$directory/$app-worker.state" "$app" || return 1
  if ! waydaw_session_in_preflight "$directory" && ! timeout --kill-after=1 5 "$server" -w 9>&- 8>&-; then
    printf 'Stopping background Wine processes in %s\n' "$WINEPREFIX"
    timeout --kill-after=1 5 "$server" -k 9>&- 8>&- || true
    timeout --kill-after=1 10 "$server" -w 9>&- 8>&- || return 1
  fi
  rm -f -- "$directory/ready" "$directory/startup.js" "$receipt"
}

if [[ "${1:-}" == status && $# == 1 ]]; then
  if read_session && active_session; then
    if waydaw_session_in_preflight "${session[5]}" || ! app_status_ready "${session[5]}"; then
      printf 'session=busy\n'
      exit 0
    fi
    app_running_status "${session[5]}"
    printf 'app=%s\npid=%s\nprefix=%s\ncheckout=%s\nsession_log=%s/session.log\n' \
      "$app" "${session[0]}" "${session[2]}" "${session[3]}" "${session[5]}"
  elif [[ -e "$receipt" ]]; then
    printf 'session=recovery-required\napp=%s\n' "$app"
  else
    printf 'session=%s\n' "$(waydaw_idle_session_status "$lock")"
  fi
  exit 0
fi

if [[ "${1:-}" == stop ]]; then
  if [[ ( $# == 2 && "${2:-}" == --dry-run ) || ( $# == 1 && "${WAYDAW_ABLETON_DRY_RUN:-0}" == 1 ) ]]; then
    read_session || exit 0
    printf 'would_stop_prefix=%s\n' "${session[2]}"
    exit 0
  fi
  [[ $# == 1 ]] || fail "Usage: waydaw $app stop [--dry-run]"
  [[ -d "$runtime_dir" ]] || exit 0
  umask 077
  waydaw_hold_publication_lock "$runtime_dir" 5 "$app" || fail "$label ownership was not published after 5 seconds; retry Stop."
  if ! read_session; then
    [[ -e "$receipt" ]] || exit 0
    fail "Invalid $label session record; recovery required."
  fi
  exec 7>&-
  [[ "${session[3]}" == "$ROOT_DIR" ]] || fail "Use the $label session's checkout to stop it: ${session[3]}"
  if active_session; then
    printf 'session_log=%s/session.log\n' "${session[5]}"
    completion="${session[5]}/cleanup.result"
    waydaw_request_session_stop "${session[0]}" "${session[1]}" "${session[5]}/cancelled"
    waydaw_wait_session_cleanup "${session[5]}" "$lock" || fail "$label did not stop within 45 seconds."
    [[ -f "$completion" && "$(<"$completion")" == 0 ]] || fail "$label cleanup failed. Inspect the session log and retry Stop."
  else
    exec 9>"$lock"
    flock -w 5 9 || fail "Session is starting or stopping; retry Stop shortly."
    [[ -e "$receipt" ]] || exit 0
    read_session || fail "Invalid $label session record; recovery required."
    expected_prefix="$(waydaw_fixed_prefix "$app")" || exit 1
    directory="${session[5]}"
    [[ "${session[2]}" == "$expected_prefix" &&
       "${session[3]}" == "$ROOT_DIR" && "${session[4]}" == /*/wineserver &&
       -x "${session[4]}" && -d "$directory" && ! -L "$directory" &&
       "${directory%/*}" == "$log_root" ]] || fail "$label session scope could not be verified."
    printf 'session_log=%s/session.log\n' "$directory"
    export WINEPREFIX="${session[2]}"
    clear_session "$directory" "${session[4]}" || fail "$label cleanup failed. Inspect the session log and retry Stop."
  fi
  exit 0
fi

if [[ "${1:-}" == start ]]; then shift; fi
app_preflight "$@"

umask 077
mkdir -p "$runtime_dir"
waydaw_hold_publication_lock "$runtime_dir" 0 "$app" || fail "$label is already starting."
exec 9>"$lock"
flock -n 9 || fail "$label is already starting, running, or stopping."
if [[ -e "$receipt" ]]; then
  fail "Session recovery required; run waydaw $app stop before starting $label."
fi

mkdir -p -- "$log_root"
log_dir="$(mktemp -d "$log_root/$(date +%Y%m%d-%H%M%S)-$log_tag-XXXXXX")"
touch "$log_dir/preflight"
waydaw_hold_cleanup_lock "$log_dir"
printf 'session_log=%s/session.log\n' "$log_dir"
exec > >(tee --output-error=warn-nopipe -a "$log_dir/session.log" 9>&- 8>&- 7>&-) 2>&1
birth="$(waydaw_process_start "$$")"
completion="$log_dir/cleanup.result"
worker_state="$log_dir/$app-worker.state"
worker_result="$log_dir/$app-worker.result"
desktop_exit_reason=
cleanup() {
  waydaw_protect_cleanup
  trap - EXIT
  local result="$1" cleanup_result=0
  exec >>"$log_dir/session.log" 2>&1
  if ! clear_session "$log_dir" "$wineserver"; then
    printf 'ERROR: %s cleanup failed; run waydaw %s stop to retry.\n' "$label" "$app"
    cleanup_result=1
  fi
  waydaw_record_cleanup "$log_dir" "$completion" "$cleanup_result" "$desktop_exit_reason"
  [[ "$result" != 0 ]] || result="$cleanup_result"
  exec 9>&- 8>&- 6>&-
  exit "$result"
}
trap 'cleanup "$?"' EXIT
trap 'waydaw_exit_on_signal 130' INT
trap 'waydaw_exit_on_signal 143' TERM
trap 'waydaw_exit_on_signal 129' HUP
trap 'waydaw_exit_on_signal 141' PIPE
temporary="$(mktemp "$runtime_dir/.$app-XXXXXX")"
printf '%s\n' "$$" "$birth" "$prefix" "$ROOT_DIR" "$wineserver" "$log_dir" > "$temporary"
mv -- "$temporary" "$receipt"
exec 7>&-

unset WINELOADER WINESERVER WINEARCH WINESERVERSOCKET WINELOADERNOEXEC WINEPRELOADRESERVE
app_runtime
# An independently launched application may already be using this prefix.
timeout --kill-after=1 5 "$wineserver" -w 9>&- 8>&- ||
  fail "Close applications in the $label prefix before retrying."
rm -f -- "$log_dir/preflight"
app_launch "$@"

python3 "$ROOT_DIR/config/session-worker.py" run "$worker_state" "$worker_result" \
  "$log_dir/cancelled" "$$" "$birth" "${launch[@]}" &
worker=$!
app_wait_ready
while [[ ! -f "$worker_result" ]]; do
  kill -0 "$worker" 2>/dev/null || fail "$label process owner exited unexpectedly."
  sleep 0.05
done
result="$(waydaw_worker_exit_code "$worker_result")"
if [[ "$result" != 0 ]]; then
  desktop_exit_reason="application-exit:$result:$label exited with code $result."
fi
exit "$result"
