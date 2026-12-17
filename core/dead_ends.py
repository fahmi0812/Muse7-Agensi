"""Dead-End Tracker for Muse7-Agency: flock-synchronized log with normalized error signatures."""
import fcntl
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.taint_guard import TaintGuard

_ISO_TS_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:z|[+-]\d{2}:?\d{2})?\b",
    re.IGNORECASE,
)
_EPOCH_TS_RE = re.compile(r"\b1\d{9,12}(?:\.\d+)?\b")
_PID_RE = re.compile(r"\bpid\s*[=:]\s*\d+\b", re.IGNORECASE)
_PROC_PID_RE = re.compile(r"/proc/\d+")
_HEX_ADDR_RE = re.compile(r"\b0x[0-9a-f]+\b", re.IGNORECASE)
_WAVE_LOG_RE = re.compile(r"wave_[0-9a-f]+\.(?:out|err)", re.IGNORECASE)
_EPISODE_PATH_RE = re.compile(r"episodes/[a-z0-9_-]+", re.IGNORECASE)
_TMP_PATH_RE = re.compile(r"/tmp/[^\s'\"]+")


def normalize_error_signature(err: str) -> str:
    """Normalize transient PIDs, timestamps, hex addresses, and temp/episode paths."""
    sig = err.strip().lower()
    sig = _ISO_TS_RE.sub("<ts>", sig)
    sig = _EPOCH_TS_RE.sub("<epoch>", sig)
    sig = _PID_RE.sub("pid=<pid>", sig)
    sig = _PROC_PID_RE.sub("/proc/<pid>", sig)
    sig = _HEX_ADDR_RE.sub("<hex>", sig)
    sig = _WAVE_LOG_RE.sub("wave_<id>.log", sig)
    sig = _EPISODE_PATH_RE.sub("episodes/<episode>", sig)
    sig = _TMP_PATH_RE.sub("/tmp/<tmp>", sig)
    sig = re.sub(r"\s+", " ", sig).strip()
    return sig


class DeadEndTracker:
    """Append-only flock-protected failure tracker forcing strategy pivots on loops."""

    def __init__(self, data_dir: Path, threshold: int = 3, ttl_hours: float = 24.0):
        self.data_dir = Path(data_dir)
        self.log_path = self.data_dir / "dead_ends.jsonl"
        self.lock_path = self.data_dir / ".dead_ends.lock"
        self.threshold = threshold
        self.ttl_hours = ttl_hours
        self.taint_guard = TaintGuard()
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def record_failure(self, task_key: str, error_msg: str, permanent: bool = False) -> None:
        scrubbed_msg = self.taint_guard.scrub_secrets(error_msg)
        entry = {
            "task_key": task_key,
            "error_msg": scrubbed_msg,
            "error_sig": normalize_error_signature(scrubbed_msg),
            "permanent": permanent,
            "timestamp": time.time(),
        }
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with open(self.lock_path, "a+", encoding="utf-8") as lock_f:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
            try:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry) + "\n")
            finally:
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)

    def _count_failures_unlocked(self, task_key: str) -> Tuple[int, bool]:
        if not self.log_path.exists() or not self.log_path.is_file():
            return 0, False

        now = time.time()
        cutoff = now - (self.ttl_hours * 3600.0)
        count = 0
        is_perm = False
        task_failures: List[Dict[str, Any]] = []

        try:
            with open(self.log_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        data = json.loads(line)
                    except Exception:
                        continue

                    if data.get("task_key") == task_key:
                        ts = float(data.get("timestamp", 0))
                        perm = bool(data.get("permanent", False))
                        if not perm and ts < cutoff:
                            continue
                        count += 1
                        if perm:
                            is_perm = True
                        task_failures.append(data)
        except Exception:
            return 0, False

        if len(task_failures) >= 2:
            last_sig = normalize_error_signature(str(task_failures[-1].get("error_msg", "")))
            prev_sig = normalize_error_signature(str(task_failures[-2].get("error_msg", "")))
            if last_sig and prev_sig and last_sig == prev_sig:
                is_perm = True

        return count, is_perm

    def count_failures(self, task_key: str) -> Tuple[int, bool]:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with open(self.lock_path, "a+", encoding="utf-8") as lock_f:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_SH)
            try:
                return self._count_failures_unlocked(task_key)
            finally:
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)

    def should_pivot(self, task_key: str) -> Tuple[bool, str]:
        count, is_perm = self.count_failures(task_key)
        if is_perm:
            return True, f"Permanent dead-end flagged for task {task_key}"
        if count >= self.threshold:
            return True, f"Failure threshold reached ({count}/{self.threshold}) for task {task_key}"
        return False, f"Continue task {task_key} ({count} previous failures)"

    def reset_task(self, task_key: Optional[str] = None) -> int:
        """Reset failures for a specific task_key or all tasks. Returns removed count."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with open(self.lock_path, "a+", encoding="utf-8") as lock_f:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
            try:
                if not self.log_path.exists() or not self.log_path.is_file():
                    return 0

                entries: List[str] = []
                removed = 0
                try:
                    with open(self.log_path, "r", encoding="utf-8") as f:
                        for line in f:
                            if not line.strip():
                                continue
                            try:
                                data = json.loads(line)
                            except Exception:
                                continue

                            if task_key is None or data.get("task_key") == task_key:
                                removed += 1
                            else:
                                entries.append(line.strip())
                except Exception:
                    return 0

                with open(self.log_path, "w", encoding="utf-8") as f:
                    for line in entries:
                        f.write(line + "\n")

                return removed
            finally:
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
