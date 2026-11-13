#!/usr/bin/env bash
# build_trust_image.sh — reproducible redroid 13 image with GApps + bootless Magisk.
#
# Why a script: the upstream patcher (huni-ee/redroid-patch-script) targets the
# LATEST Magisk release, and the latest one (v31.1) no longer ships
# `assets/stub.apk`, which the patcher extracts -> hard failure. The last
# release that satisfies every constraint the patcher has is v30.4:
#   * assets/stub.apk            (dropped in v31.1)
#   * lib/x86_64/libinit-ld.so   (added in v28.1)
#   * exactly 2 × `u:r:zygote:s0` in libmagisk.so (v29.0 has 1)
# v30.4 is flagged `prerelease` on GitHub and predates asset digests, so the
# patcher must also be told to accept a pinned release without a digest.
# Verified end-to-end 2026-10-30 (see the Obsidian note "R&D — IG Device Trust").
#
# Usage:
#   tools/build_trust_image.sh                 # 13.0.0 + litegapps + magisk v30.4
#   tools/build_trust_image.sh --gapps-only    # no Magisk (smaller, no root)
#   MAGISK_VERSION=v28.1 tools/build_trust_image.sh
#   WORKDIR=~/redroid-build tools/build_trust_image.sh
set -euo pipefail

ANDROID="${ANDROID:-13.0.0}"
MAGISK_VERSION="${MAGISK_VERSION:-v30.4}"
WORKDIR="${WORKDIR:-$HOME/redroid-build}"
PATCHER_REPO="${PATCHER_REPO:-https://github.com/huni-ee/redroid-patch-script}"
MODE=gapps-magisk
for arg in "$@"; do
  case "$arg" in
    --gapps-only) MODE=gapps ;;
    --help|-h) sed -n '2,25p' "$0"; exit 0 ;;
    *) echo "unknown arg: $arg" >&2; exit 2 ;;
  esac
done

need() { command -v "$1" >/dev/null || { echo "missing dependency: $1" >&2; exit 1; }; }
need docker; need node; need git; need python3
node -e 'process.exit(parseInt(process.versions.node) < 22 ? 1 : 0)' \
  || { echo "node >= 22 required (found $(node -v))" >&2; exit 1; }

mkdir -p "$WORKDIR"
cd "$WORKDIR"
if [ ! -d redroid-patch-script/.git ]; then
  git clone --depth 1 "$PATCHER_REPO" redroid-patch-script
fi
cd redroid-patch-script
[ -d node_modules ] || npm install --silent

# --- patch the patcher (idempotent) ---------------------------------------
python3 - <<'PY'
import re, pathlib
p = pathlib.Path('src/patches/magisk.js')
s = p.read_text()

if 'MAGISK_VERSION' not in s:
    s = s.replace(
"""    console.log('Checking the latest official Magisk release');
    const officialRelease = await fetchJson(OFFICIAL_LATEST_API);""",
"""    // Allow pinning an older Magisk (v30.4 is the last with assets/stub.apk).
    const pinned = String(process.env.MAGISK_VERSION || '').replace(/^v/, '').trim();
    console.log(pinned
      ? `Using pinned official Magisk release v${pinned}`
      : 'Checking the latest official Magisk release');
    const officialRelease = await fetchJson(pinned
      ? `https://api.github.com/repos/topjohnwu/Magisk/releases/tags/v${pinned}`
      : OFFICIAL_LATEST_API);""")

if 'prerelease && !pinned' not in s:
    s = s.replace("if (!officialRelease.tag_name || officialRelease.draft || officialRelease.prerelease) {",
                  "if (!officialRelease.tag_name || officialRelease.draft\n        || (officialRelease.prerelease && !pinned)) {")

if 'digest = ' not in s:
    s = s.replace(
"""    const officialAsset = findMagiskAsset(officialRelease, version, 'official Magisk');
    return Object.freeze({
      version,
      officialUrl: officialAsset.browser_download_url,
      officialSha256: readSha256Digest(officialAsset, 'official Magisk')
    });""",
"""    const officialAsset = findMagiskAsset(officialRelease, version, 'official Magisk');
    let digest = '';
    try {
      digest = readSha256Digest(officialAsset, 'official Magisk');
    } catch (err) {
      if (!pinned) throw err;   // pre-digest releases (v30.4) carry no asset digest
      console.log('  Pinned release has no GitHub digest — verification skipped');
    }
    return Object.freeze({
      version,
      officialUrl: officialAsset.browser_download_url,
      officialSha256: digest
    });""")

if 'if (!expected) return fs.existsSync(file);' not in s:
    s = s.replace(
"""function hasExpectedHash(file, expected) {
  return fs.existsSync(file) && sha256File(file) === expected;
}""",
"""function hasExpectedHash(file, expected) {
  if (!expected) return fs.existsSync(file);   // pinned release: no digest
  return fs.existsSync(file) && sha256File(file) === expected;
}""")

s = s.replace("if (actualHash !== this.release.officialSha256) {",
              "if (this.release.officialSha256 && actualHash !== this.release.officialSha256) {")
p.write_text(s)
print('patcher patched')
PY

# --- build ------------------------------------------------------------------
ARGS=(-a "$ANDROID")
case "$MODE" in
  gapps-magisk) ARGS+=(-gapps -magisk) ;;
  gapps)        ARGS+=(-gapps) ;;
esac

echo "== build plan"
MAGISK_VERSION="$MAGISK_VERSION" node main.js "${ARGS[@]}" --dry-run
echo "== building (this pulls ~1 GB and takes a few minutes)"
MAGISK_VERSION="$MAGISK_VERSION" node main.js "${ARGS[@]}"

TAG="redroid/redroid:${ANDROID}$([ "$MODE" = gapps-magisk ] && echo _litegapps_magisk || echo _litegapps)"
cat <<EOF

== done: $TAG

Run a trust box (1080x2400 @411dpi, paste your own model props):

  docker run -itd --privileged --name trustbox \\
    -v \$HOME/redroid-data/trustbox:/data -p 5570:5555 \\
    $TAG \\
    androidboot.redroid_width=1080 androidboot.redroid_height=2400 \\
    androidboot.redroid_dpi=411 androidboot.redroid_gpu_mode=guest \\
    ro.product.model=Pixel_7 ro.product.brand=google

Then, inside it (Magisk is bootless, no app needed):

  adb connect localhost:5570
  adb shell su 0 /sbin/magisk -V          # expect 30400 for v30.4
  python -m emu.trust localhost:5570      # audit: gms/gsf/keystore/sensors/licensing
  python -m emu.keybox status localhost:5570

TEE module + keybox (after the image is up):

  adb push TEESimulator-v4.0-34-Release.zip /data/local/tmp/teesim.zip
  adb shell su 0 /sbin/magisk --install-module /data/local/tmp/teesim.zip
  # module lands in modules_update -> merge it, then docker restart the container:
  adb shell su 0 sh -c 'cp -a /data/adb/modules_update/teesim/. /data/adb/modules/teesim/ \\
      && rm -rf /data/adb/modules_update/teesim && rm -f /data/adb/modules/teesim/update'
  python -m emu.keybox install localhost:5570 keybox.xml
EOF
