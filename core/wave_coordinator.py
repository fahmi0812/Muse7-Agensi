"""Wave Coordinator for Muse7-Agency: process-group isolated execution with disk logs and PGID RSS guard."""
import logging
import os
import shutil
import signal
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from core.resource_governor import ResourceGovernor
from core.resource_reaper import ResourceReaper, read_proc_start_ticks
from core.taint_guard import TaintGuard

_TAIL_MAX_BYTES = 262144


@dataclass
class WaveTask:
    command: List[str]
    timeout_sec: float = 60.0


@dataclass
class WaveResult:
    command: List[str]
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: float = 0.0
    peak_rss_mib: float = 0.0


def _kill_process_group(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        return
    time.sleep(0.3)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError) as exc:
        logging.getLogger(__name__).debug("SIGKILL pgid %s ignored: %s", pgid, exc)


def _read_tail_str(path: Path, max_bytes: int) -> str:
    if not path.exists():
        return ""
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
                raw = b"[TRUNCATED_HEAD]\n" + f.read(max_bytes)
            else:
                raw = f.read()
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return ""


class WaveCoordinator:
    """Process-group isolated worker runner enforcing governor RSS/PSI budgets and persistent TMPDIR."""

    def __init__(
        self,
        data_dir: Path,
        governor: ResourceGovernor,
        reaper: ResourceReaper,
        taint_guard: TaintGuard,
        nice_level: int = 10,
        throttle_sleep_s: float = 1.0,
        max_output_bytes: int = _TAIL_MAX_BYTES,
        workspace_dir: Optional[Path] = None,
        rss_budget_mib: Optional[float] = None,
    ):
        self.data_dir = Path(data_dir)
        self.governor = governor
        self.reaper = reaper
        self.taint_guard = taint_guard
        self.nice_level = nice_level
        self.throttle_sleep_s = throttle_sleep_s
        self.max_output_bytes = min(int(max_output_bytes), _TAIL_MAX_BYTES)
        self.workspace_dir = Path(workspace_dir) if workspace_dir is not None else self.data_dir.parent
        self.rss_budget_mib = (
            float(rss_budget_mib)
            if rss_budget_mib is not None
            else float(self.governor.limits.get("rss_budget_mib", 235.0))
        )

    def run_worker(self, cmd: List[str], timeout_sec: float = 60.0, use_bwrap: bool = False) -> WaveResult:
        decision = self.governor.evaluate()
        retries = 0
        while decision.action == "THROTTLE_WAIT" and retries < 2:
            time.sleep(self.throttle_sleep_s)
            decision = self.governor.evaluate()
            retries += 1

        if decision.action == "ABORT_PRESSURE":
            return WaveResult(
                command=cmd,
                exit_code=-3,
                stdout="",
                stderr=f"Wave aborted due to pressure: {decision.reason}",
                duration_ms=0.0,
                peak_rss_mib=0.0,
            )

        final_cmd = list(cmd)
        try:
            if use_bwrap:
                final_cmd = self.taint_guard.wrap_with_bwrap(
                    cmd, self.workspace_dir, self.data_dir, use_bwrap=True
                )
        except Exception as e:
            return WaveResult(
                command=cmd,
                exit_code=-4,
                stdout="",
                stderr=f"bwrap sandbox setup failed: {e}",
                duration_ms=0.0,
                peak_rss_mib=0.0,
            )

        tmp_dir = self.data_dir / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        env["OMP_NUM_THREADS"] = "1"
        env["OPENBLAS_NUM_THREADS"] = "1"
        env["MKL_NUM_THREADS"] = "1"
        env["NUMEXPR_NUM_THREADS"] = "1"
        env["MUSE7_DATA_DIR"] = str(self.data_dir)
        env["TMPDIR"] = str(tmp_dir)

        nice_bin = shutil.which("nice")
        if nice_bin:
            launch_cmd = [nice_bin, "-n", str(self.nice_level), *final_cmd]
        else:
            launch_cmd = final_cmd

        uid = uuid.uuid4().hex
        out_path = tmp_dir / f"wave_{uid}.out"
        err_path = tmp_dir / f"wave_{uid}.err"

        start_time = time.perf_counter()
        proc: Optional[subprocess.Popen] = None
        registered_pgid: Optional[int] = None
        peak_rss = 0.0
        timed_out = False
        aborted_reason: Optional[str] = None
        rc = -1

        try:
            with open(out_path, "wb") as out_f, open(err_path, "wb") as err_f:
                proc = subprocess.Popen(
                    launch_cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=out_f,
                    stderr=err_f,
                    env=env,
                    start_new_session=True,
                )

            registered_pgid = proc.pid
            start_ticks = read_proc_start_ticks(proc.pid) or 0
            self.reaper.register_worker(registered_pgid, start_ticks)

            deadline = start_time + timeout_sec
            while True:
                pgid_rss = self.governor.get_process_group_rss_mib(proc.pid)
                if pgid_rss > peak_rss:
                    peak_rss = pgid_rss

                if peak_rss > self.rss_budget_mib:
                    aborted_reason = (
                        f"Worker PGID {proc.pid} RSS {peak_rss:.1f} MiB exceeded budget {self.rss_budget_mib:.1f} MiB"
                    )
                    _kill_process_group(proc.pid)
                    break

                gov_now = self.governor.evaluate()
                if gov_now.action == "ABORT_PRESSURE":
                    aborted_reason = f"Wave aborted mid-flight due to pressure: {gov_now.reason}"
                    _kill_process_group(proc.pid)
                    break

                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    timed_out = True
                    _kill_process_group(proc.pid)
                    break

                try:
                    rc = proc.wait(timeout=min(0.5, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue

            if timed_out or aborted_reason is not None:
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired as exc:
                    logging.getLogger(__name__).debug("Timed out waiting for killed worker %s: %s", proc.pid, exc)

            duration_ms = (time.perf_counter() - start_time) * 1000.0
            stdout_str = _read_tail_str(out_path, self.max_output_bytes)
            stderr_str = _read_tail_str(err_path, self.max_output_bytes)

            if aborted_reason is not None:
                stderr_str = f"{stderr_str}\n{aborted_reason}".strip() if stderr_str else aborted_reason
                return WaveResult(
                    command=cmd,
                    exit_code=-3,
                    stdout=stdout_str,
                    stderr=stderr_str,
                    duration_ms=duration_ms,
                    peak_rss_mib=peak_rss,
                )

            if timed_out:
                if not stderr_str:
                    stderr_str = "Worker timed out"
                return WaveResult(
                    command=cmd,
                    exit_code=-999,
                    stdout=stdout_str,
                    stderr=stderr_str,
                    duration_ms=duration_ms,
                    peak_rss_mib=peak_rss,
                )

            return WaveResult(
                command=cmd,
                exit_code=rc,
                stdout=stdout_str,
                stderr=stderr_str,
                duration_ms=duration_ms,
                peak_rss_mib=peak_rss,
            )
        except Exception as e:
            duration_ms = (time.perf_counter() - start_time) * 1000.0
            return WaveResult(
                command=cmd,
                exit_code=-1,
                stdout="",
                stderr=str(e),
                duration_ms=duration_ms,
                peak_rss_mib=peak_rss,
            )
        finally:
            if proc is not None and proc.poll() is None:
                _kill_process_group(proc.pid)
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired as exc:
                    logging.getLogger(__name__).debug("Cleanup wait timed out for worker %s: %s", proc.pid, exc)
            if registered_pgid is not None:
                self.reaper.unregister_worker(registered_pgid)
            for tmp_log in (out_path, err_path):
                try:
                    if tmp_log.exists():
                        tmp_log.unlink()
                except OSError as exc:
                    logging.getLogger(__name__).debug("Failed to unlink worker log %s: %s", tmp_log, exc)

    def run_wave(self, tasks: List[WaveTask], use_bwrap: bool = False) -> List[WaveResult]:
        results: List[WaveResult] = []
        for task in tasks:
            results.append(self.run_worker(task.command, timeout_sec=task.timeout_sec, use_bwrap=use_bwrap))
        return results
