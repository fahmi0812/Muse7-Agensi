"""Resource Governor for Muse7-Agency: /proc/meminfo, PSI, PGID RSS, and render profile selection."""
import os
import resource
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple


@dataclass
class GovDecision:
    action: str  # ALLOW_PARALLEL, SERIAL_ONLY, THROTTLE_WAIT, ABORT_PRESSURE
    concurrency: int
    reason: str
    mem_available_mib: float
    psi_some_avg10: float
    swap_usage_pct: float
    self_rss_mib: float


class ResourceGovernor:
    """Memory pressure, PSI, and process-group RSS governor."""

    def __init__(self, limits: Optional[Dict[str, Any]] = None):
        self.limits: Dict[str, Any] = dict(
            limits
            if limits is not None
            else {
                "mem_abort_mib": 150,
                "mem_throttle_mib": 300,
                "mem_serial_mib": 600,
                "balloon_caution_mib": 4096,
                "psi_some_abort": 40.0,
                "psi_some_throttle": 15.0,
                "psi_some_serial": 3.0,
                "swap_abort_pct": 85.0,
                "max_parallel_workers": 3,
                "mem_render_720p_mib": 430,
            }
        )

    def get_self_rss_mib(self) -> float:
        """Return current resident set size in MiB, preferring /proc VmRSS over fork-inherited ru_maxrss."""
        try:
            with open(f"/proc/{os.getpid()}/status", "r", encoding="utf-8", errors="replace") as sf:
                for line in sf:
                    if line.startswith("VmRSS:"):
                        parts = line.split()
                        if len(parts) >= 2:
                            return float(parts[1]) / 1024.0
                        break
        except OSError:
            return self._fallback_getrusage_rss_mib()
        return self._fallback_getrusage_rss_mib()

    def _fallback_getrusage_rss_mib(self) -> float:
        try:
            usage = resource.getrusage(resource.RUSAGE_SELF)
            rss_kb = usage.ru_maxrss
            if os.uname().sysname == "Darwin":
                return rss_kb / (1024.0 * 1024.0)
            return rss_kb / 1024.0
        except Exception:
            return 0.0

    def get_process_group_rss_mib(self, pgid: int) -> float:
        """Sum resident memory (MiB) across all live processes belonging to process group pgid."""
        if pgid <= 0:
            return 0.0
        try:
            page_size = os.sysconf("SC_PAGESIZE")
        except (ValueError, OSError):
            page_size = 4096
        page_mib = page_size / (1024.0 * 1024.0)
        total_mib = 0.0

        try:
            with os.scandir("/proc") as entries:
                for entry in entries:
                    if not entry.name.isdigit():
                        continue
                    pid_path = entry.path
                    try:
                        with open(os.path.join(pid_path, "stat"), "r", encoding="utf-8", errors="replace") as sf:
                            stat_text = sf.read()
                        rparen = stat_text.rfind(")")
                        if rparen == -1:
                            continue
                        fields = stat_text[rparen + 2 :].split()
                        if len(fields) < 3 or int(fields[2]) != pgid:
                            continue
                        with open(os.path.join(pid_path, "statm"), "r", encoding="utf-8", errors="replace") as mf:
                            statm_parts = mf.read().split()
                        if len(statm_parts) < 2:
                            continue
                        resident_pages = int(statm_parts[1])
                        total_mib += resident_pages * page_mib
                    except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, OSError):
                        continue
        except (FileNotFoundError, PermissionError, OSError):
            return 0.0

        return total_mib

    def parse_meminfo(self) -> Dict[str, float]:
        info: Dict[str, float] = {}
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    parts = line.split(":")
                    if len(parts) == 2:
                        key = parts[0].strip()
                        val_str = parts[1].strip().split()[0]
                        info[key] = float(val_str) / 1024.0
        except Exception:
            info["MemAvailable"] = 4096.0
            info["MemTotal"] = 8192.0
            info["SwapTotal"] = 2048.0
            info["SwapFree"] = 1024.0
        return info

    def parse_psi_memory(self) -> float:
        try:
            with open("/proc/pressure/memory", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("some"):
                        for p in line.split():
                            if p.startswith("avg10="):
                                return float(p.split("=")[1])
        except Exception:
            return 0.0
        return 0.0

    def evaluate(self) -> GovDecision:
        mem = self.parse_meminfo()
        avail = mem.get("MemAvailable", 4096.0)
        swap_total = mem.get("SwapTotal", 2048.0)
        swap_free = mem.get("SwapFree", 1024.0)
        swap_used = max(0.0, swap_total - swap_free)
        swap_pct = (swap_used / swap_total * 100.0) if swap_total > 0 else 0.0
        balloon = mem.get("Balloon", 0.0)

        psi = self.parse_psi_memory()
        self_rss = self.get_self_rss_mib()

        if (
            avail < self.limits["mem_abort_mib"]
            or psi >= self.limits["psi_some_abort"]
            or swap_pct >= self.limits["swap_abort_pct"]
        ):
            return GovDecision(
                action="ABORT_PRESSURE",
                concurrency=0,
                reason=f"Critical memory pressure: MemAvailable={avail:.1f}MiB, PSI={psi:.2f}%, SwapUsage={swap_pct:.1f}%",
                mem_available_mib=avail,
                psi_some_avg10=psi,
                swap_usage_pct=swap_pct,
                self_rss_mib=self_rss,
            )

        if avail < self.limits["mem_throttle_mib"] or psi >= self.limits["psi_some_throttle"]:
            return GovDecision(
                action="THROTTLE_WAIT",
                concurrency=1,
                reason=f"High memory pressure: MemAvailable={avail:.1f}MiB, PSI={psi:.2f}%",
                mem_available_mib=avail,
                psi_some_avg10=psi,
                swap_usage_pct=swap_pct,
                self_rss_mib=self_rss,
            )

        if (
            avail < self.limits["mem_serial_mib"]
            or balloon > self.limits["balloon_caution_mib"]
            or psi >= self.limits["psi_some_serial"]
        ):
            return GovDecision(
                action="SERIAL_ONLY",
                concurrency=1,
                reason=f"Moderate pressure / Balloon active ({balloon:.0f}MiB): MemAvailable={avail:.1f}MiB",
                mem_available_mib=avail,
                psi_some_avg10=psi,
                swap_usage_pct=swap_pct,
                self_rss_mib=self_rss,
            )

        return GovDecision(
            action="ALLOW_PARALLEL",
            concurrency=self.limits["max_parallel_workers"],
            reason=f"Healthy memory state: MemAvailable={avail:.1f}MiB, PSI={psi:.2f}%",
            mem_available_mib=avail,
            psi_some_avg10=psi,
            swap_usage_pct=swap_pct,
            self_rss_mib=self_rss,
        )

    def select_render_profile(
        self,
        aspect_ratio: str,
        force_720p: bool = False,
        mem_render_720p_mib: float = 430.0,
    ) -> Tuple[int, int, int, bool]:
        """Select (width, height, ffmpeg_threads, stepped_down) based on memory pressure."""
        decision = self.evaluate()
        stepped_down = bool(force_720p or decision.mem_available_mib < mem_render_720p_mib)
        if aspect_ratio == "16:9":
            width, height = (1280, 720) if stepped_down else (1920, 1080)
        else:
            width, height = (720, 1280) if stepped_down else (1080, 1920)
        ffmpeg_threads = 1 if (stepped_down or decision.action != "ALLOW_PARALLEL") else 2
        return width, height, ffmpeg_threads, stepped_down
