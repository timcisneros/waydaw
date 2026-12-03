#!/usr/bin/env bash
# FL Studio payload, run in the session worker's owned process group.
set -euo pipefail
config_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
wine="$1" executable="$2" startup_dir="$3" native="$4" observe="$5"
cd -- "${executable%/*}"
project="${6:-}"
args=()
if [[ -n "$project" ]]; then
  windows_project="$(timeout --kill-after=1 8 "$wine" winepath.exe -w "$project")"
  windows_project="${windows_project%$'\r'}"
  [[ -n "$windows_project" && "$windows_project" != *$'\n'* ]] || exit 1
  args=("$windows_project")
fi
if [[ "$observe" == 0 ]]; then
  exec "$wine" "$executable" "${args[@]}"
fi

wine_command=("$wine")
if [[ "$native" == 1 ]]; then
  wine_command=(env -u DISPLAY "$wine")
fi
mkfifo -m 600 "$startup_dir/ready"
exec 8<>"$startup_dir/ready"
(
  if ! IFS= read -r -t 8 -u 8; then
    printf 'WARN: startup paint observer did not acknowledge launch; opening FL Studio.\n' >&2
  fi
  exec 8>&-
  exec "${wine_command[@]}" "$executable" "${args[@]}"
) &
app=$!
startup_logs="$WINEPREFIX/drive_c/users/${HOME##*/}/Documents/Image-Line/FL Studio/Support/Logs/Startup"
python3 -I "$config_dir/fl-studio-startup.py" "$app" 8 "$startup_dir" "$native" "$startup_logs" &
observer=$!
exec 8>&-
result=0
wait "$app" || result=$?
wait "$observer" || true
exit "$result"
