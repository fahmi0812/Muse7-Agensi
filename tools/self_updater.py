"""Self-Updater Module for Muse7-Agency: git fast-forward updates, workspace skill sync, and rollback."""
from datetime import datetime
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.dead_ends import DeadEndTracker
from core.taint_guard import TaintGuard
from tools.home_wiring import install_command_shim, sync_workspace_skills, wire_home_files


def build_adaptation_packet(
    muse7_home: Path,
    data_dir: Path,
    stage: str,
    error_summary: str,
    command_results: Optional[List[Dict[str, Any]]] = None,
    git_info: Optional[Dict[str, Any]] = None,
    prev_commit: Optional[str] = None,
    target_commit: Optional[str] = None,
    max_attempts: int = 3,
) -> Dict[str, Any]:
    """Build and store a structured adaptation packet with taint scrubbing and dead-end tracking."""
    guard = TaintGuard()
    scrubbed_summary = guard.scrub_secrets(error_summary)

    tracker = DeadEndTracker(data_dir, threshold=max_attempts)
    task_key = f"self_update:{target_commit or stage}"
    tracker.record_failure(task_key, scrubbed_summary, permanent=False)
    attempt_count, _ = tracker.count_failures(task_key)
    should_pivot, pivot_reason = tracker.should_pivot(task_key)

    failed_checks_text = ""
    if command_results:
        raw_checks = json.dumps(command_results, indent=2)
        failed_checks_text = guard.scrub_secrets(raw_checks)
        if len(failed_checks_text) > 2000:
            failed_checks_text = failed_checks_text[-2000:]

    env_info = {
        "python_version": sys.version,
        "platform": sys.platform,
        "cwd": str(Path.cwd()),
    }

    invariant_rules = [
        "100% Python 3.12+ stdlib + SQLite + POSIX Bash (0 mandatory external pip deps)",
        "Explicit typing imports without __future__ annotations",
        "Zero restricted substrings across tools/ and cli/",
        "cli/__init__.py must remain 0644 (non-executable)",
    ]

    recommended_actions = [
        "Review last_adaptation_packet.json and dead_ends.jsonl",
        "Run `python3 cli/muse7_ctl.py doctor --fix --json`",
        "Execute rollback if repeated adaptation failures occur: `python3 cli/muse7_ctl.py update --rollback`",
    ]

    packet = {
        "packet_version": "1.0",
        "stage": stage,
        "prev_commit": prev_commit,
        "target_commit": target_commit,
        "error_summary": scrubbed_summary,
        "git_status": git_info or {},
        "failed_checks": failed_checks_text,
        "environment": env_info,
        "attempt_count": attempt_count,
        "max_attempts": max_attempts,
        "pivot_to_rollback": should_pivot,
        "pivot_reason": pivot_reason,
        "invariant_rules": invariant_rules,
        "recommended_actions": recommended_actions,
        "timestamp": datetime.now().isoformat(),
    }

    data_dir_path = Path(data_dir)
    data_dir_path.mkdir(parents=True, exist_ok=True)
    packet_path = data_dir_path / "last_adaptation_packet.json"
    try:
        packet_path.write_text(json.dumps(packet, indent=2), encoding="utf-8")
    except Exception as exc:
        logging.getLogger(__name__).debug("Failed writing adaptation packet %s: %s", packet_path, exc)

    return packet


def _run_git_cmd(args: List[str], cwd: Path, timeout: int = 30) -> Tuple[int, str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        res = subprocess.run(
            ["git"] + args,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            env=env,
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", "Git command timed out"
    except Exception as e:
        return 1, "", str(e)


def _refresh_permissions(muse7_home: Path) -> None:
    for root, _, files in os.walk(muse7_home):
        root_path = Path(root)
        if ".git" in root_path.parts:
            continue
        for f in files:
            f_path = root_path / f
            rel = f_path.relative_to(muse7_home)
            parts = rel.parts
            is_exec = False
            if parts and parts[0] == "cli" and f == "__init__.py":
                is_exec = False
            elif (parts and parts[0] in ("hooks", "scripts")) or (
                parts and parts[0] == "cli" and f.endswith(".py")
            ):
                is_exec = True

            try:
                mode = f_path.stat().st_mode
                if is_exec:
                    os.chmod(f_path, mode | 0o111)
                elif parts and parts[0] == "cli" and f == "__init__.py":
                    os.chmod(f_path, mode & ~0o111)
            except Exception as exc:
                logging.getLogger(__name__).debug("Failed chmod on %s: %s", f_path, exc)


def _sync_skills_if_present(resolved_muse: Path, resolved_home: Path, resolved_data: Path) -> Dict[str, Any]:
    repo_skills_dir = resolved_muse / "custom-skills"
    if not repo_skills_dir.is_dir():
        return {}
    workspace_skills_dir = Path(
        os.environ.get("MUSE7_WORKSPACE_SKILLS_DIR", resolved_home / "workspace" / "custom-skills")
    )
    manifest_path = resolved_data / "workspace_skills_manifest.json"
    return sync_workspace_skills(
        repo_skills_dir=repo_skills_dir,
        workspace_skills_dir=workspace_skills_dir,
        manifest_path=manifest_path,
        dry_run=False,
    )


def run_self_update(
    muse7_home: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    home_dir: Optional[Path] = None,
    remote: str = "origin",
    branch: str = "main",
    check_only: bool = False,
    dry_run: bool = False,
    no_wire: bool = False,
    no_tests: bool = False,
    install_shim: bool = True,
) -> Dict[str, Any]:
    """Execute the complete git fast-forward self-update workflow for Muse7-Agency."""
    resolved_muse = (
        Path(muse7_home).resolve()
        if muse7_home
        else Path(os.environ.get("MUSE7_HOME", Path(__file__).resolve().parent.parent)).resolve()
    )
    resolved_home = Path(home_dir).resolve() if home_dir else Path.home().resolve()
    resolved_data = (
        Path(data_dir).resolve()
        if data_dir
        else Path(os.environ.get("MUSE7_DATA_DIR", resolved_home / ".muse7")).resolve()
    )
    resolved_data.mkdir(parents=True, exist_ok=True)

    if remote.startswith("-") or branch.startswith("-"):
        return {
            "status": "ERROR",
            "exit_code": 1,
            "error": "Invalid remote or branch name starting with dash",
        }

    code, stdout, stderr = _run_git_cmd(["rev-parse", "--is-inside-work-tree"], resolved_muse)
    if code != 0 or stdout != "true":
        return {
            "status": "ERROR",
            "exit_code": 1,
            "error": f"Not a valid git repository at {resolved_muse}: {stderr}",
        }

    code, prev_commit, _ = _run_git_cmd(["rev-parse", "HEAD"], resolved_muse)
    if code != 0:
        prev_commit = "unknown"

    code, status_out, _ = _run_git_cmd(["status", "--porcelain"], resolved_muse)
    dirty = bool(status_out.strip())

    code, _, fetch_err = _run_git_cmd(["fetch", "--quiet", remote, branch], resolved_muse, timeout=45)
    if code != 0:
        packet = build_adaptation_packet(
            resolved_muse,
            resolved_data,
            "git_fetch",
            f"Git fetch failed: {fetch_err}",
            prev_commit=prev_commit,
            target_commit=branch,
        )
        return {
            "status": "NEEDS_ADAPTATION",
            "exit_code": 4,
            "error": f"Git fetch failed: {fetch_err}",
            "adaptation_packet": packet,
        }

    code, remote_commit, _ = _run_git_cmd(["rev-parse", f"{remote}/{branch}"], resolved_muse)
    if code != 0:
        remote_commit = branch

    if check_only:
        up_to_date = prev_commit == remote_commit
        return {
            "status": "UP_TO_DATE" if up_to_date else "UPDATE_AVAILABLE",
            "exit_code": 0,
            "prev_commit": prev_commit,
            "remote_commit": remote_commit,
            "remote": remote,
            "branch": branch,
        }

    stashed = False
    stash_msg = f"muse7update-auto-stash-{datetime.now().strftime('%Y%m%d_%H%M%S')}"

    if prev_commit == remote_commit:
        if dry_run:
            return {
                "status": "DRY_RUN",
                "exit_code": 0,
                "message": "Already up to date. Dry-run previewing wiring and shim.",
                "prev_commit": prev_commit,
                "remote_commit": remote_commit,
            }
        _refresh_permissions(resolved_muse)
        try:
            init_env = dict(os.environ)
            init_env["MUSE7_HOME"] = str(resolved_muse)
            init_env["MUSE7_DATA_DIR"] = str(resolved_data)
            subprocess.run(
                [sys.executable, str(resolved_muse / "cli" / "muse7_ctl.py"), "init", "--json"],
                cwd=str(resolved_muse),
                env=init_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )
        except Exception as exc:
            logging.getLogger(__name__).debug("Post-up-to-date init failed: %s", exc)
        wiring_res = (
            {}
            if no_wire
            else wire_home_files(resolved_home, resolved_muse, resolved_data, dry_run=False, install_shim=False)
        )
        skills_sync_res = {} if no_wire else _sync_skills_if_present(resolved_muse, resolved_home, resolved_data)
        shim_res = {} if not install_shim else install_command_shim(resolved_muse, resolved_home, dry_run=False)
        return {
            "status": "UP_TO_DATE",
            "exit_code": 0,
            "prev_commit": prev_commit,
            "remote_commit": remote_commit,
            "wiring": wiring_res,
            "skills_sync": skills_sync_res,
            "shim": shim_res,
        }

    if dry_run:
        code, diff_out, _ = _run_git_cmd(["diff", "--stat", prev_commit, remote_commit], resolved_muse)
        return {
            "status": "DRY_RUN",
            "exit_code": 0,
            "message": "Update available. Dry-run diff preview.",
            "prev_commit": prev_commit,
            "target_commit": remote_commit,
            "diff_stat": diff_out,
        }

    state_data = {
        "prev_commit": prev_commit,
        "target_commit": remote_commit,
        "remote": remote,
        "branch": branch,
        "stashed": False,
        "timestamp": datetime.now().isoformat(),
    }
    state_path = resolved_data / "last_update_state.json"

    if dirty:
        code, _, stash_err = _run_git_cmd(["stash", "push", "-m", stash_msg], resolved_muse)
        if code != 0:
            packet = build_adaptation_packet(
                resolved_muse,
                resolved_data,
                "git_stash",
                f"Git stash failed: {stash_err}",
                prev_commit=prev_commit,
                target_commit=remote_commit,
            )
            return {
                "status": "NEEDS_ADAPTATION",
                "exit_code": 4,
                "error": f"Git stash failed: {stash_err}",
                "adaptation_packet": packet,
            }
        stashed = True
        state_data["stashed"] = True

    try:
        state_path.write_text(json.dumps(state_data, indent=2), encoding="utf-8")
    except Exception as exc:
        logging.getLogger(__name__).debug("Failed writing update state %s: %s", state_path, exc)

    code, _, pull_err = _run_git_cmd(["pull", "--ff-only", remote, branch], resolved_muse, timeout=45)
    if code != 0:
        if stashed:
            _run_git_cmd(["stash", "pop"], resolved_muse)
        packet = build_adaptation_packet(
            resolved_muse,
            resolved_data,
            "git_pull",
            f"Git pull --ff-only failed: {pull_err}",
            prev_commit=prev_commit,
            target_commit=remote_commit,
        )
        return {
            "status": "NEEDS_ADAPTATION",
            "exit_code": 4,
            "error": f"Git pull --ff-only failed: {pull_err}",
            "adaptation_packet": packet,
        }

    if stashed:
        code, _, pop_err = _run_git_cmd(["stash", "pop"], resolved_muse)
        c_code, c_out, _ = _run_git_cmd(["diff", "--name-only", "--diff-filter=U"], resolved_muse)
        if code != 0 or (c_code == 0 and c_out.strip()):
            packet = build_adaptation_packet(
                resolved_muse,
                resolved_data,
                "git_stash_pop",
                f"Git stash pop conflict: {pop_err or c_out}",
                prev_commit=prev_commit,
                target_commit=remote_commit,
            )
            return {
                "status": "NEEDS_ADAPTATION",
                "exit_code": 4,
                "error": f"Git stash pop conflict: {pop_err or c_out}",
                "adaptation_packet": packet,
            }

    _refresh_permissions(resolved_muse)

    wiring_res = (
        {}
        if no_wire
        else wire_home_files(resolved_home, resolved_muse, resolved_data, dry_run=False, install_shim=False)
    )
    skills_sync_res = {} if no_wire else _sync_skills_if_present(resolved_muse, resolved_home, resolved_data)
    shim_res = {} if not install_shim else install_command_shim(resolved_muse, resolved_home, dry_run=False)

    command_results: List[Dict[str, Any]] = []
    env_update = dict(os.environ)
    env_update["MUSE7_HOME"] = str(resolved_muse)
    env_update["MUSE7_DATA_DIR"] = str(resolved_data)
    env_update["OMP_NUM_THREADS"] = "1"

    checks: List[Tuple[str, List[str]]] = [
        ("init", [sys.executable, str(resolved_muse / "cli" / "muse7_ctl.py"), "init"]),
        ("doctor", [sys.executable, str(resolved_muse / "cli" / "muse7_ctl.py"), "doctor", "--fix", "--json"]),
    ]
    if not no_tests:
        checks.append(
            (
                "tests",
                [
                    sys.executable,
                    "-W",
                    "error::ResourceWarning",
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    str(resolved_muse / "tests"),
                ],
            )
        )

    mem_guard_script = resolved_muse / "hooks" / "mem_pressure_guard.sh"
    if mem_guard_script.is_file():
        checks.append(("mem_guard", ["bash", str(mem_guard_script)]))

    check_failed = False
    for name, cmd in checks:
        check_timeout = 300 if name == "tests" else 120
        try:
            res = subprocess.run(
                cmd,
                cwd=str(resolved_muse),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=check_timeout,
                env=env_update,
            )
            passed = res.returncode == 0
            if name == "mem_guard" and res.returncode in (0, 2):
                passed = True

            command_results.append(
                {
                    "check": name,
                    "command": " ".join(cmd),
                    "exit_code": res.returncode,
                    "passed": passed,
                    "stdout": res.stdout[-500:],
                    "stderr": res.stderr[-500:],
                }
            )
            if not passed:
                check_failed = True
                break
        except Exception as e:
            command_results.append(
                {
                    "check": name,
                    "command": " ".join(cmd),
                    "exit_code": 1,
                    "passed": False,
                    "error": str(e),
                }
            )
            check_failed = True
            break

    if check_failed:
        packet = build_adaptation_packet(
            resolved_muse,
            resolved_data,
            "post_update_checks",
            "Post-update checks or tests failed",
            command_results=command_results,
            prev_commit=prev_commit,
            target_commit=remote_commit,
        )
        return {
            "status": "NEEDS_ADAPTATION",
            "exit_code": 4,
            "error": "Post-update checks failed",
            "command_results": command_results,
            "adaptation_packet": packet,
        }

    return {
        "status": "OK",
        "exit_code": 0,
        "prev_commit": prev_commit,
        "target_commit": remote_commit,
        "wiring": wiring_res,
        "skills_sync": skills_sync_res,
        "shim": shim_res,
        "command_results": command_results,
    }


def rollback_update(
    muse7_home: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    home_dir: Optional[Path] = None,
    target_commit: Optional[str] = None,
    no_wire: bool = False,
    install_shim: bool = True,
) -> Dict[str, Any]:
    """Roll back the update to the previous commit recorded in last_update_state.json or target_commit."""
    resolved_muse = (
        Path(muse7_home).resolve()
        if muse7_home
        else Path(os.environ.get("MUSE7_HOME", Path(__file__).resolve().parent.parent)).resolve()
    )
    resolved_home = Path(home_dir).resolve() if home_dir else Path.home().resolve()
    resolved_data = (
        Path(data_dir).resolve()
        if data_dir
        else Path(os.environ.get("MUSE7_DATA_DIR", resolved_home / ".muse7")).resolve()
    )

    commit_to_rollback = target_commit
    state_path = resolved_data / "last_update_state.json"
    if not commit_to_rollback and state_path.is_file():
        try:
            state_data = json.loads(state_path.read_text(encoding="utf-8"))
            commit_to_rollback = state_data.get("prev_commit")
        except Exception as exc:
            logging.getLogger(__name__).debug("Failed reading rollback state %s: %s", state_path, exc)

    if not commit_to_rollback:
        return {
            "status": "ERROR",
            "exit_code": 1,
            "error": "No rollback target commit found in last_update_state.json or arguments",
        }

    code, c_out, _ = _run_git_cmd(["diff", "--name-only", "--diff-filter=U"], resolved_muse)
    if code == 0 and c_out.strip():
        _run_git_cmd(["reset", "--merge"], resolved_muse)

    code, status_out, _ = _run_git_cmd(["status", "--porcelain"], resolved_muse)
    stashed = False
    if status_out.strip():
        _run_git_cmd(
            ["stash", "push", "-m", f"muse7update-pre-rollback-{datetime.now().strftime('%Y%m%d_%H%M%S')}"],
            resolved_muse,
        )
        stashed = True

    code, _, err = _run_git_cmd(["reset", "--keep", commit_to_rollback], resolved_muse)
    if code != 0:
        return {
            "status": "ERROR",
            "exit_code": 1,
            "error": f"Git reset --keep failed: {err}",
        }

    _refresh_permissions(resolved_muse)

    wiring_res = (
        {}
        if no_wire
        else wire_home_files(resolved_home, resolved_muse, resolved_data, dry_run=False, install_shim=install_shim)
    )
    skills_sync_res = {} if no_wire else _sync_skills_if_present(resolved_muse, resolved_home, resolved_data)
    shim_res = {} if not install_shim else install_command_shim(resolved_muse, resolved_home, dry_run=False)

    env_update = dict(os.environ)
    env_update["MUSE7_HOME"] = str(resolved_muse)
    env_update["MUSE7_DATA_DIR"] = str(resolved_data)

    checks_list = [
        subprocess.run(
            [sys.executable, str(resolved_muse / "cli" / "muse7_ctl.py"), "init"],
            cwd=str(resolved_muse),
            env=env_update,
            capture_output=True,
        ),
        subprocess.run(
            [sys.executable, str(resolved_muse / "cli" / "muse7_ctl.py"), "doctor", "--fix", "--json"],
            cwd=str(resolved_muse),
            env=env_update,
            capture_output=True,
        ),
    ]
    rollback_status = "ROLLED_BACK"
    for r in checks_list:
        if r.returncode != 0:
            rollback_status = "ERROR"

    return {
        "status": rollback_status,
        "exit_code": 0 if rollback_status == "ROLLED_BACK" else 1,
        "target_commit": commit_to_rollback,
        "stashed_changes": stashed,
        "wiring": wiring_res,
        "skills_sync": skills_sync_res,
        "shim": shim_res,
    }
