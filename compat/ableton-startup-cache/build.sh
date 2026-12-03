#!/usr/bin/env bash
set -euo pipefail
umask 077

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
here="$root/compat/ableton-startup-cache"
runners="$root/.local-runners"
base="$runners/kron4ek-proton-exp-11.0"
target="$base-volume-cache"
library=lib/wine/x86_64-unix/ntdll.so
module=dlls/ntdll/ntdll.so
module_patch=mountmgr-volume-cache.patch
build_options=(--without-x --without-vulkan --without-freetype)
revision=d0c1d0160f9ccc746e62ea0c6da469d992430078
# shellcheck source=../../config/validated-runtime.sh
source "$root/config/validated-runtime.sh"

compile_only=0
if [[ $# == 2 && "$1" == --compile-only ]]; then
  compile_only=1
  target="$(realpath -m -- "$2")"
elif [[ $# == 2 && "$1" == --x11-focus ]]; then
  compile_only=1
  target="$(realpath -m -- "$2")"
  library=lib/wine/x86_64-unix/winex11.so
  module=dlls/winex11.drv/winex11.so
  module_patch=x11-focus-grab.patch
  build_options=(--with-x --with-vulkan --with-opengl)
  if [[ -n "${WAYDAW_X11_DEVEL_ROOT:-}" ]]; then
    build_options+=(--x-includes="$WAYDAW_X11_DEVEL_ROOT/usr/include" --x-libraries="$WAYDAW_X11_DEVEL_ROOT/usr/lib64")
  fi
elif [[ $# != 0 ]]; then
  printf 'Usage: %s [--compile-only OUTPUT_DIRECTORY | --x11-focus OUTPUT_DIRECTORY]\n' "$0" >&2
  exit 2
fi

if [[ "$(uname -m)" != x86_64 ]]; then
  printf 'This Wine startup cache is built for the x86-64 runtime.\n' >&2
  exit 1
fi
if [[ -e "$target" || -L "$target" ]]; then
  printf 'A startup cache runtime already exists at %s.\n' "$target" >&2
  exit 1
fi
if (( ! compile_only )); then
  printf '%s  %s\n' \
    "$WAYDAW_PROTON_EXP_NTDLL_SHA256" "$base/$library" \
    "$WAYDAW_PROTON_EXP_WINESERVER_SHA256" "$base/bin/wineserver" |
    sha256sum --check --status
fi

work="$(mktemp -d "${target%/*}/.ableton-startup-cache.XXXXXX")"
trap 'status=$?; if (( status )); then printf "Build files are in %s\n" "$work" >&2; fi' EXIT
git init -q "$work/source"
git -C "$work/source" config core.abbrev 11
GIT_TERMINAL_PROMPT=0 timeout 180 git -C "$work/source" -c http.version=HTTP/1.1 fetch \
  --depth=1 --no-tags https://github.com/ValveSoftware/wine.git "$revision"
git -C "$work/source" -c core.hooksPath=/dev/null checkout -q --detach FETCH_HEAD
[[ "$(git -C "$work/source" rev-parse HEAD)" == "$revision" ]]
curl --max-time 30 --fail --silent --show-error --location \
  https://raw.githubusercontent.com/Kron4ek/Wine-Builds/8bc30cf/fix-proton-compilation-and-version-output.patch \
  -o "$work/producer.patch"
printf '%s  %s\n' 'fc8826f9df057d44b738211043a7d3a01b6ee1b991f78c84c5a68faa617cc31d' "$work/producer.patch" |
  sha256sum --check --status
mkdir "$work/build"
patch -d "$work/source" -Np1 < "$work/producer.patch" > "$work/patches.log"
patch -d "$work/source" -Np1 < "$here/$module_patch" >> "$work/patches.log"
(cd "$work/source" && bash ./autogen.sh) > "$work/autogen.log" 2>&1
(
  cd "$work/build"
  CFLAGS='-march=x86-64 -msse3 -mfpmath=sse -O3' "$work/source/configure" \
    --enable-win64 --without-oss --disable-winemenubuilder --disable-tests \
    --without-wayland --without-cups --without-unwind "${build_options[@]}" \
    > "$work/configure.log" 2>&1 || { tail -n 45 "$work/configure.log" >&2; exit 1; }
  if [[ "$module_patch" == x11-focus-grab.patch ]]; then
    for feature in LIBXFIXES LIBXI LIBXRANDR LIBVULKAN LIBEGL LIBGL; do
      if ! grep -q "^#define SONAME_$feature " include/config.h; then
        printf 'Wine did not detect the required %s development files.\n' "$feature" >&2
        exit 1
      fi
    done
  fi
  make -j6 "$module" > "$work/build.log" 2>&1 || { tail -n 65 "$work/build.log" >&2; exit 1; }
)
install -D -m 755 "$work/build/$module" "$work/cache/$library"
if (( ! compile_only )); then
  expected="$("$base/bin/wine" --version)"
  actual="$(bwrap --bind / / --dev-bind /dev /dev --ro-bind "$work/cache/$library" "$base/$library" -- "$base/bin/wine" --version)"
  [[ "$actual" == "$expected" ]]
fi
mv -T --no-clobber -- "$work/cache" "$target"
test ! -e "$work/cache"
sha256sum -- "$target/$library"
rm -rf -- "$work"
