#!/usr/bin/env bash
# Select the X11 focus fix for an owned Proton app process only.
# shellcheck disable=SC2034
waydaw_select_proton_x11_focus() {
  local marker expected bubblewrap
  local runner="$1/.local-runners/kron4ek-proton-exp-11.0"
  local module=lib/wine/x86_64-unix/winex11.so
  local original="$runner/$module" candidate="$runner-x11-focus/$module"
  waydaw_proton_focus_launch=()
  marker="${XDG_CONFIG_HOME:-$HOME/.config}/waydaw/proton-x11-focus.sha256"
  [[ -e "$marker" || -L "$marker" ]] || return 0
  if [[ -f "$marker" && ! -L "$marker" && -f "$candidate" && ! -L "$candidate" ]] &&
      expected="$(<"$marker")" && [[ "$expected" =~ ^[a-f0-9]{64}$ ]] &&
      printf '%s  %s\n' "$WAYDAW_PROTON_EXP_WINEX11_SHA256" "$original" \
        "$WAYDAW_PROTON_EXP_WINESERVER_SHA256" "$runner/bin/wineserver" "$expected" "$candidate" |
        sha256sum --check --status 2>/dev/null && bubblewrap="$(command -v bwrap)"; then
    waydaw_proton_focus_launch=("$bubblewrap" --bind / / --dev-bind /dev /dev --ro-bind "$candidate" "$original" --)
    printf 'proton_x11_focus=verified\n'
    return 0
  fi
  printf 'ERROR: The configured Proton X11 focus fix or its pinned runtime could not be verified in %s.\n' "$1" >&2
  return 1
}
