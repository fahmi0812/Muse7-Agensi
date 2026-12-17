"""Resource Reaper for Muse7-Agency: lock-aware disk tmp cleanup and starttime-verified PGID reaping."""
import errno
import fcntl
import gc
import json
import logging
import os
import signal
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple


def read_proc_start_ticks(pid: int) -> Optional[int]:
    """Read Linux /proc/<pid>/stat field 22 (starttime in clock ticks), or None if unavailable."""
    if pid <= 0:
        return None
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace") as f:
            stat_text = f.read()
        rparen = stat_text.rfind(")")
        if rparen == -1:
            return None
        fields = stat_text[rparen + 2 :].split()
        if len(fields) <= 19:
            return None
        return int(fields[19])
    except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, OSError):
        return None


class ResourceReaper:
    """Sole owner of $MUSE7_DATA_DIR/tmp cleanup and active PGID tracking."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.tmp_dir = self.data_dir / "tmp"
        self.state_path = self.data_dir / "reaper_state.json"
        self.active_workers_path = self.data_dir / "active_workers.json"
        self.workers_lock_path = self.data_dir / ".active_workers.lock"
        self.render_lock_path = self.data_dir / "render.lock"
        self._initial_swap_used = self._get_swap_used_mib()
        self._load_state()

    def _get_swap_used_mib(self) -> float:
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                swap_total, swap_free = 0.0, 0.0
                for line in f:
                    if line.startswith("SwapTotal:"):
                        swap_total = float(line.split()[1]) / 1024.0
                    elif line.startswith("SwapFree:"):
                        swap_free = float(line.split()[1]) / 1024.0
                return max(0.0, swap_total - swap_free)
        except Exception:
            return 0.0

    def _load_state(self) -> None:
        if self.state_path.exists():
            try:
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                self._initial_swap_used = float(data.get("initial_swap_used", self._initial_swap_used))
            except Exception as exc:
                logging.getLogger(__name__).debug("Failed to load reaper state %s: %s", self.state_path, exc)

    def _save_state(self) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            data = {"initial_swap_used": self._initial_swap_used}
            self.state_path.write_text(json.dumps(data), encoding="utf-8")
        except Exception as exc:
            logging.getLogger(__name__).debug("Failed to save reaper state %s: %s", self.state_path, exc)

    def _read_active_workers_unlocked(self) -> Dict[str, int]:
        if not self.active_workers_path.exists():
            return {}
        try:
            raw = json.loads(self.active_workers_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): int(v) for k, v in raw.items()}
        except Exception as exc:
            logging.getLogger(__name__).debug("Failed to read active workers %s: %s", self.active_workers_path, exc)
            return {}
        return {}

    def _write_active_workers_unlocked(self, workers: Dict[str, int]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = self.data_dir / f".active_workers.{os.getpid()}.tmp"
        tmp_path.write_text(json.dumps(workers, sort_keys=True), encoding="utf-8")
        os.replace(tmp_path, self.active_workers_path)

    def register_worker(self, pgid: int, start_ticks: int) -> None:
        """Atomically register an active worker PGID with its Linux /proc starttime."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with open(self.workers_lock_path, "a+", encoding="utf-8") as lock_f:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
            try:
                workers = self._read_active_workers_unlocked()
                workers[str(pgid)] = int(start_ticks)
                self._write_active_workers_unlocked(workers)
            finally:
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)

    def unregister_worker(self, pgid: int) -> None:
        """Atomically remove a worker PGID from active_workers.json."""
        if not self.active_workers_path.exists() and not self.workers_lock_path.exists():
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with open(self.workers_lock_path, "a+", encoding="utf-8") as lock_f:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
            try:
                workers = self._read_active_workers_unlocked()
                if str(pgid) in workers:
                    workers.pop(str(pgid), None)
                    self._write_active_workers_unlocked(workers)
            finally:
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)

    def get_registered_workers(self) -> Dict[str, int]:
        """Return snapshot of registered active workers."""
        if not self.active_workers_path.exists():
            return {}
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with open(self.workers_lock_path, "a+", encoding="utf-8") as lock_f:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_SH)
            try:
                return self._read_active_workers_unlocked()
            finally:
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)

    def is_render_lock_held(self) -> bool:
        """Return True if render.lock is currently held exclusively by an active render."""
        if not self.render_lock_path.exists():
            return False
        try:
            with open(self.render_lock_path, "r+", encoding="utf-8") as lock_f:
                try:
                    fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                        return True
                    raise
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
                return False
        except FileNotFoundError:
            return False
        except OSError:
            return False

    def reap_tmp(self, max_age_seconds: int = 7200) -> int:
        """Delete files in $MUSE7_DATA_DIR/tmp older than max_age_seconds unless render.lock is held."""
        if self.is_render_lock_held():
            return 0
        removed_count = 0
        now = time.time()
        if self.tmp_dir.exists():
            for p in self.tmp_dir.glob("**/*"):
                if p.is_file():
                    try:
                        if (now - p.stat().st_mtime) > max_age_seconds:
                            p.unlink()
                            removed_count += 1
                    except Exception as exc:
                        logging.getLogger(__name__).debug("Failed to reap tmp file %s: %s", p, exc)
        return removed_count

    def reap_children(self, active_pids: Optional[List[int]] = None) -> int:
        reaped = 0
        try:
            while True:
                pid, _ = os.waitpid(-1, os.WNOHANG)
                if pid <= 0:
                    break
                reaped += 1
        except Exception as exc:
            logging.getLogger(__name__).debug("waitpid loop ended: %s", exc)

        registered = self.get_registered_workers()
        if active_pids:
            for pid in active_pids:
                key = str(pid)
                if key in registered:
                    expected_ticks = registered[key]
                    actual_ticks = read_proc_start_ticks(pid)
                    if expected_ticks > 0 and actual_ticks != expected_ticks:
                        self.unregister_worker(pid)
                        continue
                try:
                    os.killpg(pid, signal.SIGTERM)
                    time.sleep(0.05)
                    os.killpg(pid, signal.SIGKILL)
                    reaped += 1
                except ProcessLookupError as exc:
                    logging.getLogger(__name__).debug("Process group %s already exited: %s", pid, exc)
                except Exception:
                    try:
                        os.kill(pid, signal.SIGTERM)
                        time.sleep(0.05)
                        os.kill(pid, signal.SIGKILL)
                        reaped += 1
                    except Exception as exc:
                        logging.getLogger(__name__).debug("Fallback kill(%s) failed: %s", pid, exc)
                if key in registered:
                    self.unregister_worker(pid)
        return reaped

    def reap(
        self,
        active_pids: Optional[List[int]] = None,
        max_age_seconds: int = 7200,
    ) -> Tuple[int, int, float, float]:
        orphans = self.reap_children(active_pids)
        tmp_cleaned = self.reap_tmp(max_age_seconds)
        gc.collect()
        current_swap = self._get_swap_used_mib()
        swap_delta = current_swap - self._initial_swap_used
        cumulative_swap = max(0.0, swap_delta)
        self._save_state()
        return orphans, tmp_cleaned, swap_delta, cumulative_swap
