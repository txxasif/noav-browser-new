#!/usr/bin/env bash
# gm_baseband.sh — drive Genymotion's baseband/SIM state without the Pro widget.
#
# The Baseband dialog is a thin front-end: it writes gsm.* / persist.gsm.*
# properties into the guest and lets genyd's baseband module pick them up.
# The "UPGRADE TO PRO" banner + disabled APPLY are client-side UI gating only —
# genyd never asks for a licence. So the same state can be pushed over adb.
#
#   ./gm_baseband.sh 127.0.0.1:6555 310 260 T-Mobile us 260 15555218135
#   ./gm_baseband.sh 127.0.0.1:6555 --show
#   ./gm_baseband.sh 127.0.0.1:6555 --default      # back to the stock GM values
#
# args: SERIAL MCC MNC ALPHA ISO MSIN PHONE
set -euo pipefail

SER="${1:?adb serial, e.g. 127.0.0.1:6555}"
shift || true

adb_shell() { adb -s "$SER" shell "$@"; }

show() {
  adb_shell 'for p in gsm.operator.numeric gsm.operator.alpha gsm.operator.iso-country \
      gsm.sim.operator.numeric gsm.sim.operator.alpha gsm.sim.operator.iso-country \
      gsm.sim.state persist.gsm.sim.msin persist.gsm.sim.phone; do \
      printf "%-34s %s\n" "$p" "$(getprop $p)"; done'
}

restart_radio() {
  # gsm.* are read by the phone process at start-up; a restart re-reads them.
  adb_shell 'am force-stop com.android.phone' || true
  adb_shell 'cmd phone set-sim-count 1' 2>/dev/null || true
  sleep 3
}

case "${1:---show}" in
  --show)
    show
    exit 0
    ;;
  --default)
    MCC=310; MNC=260; ALPHA=Android; ISO=us; MSIN=000000000; PHONE=15555218135
    ;;
  *)
    MCC="${1:?MCC}"; MNC="${2:?MNC}"; ALPHA="${3:-$MCC$MNC}"; ISO="${4:-us}"
    MSIN="${5:-0}"; PHONE="${6:-}"
    ;;
esac

NUM="$MCC$MNC"
echo ">> operator/SIM = $NUM ($ALPHA / $ISO), msin=$MSIN phone=${PHONE:-<none>}"

# Operator + SIM. Keep them IDENTICAL: a 310-260 operator with a 310-270 SIM is
# exactly the self-contradiction the farm audit flags (stock GM ships that pair).
adb_shell "setprop gsm.operator.numeric $NUM"
adb_shell "setprop gsm.operator.alpha '$ALPHA'"
adb_shell "setprop gsm.operator.iso-country $ISO"
adb_shell "setprop gsm.sim.operator.numeric $NUM"
adb_shell "setprop gsm.sim.operator.alpha '$ALPHA'"
adb_shell "setprop gsm.sim.operator.iso-country $ISO"
adb_shell "setprop gsm.sim.state LOADED"

# genyd's own persist namespace (what the widget's MSIN/Phone fields write).
adb_shell "setprop persist.gsm.sim.msin $MSIN"
if [ -n "$PHONE" ]; then
  adb_shell "setprop persist.gsm.sim.phone $PHONE"
fi

restart_radio
echo ">> after restart:"
show

cat <<'NOTE'

notes
  * 310-260 = T-Mobile US. 310-270 also reports "T-Mobile" but is the legacy
    VoiceStream range — pick one and use it for BOTH operator and SIM.
  * phone: +1 555-0100..0199 is reserved for fiction and is a known tell;
    an empty line is safer than a 555 number.
  * ro.* (IMEI/MEID, hardware) cannot be set at runtime — that is a boot prop,
    i.e. an image patch (tools/gm_identity.py) or the widget's genyd call.
NOTE
