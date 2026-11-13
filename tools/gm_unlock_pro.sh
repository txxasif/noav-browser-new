#!/usr/bin/env bash
# gm_unlock_pro.sh — remove the Genymotion Player's "UPGRADE TO PRO" feature gate
# by patching the licence feature dispatcher in plugins/libgmplayerplugin.so.
#
# What is being patched (Genymotion 3.10.0, plugin 37 MB, stripped):
#
#   .data.rel.ro QMetaObject for `LicensedFeatures` -> qt_static_metacall @0x370370
#     _c == 1 (QMetaObject::ReadProperty)  ->  0x370190
#         cmp $0x1c,%esi          ; 29 properties, ids 0..28
#         lea  table(%rip),%rdx   ; relative jump table
#         jmp  *(%rdx,%rsi,4)
#     every case calls a tiny getter (0x36efb0, 0x36ef10, 0x36edb0, ...) and does
#     `mov %al,(%rbx)` — the property value lands where QML reads it.
#
#   Those 29 bools are the licence feature flags (`phoneCallAllowed`, …). QML asks
#   PlayerFeaturesConfig.isFeatureActive(Feature.BASEBAND) which reads them, and
#   SharedTranslations::License.getFeatureNotAvailableForFreeError is what draws
#   the "UPGRADE TO PRO" banner.
#
# Patch: 0x370190 = c6 02 01 c3   (movb $1,(%rdx) ; ret)
#   -> every property read returns true, i.e. every feature is licensed.
#
#   file offset == vaddr here (the .text section is mapped 1:1 in this build),
#   verify with: readelf -SW libgmplayerplugin.so | grep ' .text'
#
# usage:
#   ./gm_unlock_pro.sh status
#   ./gm_unlock_pro.sh apply
#   ./gm_unlock_pro.sh revert
#   ./gm_unlock_pro.sh apply --restart      # also restarts a running Player
set -euo pipefail

GM="${GENYMOTION_HOME:-$HOME/.local/share/genymotion}"
SO="$GM/plugins/libgmplayerplugin.so"
BAK="$SO.orig"
OFF=$((0x370190))
PATCH="c60201c3"
ORIG="53488b1a"          # push %rbx ; mov (%rdx),%rbx

hexat() { dd if="$1" bs=1 skip="$2" count=4 status=none | xxd -p; }

status() {
  [ -f "$SO" ] || { echo "missing $SO"; exit 1; }
  local cur; cur=$(hexat "$SO" "$OFF")
  echo "plugin : $SO"
  echo "offset : 0x$(printf '%x' "$OFF")"
  echo "bytes  : $cur"
  case "$cur" in
    "$PATCH") echo "state  : PATCHED (feature gate removed)" ;;
    "$ORIG")  echo "state  : stock (gate active)" ;;
    *)        echo "state  : UNKNOWN (different Genymotion build? verify the offset)" ;;
  esac
  [ -f "$BAK" ] && echo "backup : $BAK"
}

apply() {
  local cur; cur=$(hexat "$SO" "$OFF")
  if [ "$cur" = "$PATCH" ]; then echo "already patched"; return; fi
  [ "$cur" = "$ORIG" ] || { echo "refusing: unexpected bytes $cur at 0x$(printf '%x' "$OFF")"; exit 1; }
  [ -f "$BAK" ] || cp "$SO" "$BAK"
  printf "$(echo "$PATCH" | sed 's/../\\x&/g')" |
    dd of="$SO" bs=1 seek="$OFF" count=4 conv=notrunc status=none
  echo "patched $(hexat "$SO" "$OFF")"
}

revert() {
  [ -f "$BAK" ] || { echo "no backup"; exit 1; }
  cp "$BAK" "$SO"
  echo "reverted from $BAK"
}

restart_player() {
  local vm="${1:-}"
  pkill -f "$GM/player --vm-name $vm" 2>/dev/null || true
  sleep 2
  [ -n "$vm" ] && nohup "$GM/player" --vm-name "$vm" --referer launchpad >/tmp/gm-player.log 2>&1 &
}

cmd="${1:-status}"
case "$cmd" in
  status) status ;;
  apply)  apply;  status ;;
  revert) revert; status ;;
  *) echo "usage: $0 {status|apply|revert} [vm-uuid]"; exit 2 ;;
esac
