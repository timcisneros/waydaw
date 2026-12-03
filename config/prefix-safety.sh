#!/usr/bin/env bash
# Pure path validation shared by launch and cleanup. Resolve symlink aliases.
waydaw_fixed_prefix() {
  local parent prefix location path
  parent="$(realpath -e -- "$HOME/WinePrefixes")" || return 1
  prefix="$parent/$1-waydaw"
  if [[ ! -f "$prefix/system.reg" ]]; then
    printf 'ERROR: Install %s in its dedicated Wine prefix at %s.\n' "$1" "$prefix" >&2
    return 1
  fi
  for location in system.reg user.reg userdef.reg drive_c/windows/system32 drive_c/users drive_c/ProgramData; do
    path="$prefix/$location"
    if [[ "$(realpath -m -- "$path")" != "$path" ]]; then
      printf 'ERROR: Wine prefix path escapes its expected location: %s\n' "$path" >&2
      return 1
    fi
  done
  printf '%s\n' "$prefix"
}

waydaw_copied_prefix() {
  local working candidate
  working="$(realpath -m -- "$HOME/WinePrefixes/ableton12")" || return 1
  candidate="$(realpath -m -- "${WAYDAW_ABLETON_RUNNER_PREFIX:-$HOME/WinePrefixes/ableton12-winebase-protonexp-test}")" || return 1
  if [[ "$candidate" == "$working" || "$candidate/" == "$working/"* || "$working/" == "$candidate/"* ]]; then
    printf 'ERROR: refuses to target the working prefix or an overlapping path: %s\n' "$candidate" >&2
    return 1
  fi
  local app_prefix
  for app_prefix in fl-studio-waydaw bome-waydaw; do
    app_prefix="$(realpath -m -- "$HOME/WinePrefixes/$app_prefix")" || return 1
    if [[ "$candidate/" == "$app_prefix/"* || "$app_prefix/" == "$candidate/"* ]]; then
      printf 'ERROR: Ableton prefix overlaps another WayDAW app prefix: %s\n' "$app_prefix" >&2
      return 1
    fi
  done
  if [[ "$candidate" == *$'\n'* ]]; then
    printf 'ERROR: prefix paths must not contain newlines.\n' >&2
    return 1
  fi
  local path resolved
  for path in "$candidate/drive_c/windows/system32" "$candidate/drive_c/users" "$candidate/drive_c/ProgramData" "$candidate/drive_c/Program Files" "$candidate/drive_c/Program Files (x86)"; do
    resolved="$(realpath -m -- "$path")" || return 1
    [[ "$resolved/" == "$candidate/"* ]] || {
      printf 'ERROR: copied-prefix directory escapes the prefix: %s\n' "$path" >&2
      return 1
    }
  done
  printf '%s\n' "$candidate"
}
