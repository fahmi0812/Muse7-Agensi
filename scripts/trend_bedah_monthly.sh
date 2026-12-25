#!/usr/bin/env bash
# Monthly TrendRadar videos + bedah. No LLM. TMPDIR stays under ~/.muse7/tmp.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
AGENCY="$(cd "${SCRIPT_DIR}/.." && pwd)"
RADAR="${TREND_RADAR_HOME:-$HOME/TrendRadar}"
LIB_ROOT="${TREND_LIBRARY_DIR:-$HOME/trend-library}"
DATA_DIR="${MUSE7_DATA_DIR:-$HOME/.muse7}"
export MUSE7_DATA_DIR="$DATA_DIR"
export TMPDIR="${DATA_DIR}/tmp"
mkdir -p "$TMPDIR" "$LIB_ROOT" "$DATA_DIR"

STAMP="$(date +%Y-%m)"
OUT="${LIB_ROOT}/${STAMP}"
PY="${RADAR}/.venv/bin/python"
mkdir -p "$OUT"

run_python_finish() {
  PYTHONPATH="${AGENCY}${PYTHONPATH:+:$PYTHONPATH}" python3 - "$@" <<'PY'
import sys
from pathlib import Path
from tools.trend_host import finish_monthly_bedah

status = sys.argv[1]
library = Path(sys.argv[2])
data_dir = Path(sys.argv[3])
finish_monthly_bedah(
    library_dir=library,
    data_dir=data_dir,
    prune=status == "READY",
    status=status,
)
PY
}

if [[ ! -x "$PY" ]]; then
  run_python_finish ERROR "$OUT" "$DATA_DIR"
  echo "TrendRadar venv missing: $PY" >&2
  exit 1
fi

set +e
"$PY" -m trendradar videos --out "$OUT" --markets JP,KR,ID,US --top 50 --under 30
VID_RC=$?
if [[ "$VID_RC" -eq 0 ]]; then
  "$PY" -m trendradar bedah --library "$OUT"
  BEDAH_RC=$?
else
  BEDAH_RC=1
fi
set -e

if [[ "$VID_RC" -eq 0 && "$BEDAH_RC" -eq 0 ]]; then
  run_python_finish READY "$OUT" "$DATA_DIR"
  exit 0
fi
run_python_finish ERROR "$OUT" "$DATA_DIR"
exit 1
