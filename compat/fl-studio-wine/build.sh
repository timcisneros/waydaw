#!/usr/bin/env bash
# Rebuild the FL Studio XWayland driver against the qualified Fedora Wine source.
set -euo pipefail
umask 077

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
driver_only=0
if [[ "${1:-}" == --driver-only ]]; then
  driver_only=1
  shift
fi
if [[ $# -lt 1 || $# -gt 2 || "$(uname -m)" != x86_64 ]]; then
  printf 'Usage on x86-64: %s [--driver-only] OUTPUT_DIRECTORY [WINE_SOURCE_RPM]\n' "$0" >&2
  exit 2
fi

target="$(realpath -m -- "$1")"
srpm_name=wine-11.21-1.fc45.src.rpm
srpm_digest=6832ecd5ae9689cd099874dea69cdb1fb8d3774c96a3acf38956dac7ef470e0c
wine_lib=lib64/wine-wow64
driver="$wine_lib/wine/x86_64-unix/winex11.so"
if [[ -e "$target" || -L "$target" ]]; then
  printf 'Output already exists at %s\n' "$target" >&2
  exit 1
fi
if (( ! driver_only )); then
  # Use the companion loader, server and modules from the same Fedora package.
  printf '%s  %s\n' \
    ee96c76c38868f24907f0832942573d5a47ee9501fd645a8f15375abc944cfc9 /usr/bin/wine64 \
    68a5d1638039cd21eb18999616b5ebd0803f21e6f2e6de447527c3f9e094eeda /usr/bin/wineserver \
    ca555904c2b8dbcaaea084e4b9525d40754ad1e234962a5d579ba30327860415 "/usr/$driver" |
    sha256sum --check --status || { printf 'Expected Fedora Wine 11.21-1.fc45 x86-64.\n' >&2; exit 1; }
fi

work="$(mktemp -d "${target%/*}/.fl-studio-wine.XXXXXX")"
trap 'status=$?; if (( status )); then printf "Build files are in %s\n" "$work" >&2; fi' EXIT
srpm="${2:-$work/$srpm_name}"
if [[ $# == 1 ]]; then
  curl --max-time 180 --fail --silent --show-error --location \
    "https://kojipkgs.fedoraproject.org/packages/wine/11.21/1.fc45/src/$srpm_name" -o "$srpm"
fi
srpm="$(realpath -e -- "$srpm")"
printf '%s  %s\n' "$srpm_digest" "$srpm" | sha256sum --check --status
(
  cd "$work"
  rpm2cpio "$srpm" | cpio --quiet -id ./wine-11.21.tar.xz ./wine-cjk.patch ./wine-staging-11.21.tar.gz
  tar -xf wine-11.21.tar.xz
  patch -d wine-11.21 -Np1 < wine-cjk.patch > patches.log
  tar -xzf wine-staging-11.21.tar.gz -C wine-11.21 --strip-components=1
  cd wine-11.21
  python3 staging/patchinstall.py DESTDIR="$PWD" --all >> ../patches.log
  patch -Np1 < "$here/unclip-alpha.patch" >> ../patches.log
)

x11_paths=()
if [[ -n "${WAYDAW_X11_DEVEL_ROOT:-}" ]]; then
  x11_paths=(--x-includes="$WAYDAW_X11_DEVEL_ROOT/usr/include" --x-libraries="$WAYDAW_X11_DEVEL_ROOT/usr/lib64")
fi
mkdir "$work/build"
(
  cd "$work/build"
  "$work/wine-11.21/configure" --enable-win64 --disable-tests --with-x --with-xattr \
    --prefix=/usr --libdir="/usr/$wine_lib" --sysconfdir=/etc/wine "${x11_paths[@]}" \
    > "$work/configure.log" 2>&1 || { tail -n 45 "$work/configure.log" >&2; exit 1; }
  grep -Fxq '#define HAVE_LIBXSHAPE 1' include/config.h ||
    { printf 'Wine did not detect the XShape development headers.\n' >&2; exit 1; }
  make -j6 dlls/winex11.drv/winex11.so > "$work/build.log" 2>&1 ||
    { tail -n 45 "$work/build.log" >&2; exit 1; }
)

stage="$work/output"
if (( ! driver_only )); then
  install -D -m 755 /usr/bin/wine64 "$stage/bin/wine"
  install -D -m 755 /usr/bin/wineserver "$stage/bin/wineserver"
  mkdir -p "$stage/lib64" "$stage/share"
  cp -a --reflink=auto "/usr/$wine_lib" "$stage/lib64/"
  ln -s /usr/share/wine "$stage/share/wine"
fi
install -D -m 755 "$work/build/dlls/winex11.drv/winex11.so" "$stage/$driver"
if (( ! driver_only )); then
  [[ "$("$stage/bin/wine" --version)" == "$(/usr/bin/wine64 --version)" ]]
fi
mv -T --no-clobber -- "$stage" "$target"
test ! -e "$stage"
sha256sum -- "$target/$driver"
rm -rf -- "$work"
