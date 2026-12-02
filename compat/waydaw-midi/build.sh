#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
out="$root/.local-tools/waydaw-midi"
mkdir -p -- "$out"
temporary=$(mktemp -- "$out/.relay-XXXXXX")
trap '[[ ! -e "$temporary" ]] || unlink -- "$temporary"' EXIT
if [[ -n "${WAYDAW_ALSA_INCLUDE_DIR:-}" ]]; then
  headers=(-isystem "$WAYDAW_ALSA_INCLUDE_DIR")
  libraries=(-l:libasound.so.2)
else
  read -r -a headers <<< "$(pkg-config --cflags alsa)"
  read -r -a libraries <<< "$(pkg-config --libs alsa)"
fi
cc -std=gnu11 -Wall -Wextra -Werror -O2 "${headers[@]}" \
  "$root/compat/waydaw-midi/relay.c" "${libraries[@]}" -o "$temporary"
chmod 755 "$temporary"
mv -f -- "$temporary" "$out/relay"
