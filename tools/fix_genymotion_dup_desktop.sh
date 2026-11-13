#!/usr/bin/env bash
# fix_genymotion_dup_desktop.sh — collapse duplicate "Genymotion" launcher entries.
#
# GNOME's app grid indexes every *.desktop under the XDG data dirs. Genymotion's
# tarball installer drops one in ~/.local/share/applications, and a second copy
# survives in another dir (or a stale copy from an older installer) — the stale
# one usually has no Icon= that resolves, which is why one tile renders with the
# logo and the other as bare text.
#
# usage:
#   ./fix_genymotion_dup_desktop.sh            # report only
#   ./fix_genymotion_dup_desktop.sh --fix      # keep the canonical entry, hide the rest
#   ./fix_genymotion_dup_desktop.sh --purge    # same, but delete writable duplicates
set -euo pipefail

CANON="$HOME/.local/share/applications/genymotion.desktop"
DIRS=(
  "$HOME/.local/share/applications"
  "$HOME/.local/share/flatpak/exports/share/applications"
  "$HOME/.local/share/applications/snap"
  "/var/lib/flatpak/exports/share/applications"
  "/var/lib/snapd/desktop/applications"
  "/usr/local/share/applications"
  "/usr/share/applications"
  "$HOME/Desktop"
)

mapfile -t FOUND < <(
  for d in "${DIRS[@]}"; do
    [ -d "$d" ] || continue
    find "$d" -maxdepth 1 -name '*.desktop' -print0 2>/dev/null
  done | while IFS= read -r -d '' f; do
    grep -qiE '^Name(\[[^]]*\])?=.*Genymotion' "$f" 2>/dev/null && printf '%s\0' "$f"
  done | tr '\0' '\n' | sort -u
)

if [ "${#FOUND[@]}" -eq 0 ]; then
  echo "no Genymotion .desktop found — check ~/.local/share/applications manually"
  exit 0
fi

echo "found ${#FOUND[@]} entr(y|ies):"
for f in "${FOUND[@]}"; do
  exec_line=$(grep -m1 '^Exec=' "$f" | cut -d= -f2- || true)
  icon_line=$(grep -m1 '^Icon=' "$f" | cut -d= -f2- || true)
  hidden=$(grep -m1 '^Hidden=' "$f" | cut -d= -f2- || true)
  printf '  %-72s exec=%s icon=%s hidden=%s\n' "$f" "${exec_line:-none}" "${icon_line:-none}" "${hidden:-no}"
done

mode="${1:-}"
[ "$mode" = "--fix" ] || [ "$mode" = "--purge" ] || { echo; echo "(dry run — pass --fix to collapse, --purge to delete)"; exit 0; }

# Keep the canonical user entry if it exists, else the first whose Exec binary exists.
KEEP=""
if [ -f "$CANON" ]; then
  KEEP="$CANON"
else
  for f in "${FOUND[@]}"; do
    exe=$(grep -m1 '^Exec=' "$f" | cut -d= -f2- | awk '{print $1}')
    if [ -n "$exe" ] && { [ -x "$exe" ] || command -v "$exe" >/dev/null 2>&1; }; then KEEP="$f"; break; fi
  done
fi
[ -n "$KEEP" ] || KEEP="${FOUND[0]}"
echo
echo "keeping: $KEEP"

for f in "${FOUND[@]}"; do
  [ "$f" = "$KEEP" ] && continue
  if [ "$mode" = "--purge" ] && [ -w "$f" ]; then
    rm -f "$f" && echo "removed: $f"
  else
    # A user-level override with Hidden=true beats the real file, even read-only ones.
    name=$(basename "$f")
    ov="$HOME/.local/share/applications/$name"
    if [ "$ov" = "$f" ]; then
      grep -q '^Hidden=' "$ov" || printf '\nHidden=true\n' >>"$ov"
      echo "hidden : $f (Hidden=true appended)"
    else
      mkdir -p "$(dirname "$ov")"
      printf '[Desktop Entry]\nType=Application\nName=Genymotion\nHidden=true\nNoDisplay=true\n' >"$ov"
      echo "hidden : $f (override written to $ov)"
    fi
  fi
done

command -v update-desktop-database >/dev/null && update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
echo
echo "done. GNOME Shell caches the app grid — press Alt+F2, type 'r', Enter (X11) or log out/in."
