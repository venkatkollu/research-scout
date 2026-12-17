#!/usr/bin/env bash
# Build the Linux installable(s) into release/linux/.
#
#   release/build-linux.sh             # AppImage (+ .deb, and .rpm when rpmbuild exists)
#   release/build-linux.sh --debug     # fast un-bundled build (no artifacts copied)
#
# Rebuilds everything from source each time, so a feature change made in
# backend/ or frontend/ is always inside the produced AppImage. The actual
# build is the existing pipeline (desktop/build.sh); this wrapper only picks
# bundle targets and collects the results in one place.
set -euo pipefail

unset PYTHONPATH   # a stray PYTHONPATH breaks the PyInstaller analysis

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/release/linux"
cd "$ROOT"

DEBUG=0
for arg in "$@"; do
  [[ "$arg" == "--debug" ]] && DEBUG=1
done

if [[ "$DEBUG" == "1" ]]; then
  exec bash desktop/build.sh --debug
fi

# AppImage runs on both Ubuntu and Fedora as-is. Native packages are a bonus
# for people who prefer a system install, so only ask for what can be built.
BUNDLES="appimage"
if command -v dpkg-deb >/dev/null 2>&1; then
  BUNDLES="$BUNDLES,deb"
fi
if command -v rpmbuild >/dev/null 2>&1; then
  BUNDLES="$BUNDLES,rpm"
fi

echo "==> building bundles: $BUNDLES"
bash desktop/build.sh --bundles "$BUNDLES"

echo "==> collecting artifacts into release/linux"
mkdir -p "$OUT"
find "$OUT" -maxdepth 1 -type f \
  \( -name '*.AppImage' -o -name '*.deb' -o -name '*.rpm' \) -delete
find desktop/src-tauri/target/release/bundle -maxdepth 2 -type f \
  \( -name '*.AppImage' -o -name '*.deb' -o -name '*.rpm' \) \
  -exec cp -f {} "$OUT"/ \;
# Tauri sometimes names the AppImage with spaces; keep it executable.
find "$OUT" -maxdepth 1 -name '*.AppImage' -exec chmod +x {} \;

{
  echo "Research Scout — Linux build"
  echo "built_at: $(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  if command -v git >/dev/null 2>&1 && git -C "$ROOT" rev-parse --short HEAD >/dev/null 2>&1; then
    echo "commit: $(git -C "$ROOT" rev-parse --short HEAD)"
  fi
  echo "host: $(uname -srm)"
  echo "bundles: $BUNDLES"
} > "$OUT/BUILD_INFO.txt"

echo
echo "Artifacts in $OUT:"
ls -lh "$OUT"
