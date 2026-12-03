#!/usr/bin/env bash
# Read-only Bome installation and project discovery.
waydaw_bome_project() {
  local project="" config_file="${XDG_CONFIG_HOME:-$HOME/.config}/waydaw/bome-project"
  if [[ ${WAYDAW_BOME_PROJECT+x} ]]; then
    project="$WAYDAW_BOME_PROJECT"
  elif [[ -e "$config_file" || -L "$config_file" ]]; then
    [[ -f "$config_file" && -r "$config_file" ]] || {
      printf 'ERROR: Bome project configuration is not a readable file.\n' >&2; return 1;
    }
    project="$(cat -- "$config_file")" || return 1
  fi
  [[ -n "$project" ]] || return 0
  if [[ "$project" != /* || "$project" == *$'\n'* || "$project" == *$'\r'* \
        || "${project,,}" != *.bmtp || ! -f "$project" || ! -r "$project" ]]; then
    printf 'ERROR: Bome project must be one readable absolute .bmtp path.\n' >&2
    return 1
  fi
  realpath -e -- "$project"
}

waydaw_bome_executable() {
  local prefix="$1" candidate="" path
  local -a candidates=()
  for path in \
    "$prefix/drive_c/Program Files/Bome MIDI Translator Pro/MIDITranslator.exe" \
    "$prefix/drive_c/Program Files/Bome/Bome MIDI Translator Pro/MIDITranslator.exe" \
    "$prefix/drive_c/Program Files (x86)/Bome MIDI Translator Pro/MIDITranslator.exe" \
    "$prefix/drive_c/Program Files (x86)/Bome/Bome MIDI Translator Pro/MIDITranslator.exe"; do
    if [[ -f "$path" ]]; then candidate="$path"; break; fi
  done
  if [[ -z "$candidate" ]]; then
    # Exact application names exclude setup programs and executable backups.
    mapfile -d '' -t candidates < <(find "$prefix/drive_c" -type f \( -iname 'MIDITranslator.exe' -o -iname 'Bome MIDI Translator Pro.exe' \) -print0 2>/dev/null)
    if [[ ${#candidates[@]} -gt 1 ]]; then
      printf 'ERROR: Multiple Bome executables found outside the standard locations; install Bome in a standard location.\n' >&2
      return 1
    fi
    candidate="${candidates[0]:-}"
  fi
  if [[ -z "$candidate" ]]; then
    printf 'ERROR: Bome MIDI Translator Pro is missing from %s; install it before starting a full session.\n' "$prefix" >&2
    return 1
  fi
  if [[ "${WAYDAW_ABLETON_RUNNER:-}" == proton-exp || "${WAYDAW_BOME_DEDICATED:-0}" == 1 ]]; then
    candidate="$(realpath -e -- "$candidate")" || return 1
    [[ "$candidate/" == "$prefix/"* ]] || {
      printf 'ERROR: Bome executable escapes the copied prefix.\n' >&2
      return 1
    }
  fi
  printf '%s\n' "$candidate"
}

waydaw_bome_prefix() {
  local prefix
  prefix="$(waydaw_fixed_prefix bome)" || return 1
  [[ -d "$prefix/drive_c/windows/system32" ]] || return 1
  printf '%s\n' "$prefix"
}
