#!/usr/bin/env bash
# mem_pressure_guard.sh — POSIX Bash resource pressure pre-exec guard aligned with muse7_ctl.py govern
# Exit code mapping table:
#   0 = ALLOW_PARALLEL or SERIAL_ONLY (normal execution / serial fallback)
#   2 = THROTTLE_WAIT (system under moderate memory/PSI pressure, wait/throttle)
#   3 = ABORT_PRESSURE (system critically low on memory or high pressure, abort)
#   1 = Execution error / syntax / file error

set -euo pipefail

MEMINFO_PATH="/proc/meminfo"
PSI_PATH="/proc/pressure/memory"

if [ ! -r "$MEMINFO_PATH" ]; then
    MEMINFO_PATH="/dev/null"
fi

if [ ! -r "$PSI_PATH" ]; then
    PSI_PATH="/dev/null"
fi

rc=0
awk '
BEGIN {
    mem_avail = 4096
    swap_total = 2048
    swap_free = 1024
    balloon = 0.0
    psi_some = 0.0
    psi_full = 0.0
}
NR==FNR {
    if ($1 == "MemAvailable:") mem_avail = $2 / 1024
    if ($1 == "SwapTotal:") swap_total = $2 / 1024
    if ($1 == "SwapFree:") swap_free = $2 / 1024
    if ($1 == "Balloon:") balloon = $2 / 1024
    next
}
{
    if ($1 == "some") {
        for(i=1; i<=NF; i++) {
            if ($i ~ /^avg10=/) {
                split($i, a, "=")
                psi_some = a[2]
            }
        }
    }
    if ($1 == "full") {
        for(i=1; i<=NF; i++) {
            if ($i ~ /^avg10=/) {
                split($i, a, "=")
                psi_full = a[2]
            }
        }
    }
}
END {
    swap_used = swap_total - swap_free
    swap_pct = (swap_total > 0) ? (swap_used / swap_total * 100) : 0

    # Abort thresholds (ABORT_PRESSURE) -> exit 3
    if (mem_avail < 150 || psi_some >= 40.0 || psi_full >= 20.0 || swap_pct >= 85.0) {
        print "[ABORT_PRESSURE] MemAvailable=" mem_avail "MiB, PSI_some=" psi_some "%, Swap=" swap_pct "%" > "/dev/stderr"
        exit 3
    }

    # Throttle thresholds (THROTTLE_WAIT) -> exit 2
    if (mem_avail < 300 || psi_some >= 15.0 || psi_full >= 5.0 || swap_pct >= 70.0) {
        print "[THROTTLE_WAIT] MemAvailable=" mem_avail "MiB, PSI_some=" psi_some "%, Swap=" swap_pct "%" > "/dev/stderr"
        exit 2
    }

    # Serial or Parallel decision -> exit 0
    if (mem_avail < 600 || balloon > 4096 || psi_some >= 3.0) {
        print "[SERIAL_ONLY] MemAvailable=" mem_avail "MiB, Balloon=" balloon "MiB, PSI_some=" psi_some "%" > "/dev/stderr"
        exit 0
    }

    print "[ALLOW_PARALLEL] MemAvailable=" mem_avail "MiB, PSI_some=" psi_some "%" > "/dev/stderr"
    exit 0
}
' "$MEMINFO_PATH" "$PSI_PATH" || rc=$?

exit "$rc"
