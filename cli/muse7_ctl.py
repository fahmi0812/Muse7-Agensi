#!/usr/bin/env python3
"""Muse7-Agency Unified Control CLI (`cli/muse7_ctl.py`)."""
import argparse
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

script_dir = Path(__file__).resolve().parent
muse7_root = script_dir.parent
if str(muse7_root) not in sys.path:
    sys.path.insert(0, str(muse7_root))

from studio.contracts import CLIEnvelope, ExitCode


def _new_trace_id() -> str:
    return f"tr_{uuid.uuid4().hex[:12]}"


def _emit_envelope(envelope: CLIEnvelope, as_json: bool, label: str = "Studio") -> None:
    payload = json.dumps(envelope.to_dict(), indent=2, ensure_ascii=False)
    if as_json:
        print(payload)
    else:
        print(f"=== Muse7-Agency {label} ({envelope.status}) ===")
        print(payload)


def cmd_mem_add(args: argparse.Namespace) -> None:
    from core.config import load_config
    from memory.ledger_fts5 import MemoryStore

    cfg = load_config()
    store = MemoryStore(cfg.db_path)
    eid = store.add_entry(category=args.category, content=args.content, ttl_hours=args.ttl_hours)
    if args.json:
        print(json.dumps({"status": "ADDED", "entry_id": eid}, indent=2))
    else:
        print(f"Memory entry added successfully: {eid}")
    sys.exit(0)


def cmd_mem_search(args: argparse.Namespace) -> None:
    from core.config import load_config
    from memory.ledger_fts5 import MemoryStore

    cfg = load_config()
    store = MemoryStore(cfg.db_path)
    results = store.search(args.query, limit=args.limit)
    if getattr(args, "envelope", False):
        env = CLIEnvelope(
            ok=True,
            status="OK",
            error_code=None,
            trace_id=_new_trace_id(),
            message=f"Found {len(results)} memory entries",
            details={"results": results, "count": len(results)},
        )
        _emit_envelope(env, bool(args.json), label="Memory Search")
    elif args.json:
        print(json.dumps(results, indent=2))
    else:
        print(f"=== Memory Search: '{args.query}' ===")
        for r in results:
            print(f"- [{r.get('category', 'unknown')}] {r.get('entry_id')}: {r.get('content', '')[:100]}")
    sys.exit(0)


def cmd_mem_forget(args: argparse.Namespace) -> None:
    from core.config import load_config
    from memory.ledger_fts5 import MemoryStore

    cfg = load_config()
    store = MemoryStore(cfg.db_path)
    count = store.prune_expired(hard_delete_older_than_hours=args.hard_delete_hours)
    if args.json:
        print(json.dumps({"status": "PRUNED", "pruned_count": count}, indent=2))
    else:
        print(f"Pruned / expired entries processed: {count}")
    sys.exit(0)


def cmd_dead_end_reset(args: argparse.Namespace) -> None:
    from core.config import load_config
    from core.dead_ends import DeadEndTracker

    cfg = load_config()
    tracker = DeadEndTracker(cfg.data_dir)
    removed = tracker.reset_task(args.task_key)
    if args.json:
        print(json.dumps({"status": "RESET", "removed_entries": removed, "task_key": args.task_key}, indent=2))
    else:
        print(f"Dead ends reset. Removed entries: {removed} (task_key={args.task_key})")
    sys.exit(0)


def cmd_wire_home(args: argparse.Namespace) -> None:
    from tools.home_wiring import wire_home_files

    res = wire_home_files(
        home_dir=Path(args.home_dir) if args.home_dir else None,
        muse7_home=Path(args.muse7_home) if args.muse7_home else None,
        data_dir=Path(args.data_dir) if args.data_dir else None,
        dry_run=args.dry_run,
        unwire=args.unwire,
        install_shim=not getattr(args, "no_shim", False),
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"=== Muse7-Agency Home Wiring ({res['status']}) ===")
        print(f"Home Dir: {res['home_dir']}")
        print(f"Muse7 Home: {res['muse7_home']}")
        print(f"Data Dir: {res['data_dir']}")
        print(f"Total Block Bytes: {res['total_block_bytes']} (Within Budget: {res['within_budget']})")
        if res.get("backup_dir"):
            print(f"Backup Dir: {res['backup_dir']}")
        for f in res["files"]:
            err_msg = f" (Error: {f['error']})" if f["error"] else ""
            backed = " [Backed Up]" if f["backed_up"] else ""
            print(f" - {f['name']}: action={f['action']}, bytes={f['block_bytes']}{backed}{err_msg}")
        if "shim" in res:
            print(f"Shim Status: {res['shim']['status']} | Local: {res['shim']['local_shim']}")
    sys.exit(0 if res["status"] != "ERROR" else 1)


def cmd_update(args: argparse.Namespace) -> None:
    from tools.self_updater import rollback_update, run_self_update

    effective_no_wire = bool(args.no_wire) and not bool(getattr(args, "wire_home", False))
    if args.rollback:
        res = rollback_update(
            muse7_home=Path(args.muse7_home) if args.muse7_home else None,
            data_dir=Path(args.data_dir) if args.data_dir else None,
            home_dir=Path(args.home_dir) if args.home_dir else None,
            no_wire=effective_no_wire,
            install_shim=not args.no_shim,
        )
    else:
        res = run_self_update(
            muse7_home=Path(args.muse7_home) if args.muse7_home else None,
            data_dir=Path(args.data_dir) if args.data_dir else None,
            home_dir=Path(args.home_dir) if args.home_dir else None,
            remote=args.remote,
            branch=args.branch,
            check_only=args.check,
            dry_run=args.dry_run,
            no_wire=effective_no_wire,
            no_tests=args.no_tests,
            install_shim=not args.no_shim,
        )

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"=== Muse7-Agency Self-Update ({res['status']}) ===")
        print(json.dumps(res, indent=2))
    sys.exit(res.get("exit_code", 0))


def cmd_init(args: argparse.Namespace) -> None:
    from core.config import load_config
    from memory.ledger_fts5 import MemoryStore
    from registry.capability_registry import CapabilityRegistry
    from registry.skill_router import SkillRouter

    cfg = load_config()
    store = MemoryStore(cfg.db_path)
    store.init_schema()

    router = SkillRouter(cfg.db_path, cfg.synonyms_path)
    router.build_index(cfg.skills_dir, cfg.user_skills_dir, cfg.catalog_path)

    blocked = cfg.autonomy.get("blocked_capabilities", ["media.generate_video"])
    cap_reg = CapabilityRegistry(cfg.db_path)
    cap_reg.probe_all(
        cfg.skills_dir, cfg.connectors_dir, blocked_names=blocked, user_skills_dir=cfg.user_skills_dir
    )

    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "status": "OK",
                    "home": str(cfg.home),
                    "data_dir": str(cfg.data_dir),
                    "skills_dir": str(cfg.skills_dir),
                    "user_skills_dir": str(cfg.user_skills_dir),
                },
                indent=2,
            )
        )
    else:
        print(f"[Muse7-Agency] Initialized successfully. Home: {cfg.home}, DataDir: {cfg.data_dir}")
    sys.exit(0)


def cmd_status(args: argparse.Namespace) -> None:
    from core.config import load_config
    from core.dead_ends import DeadEndTracker
    from core.resource_governor import ResourceGovernor
    from memory.ledger_fts5 import MemoryStore
    from registry.capability_registry import CapabilityRegistry

    cfg = load_config()
    limits = cfg.get_resource_limits()
    gov = ResourceGovernor(limits)
    decision = gov.evaluate()

    cap_reg = CapabilityRegistry(cfg.db_path)
    caps = cap_reg.get_summary()

    store = MemoryStore(cfg.db_path)
    mem_stats = store.get_stats()

    DeadEndTracker(cfg.data_dir)
    dead_count = 0
    if cfg.dead_ends_path.exists() and cfg.dead_ends_path.is_file():
        try:
            with open(cfg.dead_ends_path, "r", encoding="utf-8") as f:
                dead_count = sum(1 for line in f if line.strip())
        except Exception:
            dead_count = 0

    status_data = {
        "self_rss_mib": decision.self_rss_mib,
        "mem_available_mib": decision.mem_available_mib,
        "psi_some_avg10": decision.psi_some_avg10,
        "swap_usage_pct": decision.swap_usage_pct,
        "action": decision.action,
        "concurrency": decision.concurrency,
        "reason": decision.reason,
        "data_dir": str(cfg.data_dir),
        "capabilities": caps,
        "memory_stats": mem_stats,
        "dead_ends_count": dead_count,
    }

    if args.json:
        print(json.dumps(status_data, indent=2))
    else:
        print("=== Muse7-Agency Status ===")
        print(f"Self RSS: {decision.self_rss_mib:.1f} MiB (Target < 40.0)")
        print(f"Mem Available: {decision.mem_available_mib:.1f} MiB")
        print(f"PSI Memory avg10: {decision.psi_some_avg10:.2f}%")
        print(f"Swap Usage: {decision.swap_usage_pct:.1f}%")
        print(f"Governor Decision: {decision.action} (Concurrency: {decision.concurrency})")
        print(f"Capabilities: {len(caps)} probed")
        print(f"Memory Stats: {mem_stats}")
        print(f"Dead Ends Count: {dead_count}")

    if decision.action == "ABORT_PRESSURE":
        sys.exit(3)
    if decision.action == "THROTTLE_WAIT":
        sys.exit(2)
    sys.exit(0)


def cmd_govern(args: argparse.Namespace) -> None:
    from core.config import load_config
    from core.resource_governor import ResourceGovernor

    cfg = load_config()
    gov = ResourceGovernor(cfg.get_resource_limits())
    decision = gov.evaluate()
    print(
        json.dumps(
            {
                "action": decision.action,
                "concurrency": decision.concurrency,
                "reason": decision.reason,
            },
            indent=2,
        )
    )
    if decision.action == "ABORT_PRESSURE":
        sys.exit(3)
    if decision.action == "THROTTLE_WAIT":
        sys.exit(2)
    sys.exit(0)


def cmd_route(args: argparse.Namespace) -> None:
    from core.config import load_config
    from registry.skill_router import SkillRouter

    cfg = load_config()
    router = SkillRouter(cfg.db_path, cfg.synonyms_path)
    results = router.route(
        args.query,
        top_k=args.top,
        include_catalog=not getattr(args, "installed_only", False),
        catalog_only=getattr(args, "catalog_only", False),
    )

    if getattr(args, "envelope", False):
        env = CLIEnvelope(
            ok=True,
            status="OK",
            error_code=None,
            trace_id=_new_trace_id(),
            message=f"Routed {len(results)} skill(s)",
            details={"results": results, "count": len(results)},
        )
        _emit_envelope(env, bool(args.json), label="Route")
    elif args.json:
        print(json.dumps(results, indent=2))
    else:
        print(f"=== Routing Results for: '{args.query}' ===")
        for r in results:
            print(f"- [{r['domain']}] {r['name']} ({r['path']}) [Affinity: {r['affinity_score']:.2f}]")
    sys.exit(0)


def cmd_run_gated(args: argparse.Namespace) -> None:
    from core.config import load_config
    from core.dead_ends import DeadEndTracker
    from core.factgate import (
        FactGate,
        classify_command,
        detect_command_forgery,
        is_trivial_command,
    )
    from core.resource_governor import ResourceGovernor
    from core.resource_reaper import ResourceReaper
    from core.taint_guard import TaintGuard
    from core.wave_coordinator import WaveCoordinator, WaveTask

    cfg = load_config()
    autonomy = cfg.autonomy
    res_limits = cfg.get_resource_limits()

    denied = autonomy.get("denied_commands", ["swapoff", "rm -rf /", "dd if=/dev/zero", "chmod 777 /"])
    protected = autonomy.get("protected_paths", [".env", ".env.*", ".git/hooks", ".ssh/id_"])
    tg = TaintGuard(denied_commands=denied, protected_paths=protected)

    pivot_threshold = autonomy.get("autonomy", {}).get("auto_pivot_after_failures", 3)
    dead_tracker = DeadEndTracker(cfg.data_dir, threshold=pivot_threshold)

    should_piv, piv_msg = dead_tracker.should_pivot(args.task_key)
    if should_piv:
        print(f"[BLOCKED] Dead-end pivot triggered: {piv_msg}", file=sys.stderr)
        sys.exit(4)

    cmd_args = args.cmd_args
    if cmd_args and cmd_args[0] == "--":
        cmd_args = cmd_args[1:]

    if not cmd_args:
        print("[ERROR] No command specified for run-gated", file=sys.stderr)
        sys.exit(1)

    cmd_str = " ".join(cmd_args)
    ok, msg = tg.evaluate_command(cmd_str)
    if not ok:
        print(f"[DENIED] Policy violation: {msg}", file=sys.stderr)
        sys.exit(5)

    cmd_kind = "other"
    fg: Optional[FactGate] = None
    if args.evidence_id:
        forgery_msg = detect_command_forgery(cmd_args)
        if forgery_msg:
            print(f"[DENIED] Forged/masked command rejected: {forgery_msg}", file=sys.stderr)
            sys.exit(5)

        trivial, triv_msg = is_trivial_command(cmd_args)
        if trivial:
            print(f"[DENIED] Trivial command rejected for evidence: {triv_msg}", file=sys.stderr)
            sys.exit(5)

        cmd_kind = classify_command(cmd_args)
        fg = FactGate(cfg.db_path)
        ok_att, att_msg = fg.can_attest(args.evidence_id, cmd_kind)
        if not ok_att:
            print(f"[DENIED] Anti-laundering violation: {att_msg}", file=sys.stderr)
            sys.exit(5)

    gov = ResourceGovernor(res_limits)
    reaper = ResourceReaper(cfg.data_dir)
    coord = WaveCoordinator(cfg.data_dir, gov, reaper, tg, workspace_dir=Path.cwd())

    effective_timeout = float(args.timeout) if args.timeout is not None else float(res_limits.get("worker_timeout_s", 90.0))
    task = WaveTask(command=cmd_args, timeout_sec=effective_timeout)
    results = coord.run_wave([task], use_bwrap=args.bwrap)
    res = results[0]

    scrubbed_out = tg.scrub_secrets(res.stdout)
    scrubbed_err = tg.scrub_secrets(res.stderr)

    if res.exit_code != 0:
        dead_tracker.record_failure(args.task_key, scrubbed_err or f"Exit code {res.exit_code}")

    if scrubbed_out:
        print(scrubbed_out, end="")
    if scrubbed_err:
        print(scrubbed_err, file=sys.stderr, end="")

    if args.evidence_id:
        if fg is None:
            fg = FactGate(cfg.db_path)
        status = "ATTESTED" if res.exit_code == 0 else "FAILED"
        watched = [Path(p) for p in args.watch] if args.watch else []
        try:
            fg.record_evidence(
                args.evidence_id,
                args.task_key,
                status,
                scrubbed_out,
                watched,
                command_kind=cmd_kind,
                command_summary=cmd_str[:240],
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                peak_rss_mib=res.peak_rss_mib,
            )
        except ValueError as exc:
            print(f"[DENIED] FactGate witness error: {exc}", file=sys.stderr)
            sys.exit(1)

    exit_rc = 3 if res.exit_code == -3 else res.exit_code
    sys.exit(exit_rc)


def cmd_reap(args: argparse.Namespace) -> None:
    from core.config import load_config
    from core.resource_reaper import ResourceReaper
    from memory.ledger_fts5 import MemoryStore

    cfg = load_config()
    reaper = ResourceReaper(cfg.data_dir)
    memory_cfg = cfg.autonomy.get("memory", {})
    tmp_ttl = memory_cfg.get("tmp_ttl_seconds", 7200)
    orphans, tmp_cleaned, swap_delta, cumulative_swap = reaper.reap(max_age_seconds=tmp_ttl)

    store = MemoryStore(cfg.db_path)
    pruned_count = 0
    compact_res: Dict[str, Any] = {"compacted_count": 0}

    compact_after = memory_cfg.get("compact_after_hours", 24.0)
    compact_threshold = memory_cfg.get("compact_active_threshold", 100)

    if args.prune_memory:
        pruned_count = store.prune_expired()
    if args.compact_sessions:
        compact_res = store.maybe_auto_compact(
            active_threshold=compact_threshold, older_than_hours=compact_after
        )

    print(
        json.dumps(
            {
                "orphans_reaped": orphans,
                "tmp_files_cleaned": tmp_cleaned,
                "swap_delta_mib": swap_delta,
                "cumulative_swap_delta_mib": cumulative_swap,
                "pruned_memory_entries": pruned_count,
                "compacted_memory_entries": compact_res.get("compacted_count", 0),
                "compact_trigger_reason": compact_res.get("trigger_reason"),
            },
            indent=2,
        )
    )
    sys.exit(0)


def cmd_verify(args: argparse.Namespace) -> None:
    if args.diff and args.evidence_id:
        print("[ERROR] --diff and --evidence-id are mutually exclusive", file=sys.stderr)
        sys.exit(2)
    if (args.staged or args.base is not None or args.strict) and not args.diff:
        print("[ERROR] --staged, --base, and --strict require --diff", file=sys.stderr)
        sys.exit(2)
    if args.base is not None and not args.base.strip():
        print("[ERROR] --base must be a non-empty git ref", file=sys.stderr)
        sys.exit(2)
    if args.staged and args.base is not None:
        print("[ERROR] --staged and --base are mutually exclusive", file=sys.stderr)
        sys.exit(2)

    use_envelope = bool(getattr(args, "envelope", False))

    if args.diff:
        from tools.security_scanner import scan_git_diff

        res = scan_git_diff(Path.cwd(), staged=args.staged, base_ref=args.base)
        bad_diff = res["status"] == "ERROR" or (args.strict and len(res["findings"]) > 0)
        if use_envelope:
            env = CLIEnvelope(
                ok=not bad_diff,
                status=str(res["status"]),
                error_code="DIFF_HYGIENE_FAILED" if bad_diff else None,
                trace_id=_new_trace_id(),
                message=f"Diff scan {res['status']} ({len(res['findings'])} findings)",
                details=res,
            )
            _emit_envelope(env, bool(args.json), label="Verify Diff")
        elif args.json:
            print(json.dumps(res, indent=2))
        else:
            print(
                f"=== Diff Hygiene ({res['status']}, mode={res['mode']}) ===\n"
                f"Files: {res['files_changed']} | +{res['lines_added']} / -{res['lines_deleted']} "
                f"(net {res['net_delta']:+d}) | Untracked scanned: {res['untracked_scanned']} | "
                f"Findings: {len(res['findings'])}"
            )
            if res.get("error"):
                print(f"Error: {res['error']}", file=sys.stderr)
            for f in res["findings"]:
                print(f"- [{f['severity']}] {f['category']} ({f['file']}:{f['line']}): {f['description']}")
        sys.exit(1 if bad_diff else 0)

    from core.config import load_config
    from core.factgate import FactGate

    cfg = load_config()
    fg = FactGate(cfg.db_path)
    if args.evidence_id:
        status, msg = fg.verify_witness(args.evidence_id)
        if use_envelope:
            env = CLIEnvelope(
                ok=(status == "ATTESTED"),
                status=status,
                error_code=None if status == "ATTESTED" else "WITNESS_NOT_ATTESTED",
                trace_id=_new_trace_id(),
                message=msg,
                details={"evidence_id": args.evidence_id, "status": status, "message": msg},
            )
            _emit_envelope(env, bool(args.json), label="Verify Witness")
        else:
            print(json.dumps({"evidence_id": args.evidence_id, "status": status, "message": msg}, indent=2))
        sys.exit(0 if status == "ATTESTED" else 1)

    results = fg.verify_all()
    has_bad = any(s in ("STALE", "FAILED", "BLOCKED") for _, s in results)
    if use_envelope:
        env = CLIEnvelope(
            ok=not has_bad,
            status="ATTESTED" if not has_bad else "FAILED",
            error_code="WITNESS_VERIFICATION_FAILED" if has_bad else None,
            trace_id=_new_trace_id(),
            message=f"Verified {len(results)} evidence ledger entries",
            details={"results": results},
        )
        _emit_envelope(env, bool(args.json), label="Verify All")
    else:
        print(json.dumps(results, indent=2))
    sys.exit(1 if has_bad else 0)


def cmd_inspect(args: argparse.Namespace) -> None:
    from tools.artifact_inspector import inspect_artifact

    target = Path(args.target)
    res = inspect_artifact(target, max_files=args.max_files)
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"=== Artifact Inspector: {res['target']} ===")
        print(res["summary"])
        print(json.dumps(res["details"], indent=2))
    sys.exit(0)


def cmd_scan_sec(args: argparse.Namespace) -> None:
    from tools.security_scanner import scan_path

    target = Path(args.target)
    res = scan_path(target, max_files=args.max_files)
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"=== Security Scan: {res['target']} (Risk Score: {res['risk_score']}) ===")
        print(f"Files scanned: {res['files_scanned']}, Summary: {res['summary']}")
        for f in res["findings"]:
            print(f"- [{f['severity']}] {f.get('category')}: {f.get('description')} ({f.get('file')})")
    sys.exit(0)


def cmd_media_qa(args: argparse.Namespace) -> None:
    from tools.media_qa import inspect_media

    target = Path(args.target)
    cs = Path(args.contact_sheet) if args.contact_sheet else None
    try:
        res = inspect_media(target, check_black=args.check_black, contact_sheet=cs, cols=args.cols, rows=args.rows)
    except (ValueError, PermissionError) as exc:
        res = {
            "status": "FAIL",
            "ok": False,
            "errors": [str(exc)],
            "basic_file_info": {"file_name": target.name, "exists": False, "size_bytes": 0},
        }
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"=== Media QA: {target.name} (Status: {res['status']}) ===")
        print(json.dumps(res, indent=2))
    sys.exit(0 if res.get("status") != "FAIL" else 1)


def cmd_humanize(args: argparse.Namespace) -> None:
    from tools.office_humanizer import humanize_file

    target = Path(args.target)
    res = humanize_file(target)
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"=== Office Humanizer Analysis: {target.name} ===")
        print(json.dumps(res, indent=2))
    sys.exit(0)


def cmd_acquire_skill(args: argparse.Namespace) -> None:
    from tools.skill_forge import acquire_skill, remove_skill

    if getattr(args, "remove", False):
        res = remove_skill(slug=args.slug, dry_run=getattr(args, "dry_run", False))
    else:
        res = acquire_skill(slug=args.slug, dry_run=getattr(args, "dry_run", False))
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
    else:
        print(f"[{res.get('status')}] {args.slug}: {res.get('skill_path') or res.get('errors') or ''}")
    sys.exit(0 if res.get("status") in ("INSTALLED", "REMOVED", "DRY_RUN", "NOT_FOUND") else 1)


def cmd_offload_plan(args: argparse.Namespace) -> None:
    from tools.cloud_offload import plan_offload

    res = plan_offload(
        task_type=args.task_type,
        estimated_ram_mib=args.ram_mib,
        needs_gpu=args.needs_gpu,
        needs_browser=args.needs_browser,
        gpu_endpoint=args.endpoint,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"=== Cloud Offload Plan: {args.task_type} ===")
        print(json.dumps(res, indent=2))
    sys.exit(0)


def _studio_presets(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.presets import list_presets

    cfg = load_config()
    items = list_presets(kind=args.kind, assets_dir=cfg.assets_dir, data_dir=cfg.data_dir)
    env = CLIEnvelope(
        ok=True,
        status="OK",
        error_code=None,
        trace_id=trace_id,
        message=f"Loaded {len(items)} preset(s)",
        details={"presets": items, "count": len(items)},
    )
    _emit_envelope(env, bool(args.json), label="Studio Presets")
    return int(ExitCode.OK)


def _studio_catalog(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.presets import (
        load_locations_catalog,
        load_wardrobe_catalog,
        load_weather_catalog,
        save_custom_catalog_item,
        suggest_creative_remix,
    )

    cfg = load_config()
    details: Dict[str, Any] = {}
    messages: List[str] = []

    if args.save_custom_json:
        raw_item = json.loads(args.save_custom_json)
        if not isinstance(raw_item, dict):
            raise ValueError("--save-custom-json must be a JSON object")
        item_id = str(raw_item.get("id") or raw_item.get("item_id") or "").strip()
        saved = save_custom_catalog_item(
            kind=str(raw_item.get("kind") or ""),
            item_id=item_id,
            label=str(raw_item.get("label") or item_id),
            prompt_tokens=str(raw_item.get("prompt_tokens") or ""),
            negative_tokens=str(raw_item.get("negative_tokens") or ""),
            extra=raw_item.get("extra") if isinstance(raw_item.get("extra"), dict) else None,
            data_dir=cfg.data_dir,
        )
        details["saved_custom"] = saved
        messages.append(f"Saved custom {saved.get('id')}")

    if args.surprise or args.wild:
        remix = suggest_creative_remix(
            seed=args.seed,
            wild=bool(args.wild),
            data_dir=cfg.data_dir,
            assets_dir=cfg.assets_dir,
        )
        details["remix"] = remix
        messages.append(
            f"Generated {'wild ' if args.wild else ''}creative remix (seed={remix['seed']})"
        )

    explicit_axis = any([args.wardrobe, args.locations, args.weather])
    show_all = not explicit_axis and not args.surprise and not args.wild and not args.save_custom_json

    if args.wardrobe or show_all:
        w_items = load_wardrobe_catalog(
            region=args.region,
            tag=args.tag,
            data_dir=cfg.data_dir,
            assets_dir=cfg.assets_dir,
        )
        details["wardrobe"] = w_items
        messages.append(f"wardrobe={len(w_items)}")
    if args.locations or show_all:
        l_items = load_locations_catalog(
            category=args.category,
            data_dir=cfg.data_dir,
            assets_dir=cfg.assets_dir,
        )
        details["locations"] = l_items
        messages.append(f"locations={len(l_items)}")
    if args.weather or show_all:
        wt_items = load_weather_catalog(
            data_dir=cfg.data_dir,
            assets_dir=cfg.assets_dir,
        )
        details["weather"] = wt_items
        messages.append(f"weather={len(wt_items)}")

    env = CLIEnvelope(
        ok=True,
        status="OK",
        error_code=None,
        trace_id=trace_id,
        message=", ".join(messages) or "Catalog loaded",
        details=details,
    )
    _emit_envelope(env, bool(args.json), label="Studio Catalog")
    return int(ExitCode.OK)


def _studio_hooks(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.analytics import conversion_score_map, top_converting_hooks
    from studio.hooks import select_hooks

    cfg = load_config()
    excl = [s.strip() for s in str(args.exclude or "").split(",") if s.strip()]
    conversion_scores = conversion_score_map(data_dir=cfg.data_dir) or None
    items = select_hooks(
        topic=args.topic or "",
        category=args.category,
        funnel=args.funnel,
        lang=args.lang,
        exclude_ids=excl or None,
        limit=args.limit,
        conversion_scores=conversion_scores,
    )
    converting = top_converting_hooks(limit=5, data_dir=cfg.data_dir)
    env = CLIEnvelope(
        ok=True,
        status="OK",
        error_code=None,
        trace_id=trace_id,
        message=f"Selected {len(items)} hook formula(s)",
        details={"hooks": items, "count": len(items), "top_converting_hooks": converting},
    )
    _emit_envelope(env, bool(args.json), label="Studio Hooks")
    return int(ExitCode.OK)


def _studio_brief(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.analytics import top_converting_hooks
    from studio.brief_compiler import compile_from_prompt, compile_from_spec_file
    from studio.contracts import EpisodeState
    from studio.critic import evaluate_critic, normalize_objective
    from studio.episodes import get_episode_dir
    from studio.feedback import relevant_rules_for_topic
    from studio.iterate import record_content_version
    from studio.presets import DEFAULT_STYLE_PRESET, get_active_character_id
    from studio.prompt_compiler import export_external_prompts

    has_prompt = bool(args.prompt and str(args.prompt).strip())
    has_spec = bool(args.spec_file and str(args.spec_file).strip())
    if has_prompt == has_spec:
        env = CLIEnvelope(
            ok=False,
            status="ERROR",
            error_code="CLI_ERROR",
            trace_id=trace_id,
            message="Provide exactly one of --prompt or --spec-file",
            details={},
        )
        _emit_envelope(env, bool(args.json), label="Studio Brief")
        return int(ExitCode.CLI_OR_THROTTLE)

    cfg = load_config()
    save_custom_payload: Optional[Dict[str, Any]] = None
    if getattr(args, "save_custom_json", None):
        parsed_sc = json.loads(args.save_custom_json)
        if not isinstance(parsed_sc, dict):
            raise ValueError("--save-custom-json must be a JSON object")
        save_custom_payload = parsed_sc

    audio_p = Path(args.audio) if args.audio else None
    if has_spec:
        episode = compile_from_spec_file(
            Path(args.spec_file),
            episode_id=args.id,
            asset_mode=args.mode,
            aspect_ratio=args.aspect,
            style_preset=args.style,
            character_preset=args.character,
            audio_path=audio_p,
            studio_dir=cfg.studio_dir,
            assets_dir=cfg.assets_dir,
            wardrobe=getattr(args, "wardrobe", None),
            location=getattr(args, "location", None),
            weather=getattr(args, "weather", None),
            twist=getattr(args, "twist", None),
            surprise=bool(getattr(args, "surprise", False)),
            wild=bool(getattr(args, "wild", False)),
            seed=getattr(args, "seed", None),
            save_custom=save_custom_payload,
            data_dir=cfg.data_dir,
            formula_id=getattr(args, "formula", None),
            market=getattr(args, "market", None),
            objective=getattr(args, "objective", None),
        )
    else:
        eff_char = (
            args.character
            if args.character is not None
            else (get_active_character_id(data_dir=cfg.data_dir) or "char-host-analyst")
        )
        episode = compile_from_prompt(
            str(args.prompt),
            episode_id=args.id,
            style_preset=args.style or DEFAULT_STYLE_PRESET,
            character_preset=eff_char,
            aspect_ratio=args.aspect or "9:16",
            target_duration_sec=args.duration,
            asset_mode=args.mode,
            lang=args.lang,
            audio_path=audio_p,
            studio_dir=cfg.studio_dir,
            assets_dir=cfg.assets_dir,
            wardrobe=getattr(args, "wardrobe", None),
            location=getattr(args, "location", None),
            weather=getattr(args, "weather", None),
            twist=getattr(args, "twist", None),
            surprise=bool(getattr(args, "surprise", False)),
            wild=bool(getattr(args, "wild", False)),
            seed=getattr(args, "seed", None),
            save_custom=save_custom_payload,
            data_dir=cfg.data_dir,
            formula_id=getattr(args, "formula", None),
            market=getattr(args, "market", None),
            objective=getattr(args, "objective", None),
        )

    prompts_path: Optional[str] = None
    if args.export_prompts:
        ep_dir = get_episode_dir(episode["episode_id"], studio_dir=cfg.studio_dir)
        prompts_path = str(
            export_external_prompts(episode, ep_dir, assets_dir=cfg.assets_dir, data_dir=cfg.data_dir)
        )

    bound_objective = normalize_objective(getattr(args, "objective", None))
    learned_rules = relevant_rules_for_topic(
        str(episode.get("topic") or episode.get("title") or ""),
        limit=5,
        data_dir=cfg.data_dir,
    )
    converting_hooks = top_converting_hooks(
        limit=5,
        format_name=str(episode.get("aspect_ratio") or ""),
        objective=bound_objective or None,
        data_dir=cfg.data_dir,
    )
    critic_report = evaluate_critic(
        episode,
        objective=bound_objective or None,
        strict=bool(getattr(args, "strict_critic", False)),
        learned_rules=learned_rules,
        data_dir=cfg.data_dir,
    )
    record_content_version(
        episode_id=str(episode["episode_id"]),
        parent_episode_id=None,
        generation=1,
        objective=bound_objective,
        hook_id=str(episode.get("hook_id") or ""),
        formula_id=str(episode.get("formula_id") or ""),
        format_name=str(episode.get("aspect_ratio") or ""),
        notes="studio brief",
        data_dir=cfg.data_dir,
    )

    engine_mode = None
    fid = str(episode.get("formula_id") or "")
    if fid:
        try:
            from studio.trend import get_formula, map_audio_plan

            engine_mode = map_audio_plan(get_formula(fid, data_dir=cfg.data_dir)).get("engine_mode")
        except (ValueError, KeyError):
            engine_mode = None

    passed = episode.get("agency_state") == EpisodeState.BRIEF_LINTED
    if bool(getattr(args, "strict_critic", False)) and not critic_report.get("passed"):
        passed = False
    qa_sum = episode.get("qa_summary") or {}
    env = CLIEnvelope(
        ok=passed,
        status=str(episode.get("agency_state") or "INIT"),
        error_code=None if passed else "QA_LINT_FAILED",
        trace_id=trace_id,
        message=(
            f"Compiled episode {episode['episode_id']} ({len(episode['scenes'])} scenes, "
            f"{episode['target_duration_sec']}s, mode={episode['asset_mode']})"
            if passed
            else f"Episode {episode['episode_id']} failed QA lint ({qa_sum.get('error_count', 0)} errors)"
        ),
        details={
            "episode_id": episode["episode_id"],
            "title": episode["title"],
            "language": episode["language"],
            "aspect_ratio": episode["aspect_ratio"],
            "style_preset": episode["style_preset"],
            "asset_mode": episode["asset_mode"],
            "agency_state": episode["agency_state"],
            "hook_id": episode.get("hook_id"),
            "formula_id": episode.get("formula_id") or "",
            "engine_mode": engine_mode,
            "target_duration_sec": episode["target_duration_sec"],
            "audio_mode": episode["audio_mode"],
            "qa_summary": qa_sum,
            "prompts_external_path": prompts_path,
            "objective": bound_objective,
            "learned_rules": learned_rules,
            "top_converting_hooks": converting_hooks,
            "critic": critic_report,
            "episode": episode,
        },
    )
    _emit_envelope(env, bool(args.json), label="Studio Brief")
    return int(ExitCode.OK if passed else ExitCode.MEDIA_RENDER_OR_QA_FAILED)


def _studio_lint(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.episodes import load_episode
    from studio.linter import lint_episode

    cfg = load_config()
    episode = load_episode(args.episode_id, studio_dir=cfg.studio_dir)
    report = lint_episode(
        episode,
        assets_dir=cfg.assets_dir,
        data_dir=cfg.data_dir,
        strict_growth=bool(getattr(args, "strict_growth", False)),
    )
    recorded_rules = []
    if bool(getattr(args, "record_failures", False)) and not report.get("passed"):
        from studio.feedback import record_qa_findings

        recorded_rules = record_qa_findings(
            report.get("findings") or [],
            topic=str(episode.get("topic") or ""),
            source_kind="qa_miss",
            data_dir=cfg.data_dir,
        )
        report = dict(report)
        report["recorded_rules"] = recorded_rules
    passed = bool(report.get("passed"))
    env = CLIEnvelope(
        ok=passed,
        status="OK" if passed else "FAILED_QA",
        error_code=None if passed else "QA_LINT_FAILED",
        trace_id=trace_id,
        message=f"Lint {'passed' if passed else 'failed'} for {args.episode_id} ({report['error_count']} errors)",
        details=report,
    )
    _emit_envelope(env, bool(args.json), label="Studio Lint")
    return int(ExitCode.OK if passed else ExitCode.MEDIA_RENDER_OR_QA_FAILED)


def _studio_step(args: argparse.Namespace, trace_id: str) -> int:
    from studio.ffmpeg_renderer import step_episode

    refused = [s.strip() for s in str(args.mark_refused or "").split(",") if s.strip()]
    res = step_episode(
        episode_id=args.episode,
        audio_path=Path(args.audio) if args.audio else None,
        force_720p=bool(args.force_720p),
        reconcile_fallback=bool(args.reconcile_fallback),
        mark_refused=refused or None,
        dest_dir=Path(args.dest_dir) if args.dest_dir else None,
        auto_deliver=True,
    )
    rc = int(res.get("exit_code", ExitCode.OK))
    ok = bool(res.get("ok"))
    state = str(res.get("agency_state") or ("OK" if ok else "ERROR"))
    err_code: Optional[str] = None
    if not ok:
        if rc == int(ExitCode.AWAITING_HOST_ASSETS):
            err_code = "AWAITING_HOST_ASSETS"
        elif rc == int(ExitCode.RENDER_LOCK_BUSY):
            err_code = "RENDER_LOCK_BUSY"
        elif rc == int(ExitCode.ABORT_PRESSURE):
            err_code = "ABORT_PRESSURE"
        else:
            err_code = "MEDIA_RENDER_OR_QA_FAILED"

    env = CLIEnvelope(
        ok=ok,
        status=state,
        error_code=err_code,
        trace_id=trace_id,
        message=str(res.get("message") or f"Episode {args.episode} -> {state}"),
        details=res,
    )
    _emit_envelope(env, bool(args.json), label="Studio Step")
    return rc


def _studio_render(args: argparse.Namespace, trace_id: str) -> int:
    from studio.ffmpeg_renderer import step_episode

    res = step_episode(
        episode_id=args.episode_id,
        audio_path=Path(args.audio) if args.audio else None,
        force_720p=bool(args.force_720p),
        auto_deliver=False,
    )
    rc = int(res.get("exit_code", ExitCode.OK))
    ok = bool(res.get("ok"))
    state = str(res.get("agency_state") or ("VERIFIED" if ok else "ERROR"))
    err_code = None if ok else state
    env = CLIEnvelope(
        ok=ok,
        status=state,
        error_code=err_code,
        trace_id=trace_id,
        message=str(res.get("message") or f"Render {args.episode_id} -> {state}"),
        details=res,
    )
    _emit_envelope(env, bool(args.json), label="Studio Render")
    return rc


def _studio_verify_media(args: argparse.Namespace, trace_id: str) -> int:
    from tools.media_qa import inspect_media, verify_rendered_video

    target = Path(args.target)
    insp = inspect_media(target)
    if not insp.get("ok"):
        env = CLIEnvelope(
            ok=False,
            status="FAIL",
            error_code="MEDIA_PROBE_FAILED",
            trace_id=trace_id,
            message="; ".join(insp.get("errors") or ["Media probe failed"]),
            details=insp,
        )
        _emit_envelope(env, bool(args.json), label="Studio Verify Media")
        return int(ExitCode.MEDIA_RENDER_OR_QA_FAILED)

    streams = (insp.get("probe_data") or {}).get("streams") or []
    v_stream = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), None)
    if not v_stream:
        env = CLIEnvelope(
            ok=False,
            status="FAIL",
            error_code="NO_VIDEO_STREAM",
            trace_id=trace_id,
            message="No video stream found in target media",
            details=insp,
        )
        _emit_envelope(env, bool(args.json), label="Studio Verify Media")
        return int(ExitCode.MEDIA_RENDER_OR_QA_FAILED)

    w = int(v_stream.get("width") or 0)
    h = int(v_stream.get("height") or 0)
    fps = 30
    rate_raw = str(v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate") or "")
    if "/" in rate_raw:
        try:
            num, den = rate_raw.split("/", 1)
            if float(den) > 0:
                fps = max(1, int(round(float(num) / float(den))))
        except ValueError:
            fps = 30

    sheet_out = Path(args.sheet_out) if args.sheet_out else None
    report = verify_rendered_video(
        target,
        expected_width=w,
        expected_height=h,
        expected_fps=fps,
        audio_mode=args.audio_mode,
        contact_sheet_path=sheet_out,
        require_audio=True,
    )
    env = CLIEnvelope(
        ok=report.ok,
        status=report.status,
        error_code=None if report.ok else "MEDIA_QA_FAILED",
        trace_id=trace_id,
        message="Rendered video verified" if report.ok else "; ".join(report.errors),
        details=report.to_dict(),
    )
    _emit_envelope(env, bool(args.json), label="Studio Verify Media")
    return int(ExitCode.OK if report.ok else ExitCode.MEDIA_RENDER_OR_QA_FAILED)


def _studio_deliver(args: argparse.Namespace, trace_id: str) -> int:
    from studio.delivery import deliver_episode

    qc_manifest = Path(args.qc_manifest) if getattr(args, "qc_manifest", None) else None
    product_ref = Path(args.product_ref) if getattr(args, "product_ref", None) else None
    deliv = deliver_episode(
        args.episode_id,
        dest_dir=Path(args.dest_dir) if args.dest_dir else None,
        qc_manifest_path=qc_manifest,
        confirm_manual_visual=bool(getattr(args, "confirm_manual_visual", False)),
        product_ref_path=product_ref,
    )
    env = CLIEnvelope(
        ok=True,
        status="DELIVERED",
        error_code=None,
        trace_id=trace_id,
        message=f"Delivered episode {args.episode_id} to {deliv['dest_dir']}",
        details=deliv,
    )
    _emit_envelope(env, bool(args.json), label="Studio Deliver")
    return int(ExitCode.OK)


def _studio_qc(args: argparse.Namespace, trace_id: str) -> int:
    from studio.ugc_qc import evaluate_ugc_qc

    res = evaluate_ugc_qc(
        Path(args.manifest),
        ass_path=Path(args.ass) if getattr(args, "ass", None) else None,
        srt_path=Path(args.srt) if getattr(args, "srt", None) else None,
        caption_text=getattr(args, "caption", None),
        ocr_frames_dir=Path(args.ocr_frames_dir) if getattr(args, "ocr_frames_dir", None) else None,
        platform_override=getattr(args, "platform", None),
        confirm_manual_visual=bool(getattr(args, "confirm_manual_visual", False)),
        output_path=Path(args.output) if getattr(args, "output", None) else None,
        product_ref_path=Path(args.product_ref) if getattr(args, "product_ref", None) else None,
        require_product_reference=bool(getattr(args, "require_product_ref", False)),
    )
    ready = res.get("qc_status") == "READY_TO_POST"
    env = CLIEnvelope(
        ok=ready,
        status=str(res.get("qc_status") or "REPAIR_REQUIRED"),
        error_code=None if ready else str(res.get("qc_status") or "UGC_QC_FAILED"),
        trace_id=trace_id,
        message=(
            f"UGC QC status={res['qc_status']} "
            f"(BLOCKER={res['summary_counts']['BLOCKER']}, MAJOR={res['summary_counts']['MAJOR']}, "
            f"ocr={res['ocr_status']})"
        ),
        details=res,
    )
    _emit_envelope(env, bool(args.json), label="Studio UGC QC")
    return int(ExitCode.OK) if ready else int(ExitCode.MEDIA_RENDER_OR_QA_FAILED)


def _clip_packaging_kwargs(args: argparse.Namespace) -> Dict[str, Any]:
    packaging = not bool(getattr(args, "no_packaging", False))
    return {
        "packaging": packaging,
        "trim_dead_air": packaging and not bool(getattr(args, "no_trim_dead_air", False)),
        "push_in": packaging and not bool(getattr(args, "no_push_in", False)),
        "hook_overlay": packaging and not bool(getattr(args, "no_hook_overlay", False)),
        "burn_subtitles": packaging and not bool(getattr(args, "no_subtitles", False)),
        "hook_text": getattr(args, "hook_text", None),
        "sfx": getattr(args, "sfx", None) or "none",
    }


def _add_clip_packaging_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--no-packaging",
        action="store_true",
        help="Disable TrendRadar Stage C packaging (dead-air trim, static push-in, hook, subs)",
    )
    parser.add_argument(
        "--no-trim-dead-air",
        action="store_true",
        help="Keep leading 0-3s dead air (default: auto-trim)",
    )
    parser.add_argument(
        "--no-push-in",
        action="store_true",
        help="Do not apply 1.00x-1.06x opening push-in on static clips",
    )
    parser.add_argument(
        "--no-hook-overlay",
        action="store_true",
        help="Skip the 0-3s 1-line hook overlay",
    )
    parser.add_argument(
        "--no-subtitles",
        action="store_true",
        help="Skip transcript subtitle burn-in",
    )
    parser.add_argument(
        "--hook-text",
        type=str,
        default=None,
        help="Override the 1-line opening hook overlay",
    )
    parser.add_argument(
        "--sfx",
        type=str,
        default="none",
        help="Natural audio (none, default) or optional bell_chime. Never whoosh/glitch/bass_drop",
    )


def _studio_clip(args: argparse.Namespace, trace_id: str) -> int:
    from studio.edl_clipper import clip_video

    res = clip_video(
        source_path=Path(args.source),
        transcript_path=Path(args.transcript) if args.transcript else None,
        extract=bool(args.extract),
        top_k=args.top_k,
        aspect_ratio=args.aspect,
        reframe=args.reframe,
        force_720p=bool(getattr(args, "force_720p", False)),
        dest_dir=Path(args.dest_dir) if args.dest_dir else None,
        allow_letterbox=bool(getattr(args, "allow_letterbox", False)),
        **_clip_packaging_kwargs(args),
    )
    rc = int(res.get("exit_code", ExitCode.OK))
    ok = bool(res.get("ok"))
    env = CLIEnvelope(
        ok=ok,
        status="OK" if ok else "ERROR",
        error_code=None if ok else "CLIP_EXTRACTION_FAILED",
        trace_id=trace_id,
        message=f"5D EDL clip ({res.get('mode')}) -> {len(res.get('candidates') or [])} candidates",
        details=res,
    )
    _emit_envelope(env, bool(args.json), label="Studio Clip")
    return rc


def _studio_list(args: argparse.Namespace, trace_id: str) -> int:
    from studio.episodes import list_episodes

    rows = list_episodes()
    env = CLIEnvelope(
        ok=True,
        status="OK",
        error_code=None,
        trace_id=trace_id,
        message=f"Found {len(rows)} episode(s)",
        details={"episodes": rows, "count": len(rows)},
    )
    _emit_envelope(env, bool(args.json), label="Studio List")
    return int(ExitCode.OK)


def _studio_show(args: argparse.Namespace, trace_id: str) -> int:
    from studio.episodes import load_episode

    ep = load_episode(args.episode_id)
    env = CLIEnvelope(
        ok=True,
        status=str(ep.get("agency_state") or "OK"),
        error_code=None,
        trace_id=trace_id,
        message=f"Episode {args.episode_id}",
        details={"episode": ep},
    )
    _emit_envelope(env, bool(args.json), label="Studio Show")
    return int(ExitCode.OK)


def _studio_export_prompt(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.episodes import atomic_write_json, get_episode_dir, load_episode, resolve_safe_path
    from studio.prompt_compiler import compile_single_clip_prompt, export_external_prompts

    cfg = load_config()
    episode = load_episode(args.episode_id, studio_dir=cfg.studio_dir)
    ep_dir = get_episode_dir(episode["episode_id"], studio_dir=cfg.studio_dir)

    if args.format == "external":
        out_path = export_external_prompts(
            episode,
            ep_dir,
            assets_dir=cfg.assets_dir,
            data_dir=cfg.data_dir,
        )
        exported_payload = json.loads(out_path.read_text(encoding="utf-8"))
        env = CLIEnvelope(
            ok=True,
            status="OK",
            error_code=None,
            trace_id=trace_id,
            message=f"Exported external prompts for {args.episode_id}",
            details={
                "episode_id": episode["episode_id"],
                "format": "external",
                "output_path": str(out_path),
                "prompts_external": exported_payload,
            },
        )
        _emit_envelope(env, bool(args.json), label="Studio Export Prompt")
        return int(ExitCode.OK)

    refs: Dict[str, str] = {}
    if getattr(args, "character_ref", None):
        refs["character"] = str(args.character_ref)
    if getattr(args, "product_ref", None):
        refs["product"] = str(args.product_ref)
    if getattr(args, "dimension_ref", None):
        refs["dimension_spec"] = str(args.dimension_ref)

    result = compile_single_clip_prompt(
        episode,
        framing=args.framing,
        product=args.product or "",
        dimension_spec=args.dimension_spec or "",
        ref_assets=refs or None,
        voice_profile=args.voice or "",
        max_duration_sec=args.max_duration,
        assets_dir=cfg.assets_dir,
        data_dir=cfg.data_dir,
    )
    out_path = resolve_safe_path(ep_dir, "prompts_single_clip.json")
    atomic_write_json(out_path, result)
    details_payload = dict(result)
    details_payload["output_path"] = str(out_path)

    if bool(args.strict_cap) and bool(result.get("over_30s_cap")):
        env = CLIEnvelope(
            ok=False,
            status="SINGLE_CLIP_DURATION_EXCEEDED",
            error_code="SINGLE_CLIP_DURATION_EXCEEDED",
            trace_id=trace_id,
            message=(
                f"Single-clip duration {result['total_duration_sec']:.1f}s exceeds "
                f"{result['max_duration_sec']:.1f}s cap"
            ),
            details=details_payload,
        )
        _emit_envelope(env, bool(args.json), label="Studio Export Prompt")
        return int(ExitCode.MEDIA_RENDER_OR_QA_FAILED)

    if bool(args.json):
        env = CLIEnvelope(
            ok=True,
            status="OK",
            error_code=None,
            trace_id=trace_id,
            message=f"Compiled single-clip prompt for {args.episode_id} ({result['total_duration_sec']:.1f}s)",
            details=details_payload,
        )
        _emit_envelope(env, True, label="Studio Export Prompt")
    else:
        print(result["prompt_text"])
    return int(ExitCode.OK)


def _studio_research(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.episodes import atomic_write_json
    from studio.research import (
        analyze_research_file,
        compile_research_spec_draft,
        validate_research_output_path,
    )

    cfg = load_config()
    try:
        analysis = analyze_research_file(
            Path(args.input),
            target_niche=args.niche,
            lang=args.lang,
            top_winners=args.top_winners,
            product_facts=args.product_facts or "",
            assets_dir=cfg.assets_dir,
        )
    except ValueError as exc:
        if str(exc).startswith("CAPTCHA_GATE_DETECTED:"):
            env = CLIEnvelope(
                ok=False,
                status="BLOCKED_CAPTCHA",
                error_code="BLOCKED_CAPTCHA",
                trace_id=trace_id,
                message=str(exc),
                details={"input_path": str(args.input), "target_niche": args.niche},
            )
            _emit_envelope(env, bool(args.json), label="Studio Research")
            return int(ExitCode.POLICY_OR_DEAD_END)
        raise

    if args.emit_spec:
        spec_out = validate_research_output_path(Path(args.emit_spec))
        draft = compile_research_spec_draft(
            analysis,
            angle_index=int(args.angle),
            framing=args.framing,
            product_facts=args.product_facts or "",
            assets_dir=cfg.assets_dir,
        )
        atomic_write_json(spec_out, draft)
        analysis["emitted_spec_path"] = str(spec_out)
        analysis["emitted_spec_angle"] = int(args.angle)
        analysis["emitted_spec_framing"] = args.framing

    if bool(args.persist_memory):
        from memory.ledger_fts5 import MemoryStore

        slug = str(analysis.get("niche_slug") or "niche-research")
        top_hooks = ", ".join((analysis.get("matrix_3x9") or {}).get("unique_hook_ids") or [])
        fmt_dist = analysis.get("format_distribution") or {}
        top_fmts = ", ".join(
            f"{k}:{v}" for k, v in sorted(fmt_dist.items(), key=lambda kv: (-kv[1], kv[0]))[:4]
        )
        winner_lines: List[str] = []
        for w in (analysis.get("winners") or [])[:5]:
            hook_snip = str((w.get("beats") or {}).get("hook") or "")[:120]
            winner_lines.append(
                f"{w.get('record_id')} (score={w.get('score')}/8, fmt={w.get('visual_format') or 'std'}): {hook_snip}"
            )
        summary_text = (
            f"Trend research niche={analysis['target_niche']} lang={analysis['language']} "
            f"records={analysis['total_records']} formats=[{top_fmts}] hooks=[{top_hooks}]. "
            + " | ".join(winner_lines)
        )[:1500]
        meta = {
            "target_niche": analysis["target_niche"],
            "niche_slug": slug,
            "language": analysis["language"],
            "total_records": analysis["total_records"],
            "winner_count": analysis["winner_count"],
            "format_distribution": fmt_dist,
            "niche_breakdown": analysis.get("niche_breakdown") or {},
            "unique_hook_ids": (analysis.get("matrix_3x9") or {}).get("unique_hook_ids") or [],
        }
        entry_id = MemoryStore(cfg.db_path).add_entry(
            category=f"research:trend:{slug}",
            content=summary_text,
            metadata_json=json.dumps(meta, ensure_ascii=False),
            ttl_hours=336.0,
        )
        analysis["memory_entry_id"] = entry_id
        analysis["memory_category"] = f"research:trend:{slug}"

    env = CLIEnvelope(
        ok=True,
        status="OK",
        error_code=None,
        trace_id=trace_id,
        message=(
            f"Analyzed {analysis['total_records']} record(s) for niche {analysis['target_niche']!r} "
            f"(winners={analysis['winner_count']}, lang={analysis['language']})"
        ),
        details=analysis,
    )
    _emit_envelope(env, bool(args.json), label="Studio Research")
    return int(ExitCode.OK)


def _studio_growth(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from core.taint_guard import read_safe_text_file
    from studio import growth

    cfg = load_config()
    action = getattr(args, "growth_cmd", None)
    try:
        if action == "hook":
            result = growth.score_hook_bilingual(args.text, lang=args.lang)
            msg = f"Hook scored {result['score']}/100 ({result['tier']})"
        elif action == "compliance":
            result = growth.audit_compliance(
                args.text,
                category=args.category,
                is_affiliate=bool(args.affiliate),
                assets_dir=cfg.assets_dir,
            )
            msg = f"Compliance audit: {result['overall_status']} ({len(result['findings'])} finding(s))"
        elif action == "retention":
            transcript_rows: Optional[List[Dict[str, Any]]] = None
            if getattr(args, "transcript", None):
                raw_tr = read_safe_text_file(Path(args.transcript), max_bytes=2 * 1024 * 1024)
                parsed_tr = json.loads(raw_tr.lstrip("\ufeff"))
                if isinstance(parsed_tr, list):
                    transcript_rows = parsed_tr
                elif isinstance(parsed_tr, dict):
                    for key in ("rows", "segments", "items"):
                        if isinstance(parsed_tr.get(key), list):
                            transcript_rows = parsed_tr[key]
                            break
                    if transcript_rows is None:
                        raise ValueError("Transcript JSON object must contain a list under 'rows', 'segments', or 'items'")
                else:
                    raise ValueError("Transcript JSON must be a list or object containing a list")
            result = growth.analyze_retention_csv(Path(args.csv), transcript_rows=transcript_rows)
            msg = f"Analyzed {result['row_count']} retention row(s) (avg={result['avg_retention_pct']}%)"
        elif action == "outlier":
            result = growth.compute_outliers(Path(args.csv), min_breakout_ratio=float(args.min_ratio))
            msg = f"Computed {len(result['outliers'])} outlier(s) across {result['account_count']} account(s)"
        elif action == "evidence":
            from studio.shortform import lint_shortform_brief, load_shortform_rules, scan_myth_claims

            result = {"myth_scan": scan_myth_claims(args.text or "")}
            if getattr(args, "spec_file", None):
                raw_brief = read_safe_text_file(Path(args.spec_file), max_bytes=1 * 1024 * 1024)
                parsed_brief = json.loads(raw_brief.lstrip("\ufeff"))
                if not isinstance(parsed_brief, dict):
                    raise ValueError("Evidence spec file must be a JSON object (short-form brief)")
                brief_obj = parsed_brief.get("shortform") if isinstance(parsed_brief.get("shortform"), dict) else parsed_brief
                result["brief_qa"] = lint_shortform_brief(brief_obj)
            result["rules_version"] = load_shortform_rules(assets_dir=cfg.assets_dir).get("rules_version")
            msg = f"Evidence scan: {result['myth_scan']['overall_status']} ({len(result['myth_scan']['findings'])} finding(s))"
        elif action == "experiment":
            from studio.shortform import evaluate_paired_experiment

            raw_exp = read_safe_text_file(Path(args.spec_file), max_bytes=2 * 1024 * 1024)
            parsed_exp = json.loads(raw_exp.lstrip("\ufeff"))
            if isinstance(parsed_exp, list):
                pairs_list, exp_id = parsed_exp, args.experiment
            elif isinstance(parsed_exp, dict):
                pairs_list = parsed_exp.get("pairs")
                exp_id = args.experiment or parsed_exp.get("experiment_id") or "B"
            else:
                raise ValueError("Experiment spec must be a JSON list or object with 'pairs'")
            if not isinstance(pairs_list, list):
                raise ValueError("Experiment spec must contain a 'pairs' list")
            result = evaluate_paired_experiment(pairs_list, experiment_id=str(exp_id))
            msg = f"Experiment {result['experiment_id']}: {result['decision']} ({result['n_pairs']} pairs)"
        elif action == "triage":
            raw_spec = read_safe_text_file(Path(args.spec_file), max_bytes=1 * 1024 * 1024)
            parsed_spec = json.loads(raw_spec.lstrip("\ufeff"))
            if not isinstance(parsed_spec, dict):
                raise ValueError("Triage spec file must be a JSON object")
            scores_dict = parsed_spec["scores"] if isinstance(parsed_spec.get("scores"), dict) else parsed_spec
            result = growth.calculate_cuan_rubric(scores_dict, goal=args.goal)
            msg = f"Triage verdict: {result['verdict']} (score={result['final_score']})"
        else:
            raise ValueError(f"Unknown studio growth subcommand: {action}")
    except ValueError as exc:
        if str(exc).startswith("CAPTCHA_GATE_DETECTED:"):
            env = CLIEnvelope(
                ok=False,
                status="BLOCKED_CAPTCHA",
                error_code="BLOCKED_CAPTCHA",
                trace_id=trace_id,
                message=str(exc),
                details={"growth_cmd": action},
            )
            _emit_envelope(env, bool(args.json), label="Studio Growth")
            return int(ExitCode.POLICY_OR_DEAD_END)
        raise

    env = CLIEnvelope(
        ok=True,
        status="OK",
        error_code=None,
        trace_id=trace_id,
        message=msg,
        details=result,
    )
    _emit_envelope(env, bool(args.json), label="Studio Growth")
    return int(ExitCode.OK)


def _studio_learn(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.feedback import record_learned_rule

    cfg = load_config()
    result = record_learned_rule(
        source_kind=args.source,
        rule_text=args.rule,
        pattern=args.pattern or "",
        topic_tags=args.topic or "",
        severity=args.severity,
        data_dir=cfg.data_dir,
    )
    env = CLIEnvelope(
        ok=True,
        status="OK",
        error_code=None,
        trace_id=trace_id,
        message=f"Recorded learned rule {result['rule_id']} (hits={result['hit_count']})",
        details=result,
    )
    _emit_envelope(env, bool(args.json), label="Studio Learn")
    return int(ExitCode.OK)


def _studio_rules(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.feedback import list_learned_rules

    cfg = load_config()
    rules = list_learned_rules(
        topic=args.topic or "",
        source_kind=args.source,
        limit=args.limit,
        data_dir=cfg.data_dir,
    )
    env = CLIEnvelope(
        ok=True,
        status="OK",
        error_code=None,
        trace_id=trace_id,
        message=f"Found {len(rules)} learned rule(s)",
        details={"rules": rules, "count": len(rules)},
    )
    _emit_envelope(env, bool(args.json), label="Studio Rules")
    return int(ExitCode.OK)


def _studio_publish(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.analytics import list_publish_metrics, record_publish_metrics, top_converting_hooks

    cfg = load_config()
    action = getattr(args, "publish_cmd", None)
    if action == "record":
        empty_views = args.empty_views
        formula_id = str(getattr(args, "formula", "") or "")
        if not formula_id and args.episode:
            try:
                from studio.episodes import load_episode

                ep = load_episode(args.episode, studio_dir=cfg.studio_dir)
                formula_id = str(ep.get("formula_id") or "")
            except (FileNotFoundError, ValueError):
                formula_id = ""
        result = record_publish_metrics(
            hook_id=args.hook,
            format_name=args.format,
            views=args.views,
            follows=args.follows,
            meaningful_replies=args.replies,
            leads=args.leads,
            clicks=args.clicks,
            empty_views=empty_views,
            episode_id=args.episode or "",
            platform=args.platform or "",
            objective=args.objective or "",
            formula_id=formula_id,
            post_id=args.post_id,
            data_dir=cfg.data_dir,
        )
        msg = (
            f"Recorded post {result['post_id']} hook={result['hook_id']} "
            f"conversions={result['conversions']} empty_views={result['empty_views']}"
        )
    elif action == "top":
        result = {
            "hooks": top_converting_hooks(
                limit=args.limit,
                format_name=args.format,
                objective=args.objective,
                data_dir=cfg.data_dir,
            )
        }
        msg = f"Top {len(result['hooks'])} converting hook(s)"
    elif action == "list":
        rows = list_publish_metrics(
            hook_id=args.hook,
            format_name=args.format,
            limit=args.limit,
            data_dir=cfg.data_dir,
        )
        result = {"posts": rows, "count": len(rows)}
        msg = f"Listed {len(rows)} published post metric row(s)"
    else:
        raise ValueError(f"Unknown studio publish subcommand: {action}")

    env = CLIEnvelope(
        ok=True,
        status="OK",
        error_code=None,
        trace_id=trace_id,
        message=msg,
        details=result,
    )
    _emit_envelope(env, bool(args.json), label="Studio Publish")
    return int(ExitCode.OK)


def _studio_iterate(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.contracts import EpisodeState
    from studio.iterate import iterate_episode

    cfg = load_config()
    result = iterate_episode(
        parent_episode_id=args.episode,
        objective=args.objective,
        episode_id=args.id,
        studio_dir=cfg.studio_dir,
        assets_dir=cfg.assets_dir,
        data_dir=cfg.data_dir,
        save=True,
    )
    episode = result["episode"]
    passed = episode.get("agency_state") == EpisodeState.BRIEF_LINTED
    env = CLIEnvelope(
        ok=passed,
        status=str(episode.get("agency_state") or "INIT"),
        error_code=None if passed else "QA_LINT_FAILED",
        trace_id=trace_id,
        message=(
            f"Iterated {result['parent_episode_id']} -> {episode['episode_id']} "
            f"(generation {result['generation']})"
        ),
        details=result,
    )
    _emit_envelope(env, bool(args.json), label="Studio Iterate")
    return int(ExitCode.OK if passed else ExitCode.MEDIA_RENDER_OR_QA_FAILED)


def _studio_critic(args: argparse.Namespace, trace_id: str) -> int:
    from core.config import load_config
    from studio.critic import evaluate_critic
    from studio.episodes import load_episode
    from studio.feedback import record_qa_findings, relevant_rules_for_topic
    from studio.iterate import get_content_version

    cfg = load_config()
    episode = load_episode(args.episode, studio_dir=cfg.studio_dir)
    version = get_content_version(args.episode, data_dir=cfg.data_dir) or {}
    objective = args.objective or version.get("objective") or None
    learned = relevant_rules_for_topic(
        str(episode.get("topic") or ""),
        limit=8,
        data_dir=cfg.data_dir,
    )
    report = evaluate_critic(
        episode,
        objective=objective,
        strict=bool(args.strict),
        learned_rules=learned,
        data_dir=cfg.data_dir,
    )
    recorded = []
    if (not report.get("passed") or report.get("warn_count")) and bool(args.record):
        recorded = record_qa_findings(
            report.get("findings") or [],
            topic=str(episode.get("topic") or ""),
            source_kind="critic_reject",
            data_dir=cfg.data_dir,
        )
    report = dict(report)
    report["recorded_rules"] = recorded
    report["version"] = version
    passed = bool(report.get("passed"))
    env = CLIEnvelope(
        ok=passed,
        status="OK" if passed else "FAILED_QA",
        error_code=None if passed else "CRITIC_REJECTED",
        trace_id=trace_id,
        message=f"Critic {'passed' if passed else 'rejected'} {args.episode} ({report['error_count']} errors)",
        details=report,
    )
    _emit_envelope(env, bool(args.json), label="Studio Critic")
    return int(ExitCode.OK if passed else ExitCode.MEDIA_RENDER_OR_QA_FAILED)


def cmd_trend(args: argparse.Namespace) -> None:
    trace_id = _new_trace_id()
    as_json = bool(getattr(args, "json", False))
    sub = getattr(args, "trend_cmd", None)
    try:
        from core.config import load_config
        from studio.trend import (
            TrendFetchError,
            TrendValidationError,
            list_formulas,
            sync_trend_radar,
        )

        cfg = load_config()
        if sub == "sync":
            input_path = Path(args.input) if getattr(args, "input", None) else None
            result = sync_trend_radar(
                data_dir=cfg.data_dir,
                url=getattr(args, "url", None),
                input_path=input_path,
            )
            ok = result.get("status") in ("SYNCED", "OFFLINE_FALLBACK")
            env = CLIEnvelope(
                ok=ok,
                status=str(result.get("status") or "ERROR"),
                error_code=None if ok else "TREND_SYNC_FAILED",
                trace_id=trace_id,
                message=(
                    f"Synced {result.get('formula_count', 0)} TrendRadar formula(s)"
                    if result.get("status") == "SYNCED"
                    else f"Offline fallback: {result.get('formula_count', 0)} cached formula(s)"
                ),
                details=result,
            )
            _emit_envelope(env, as_json, label="Trend")
            sys.exit(int(ExitCode.OK if ok else ExitCode.GENERAL_ERROR))
        if sub == "formulas":
            items = list_formulas(
                market=getattr(args, "market", None),
                formula_type=getattr(args, "type", None),
                aspect=getattr(args, "aspect", None),
                data_dir=cfg.data_dir,
            )
            env = CLIEnvelope(
                ok=True,
                status="OK",
                error_code=None,
                trace_id=trace_id,
                message=f"Listed {len(items)} TrendRadar formula(s)",
                details={"formulas": items, "count": len(items)},
            )
            _emit_envelope(env, as_json, label="Trend")
            sys.exit(int(ExitCode.OK))
        env = CLIEnvelope(
            ok=False,
            status="ERROR",
            error_code="UNKNOWN_TREND_SUBCOMMAND",
            trace_id=trace_id,
            message=f"Unknown trend subcommand: {sub}",
            details={},
        )
        _emit_envelope(env, as_json, label="Trend")
        sys.exit(int(ExitCode.CLI_OR_THROTTLE))
    except TrendValidationError as exc:
        env = CLIEnvelope(
            ok=False,
            status="ERROR",
            error_code="TREND_INVALID",
            trace_id=trace_id,
            message=str(exc),
            details={},
        )
        _emit_envelope(env, as_json, label="Trend")
        sys.exit(int(ExitCode.GENERAL_ERROR))
    except TrendFetchError as exc:
        env = CLIEnvelope(
            ok=False,
            status="ERROR",
            error_code="TREND_UNAVAILABLE",
            trace_id=trace_id,
            message=str(exc),
            details={},
        )
        _emit_envelope(env, as_json, label="Trend")
        sys.exit(int(ExitCode.GENERAL_ERROR))
    except (FileNotFoundError, ValueError) as exc:
        env = CLIEnvelope(
            ok=False,
            status="ERROR",
            error_code="INVALID_INPUT_OR_NOT_FOUND",
            trace_id=trace_id,
            message=str(exc),
            details={},
        )
        _emit_envelope(env, as_json, label="Trend")
        sys.exit(int(ExitCode.GENERAL_ERROR))


def _build_trend_parser(subparsers: Any) -> None:
    tr_root = subparsers.add_parser("trend", help="Sync and list TrendRadar short-video formulas")
    tr_sub = tr_root.add_subparsers(dest="trend_cmd", required=True)

    p_sync = tr_sub.add_parser("sync", help="Fetch formulas.json into local SQLite (offline fallback)")
    p_sync.add_argument("--url", type=str, default=None, help="Override TrendRadar formulas.json URL")
    p_sync.add_argument("--input", type=str, default=None, help="Local formulas.json path (skip network)")
    p_sync.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_list = tr_sub.add_parser("formulas", help="List cached TrendRadar formulas")
    p_list.add_argument("--market", type=str, default=None, help="Market filter: JP, KR, ID, US, CN, GLOBAL")
    p_list.add_argument(
        "--type",
        type=str,
        default=None,
        choices=["evergreen_upgrade", "current", "out_of_box"],
        help="Formula type filter",
    )
    p_list.add_argument("--aspect", choices=["9:16", "16:9"], default=None, help="Aspect filter")
    p_list.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")


def cmd_studio(args: argparse.Namespace) -> None:
    trace_id = _new_trace_id()
    as_json = bool(getattr(args, "json", False))
    sub = getattr(args, "studio_cmd", None)

    handlers = {
        "presets": _studio_presets,
        "catalog": _studio_catalog,
        "hooks": _studio_hooks,
        "brief": _studio_brief,
        "lint": _studio_lint,
        "step": _studio_step,
        "render": _studio_render,
        "verify-media": _studio_verify_media,
        "qc": _studio_qc,
        "deliver": _studio_deliver,
        "clip": _studio_clip,
        "list": _studio_list,
        "show": _studio_show,
        "export-prompt": _studio_export_prompt,
        "research": _studio_research,
        "growth": _studio_growth,
        "learn": _studio_learn,
        "rules": _studio_rules,
        "publish": _studio_publish,
        "iterate": _studio_iterate,
        "critic": _studio_critic,
    }
    fn = handlers.get(sub)
    if fn is None:
        env = CLIEnvelope(
            ok=False,
            status="ERROR",
            error_code="UNKNOWN_STUDIO_SUBCOMMAND",
            trace_id=trace_id,
            message=f"Unknown studio subcommand: {sub}",
            details={},
        )
        _emit_envelope(env, as_json, label="Studio")
        sys.exit(int(ExitCode.CLI_OR_THROTTLE))

    try:
        rc = fn(args, trace_id)
        sys.exit(rc)
    except PermissionError as exc:
        env = CLIEnvelope(
            ok=False,
            status="SECURITY_VIOLATION",
            error_code="SECURITY_VIOLATION",
            trace_id=trace_id,
            message=str(exc),
            details={},
        )
        _emit_envelope(env, as_json, label="Studio")
        sys.exit(int(ExitCode.SECURITY_VIOLATION))
    except (FileNotFoundError, KeyError, ValueError) as exc:
        env = CLIEnvelope(
            ok=False,
            status="ERROR",
            error_code="INVALID_INPUT_OR_NOT_FOUND",
            trace_id=trace_id,
            message=str(exc),
            details={},
        )
        _emit_envelope(env, as_json, label="Studio")
        sys.exit(int(ExitCode.GENERAL_ERROR))
    except RuntimeError as exc:
        env = CLIEnvelope(
            ok=False,
            status="ERROR",
            error_code="STUDIO_RUNTIME_ERROR",
            trace_id=trace_id,
            message=str(exc),
            details={},
        )
        _emit_envelope(env, as_json, label="Studio")
        sys.exit(int(ExitCode.MEDIA_RENDER_OR_QA_FAILED))


def _build_studio_parser(subparsers: Any) -> None:
    st_root = subparsers.add_parser("studio", help="Creator Studio pipeline (brief, lint, step, render, clip, deliver)")
    st_sub = st_root.add_subparsers(dest="studio_cmd", required=True)

    p_presets = st_sub.add_parser("presets", help="List style and character presets")
    p_presets.add_argument("--kind", choices=["style", "character"], default=None, help="Filter by preset kind")
    p_presets.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_cat = st_sub.add_parser("catalog", help="Browse open-reference wardrobe, locations, weather, or remix")
    p_cat.add_argument("--wardrobe", action="store_true", help="Show wardrobe catalog")
    p_cat.add_argument("--locations", action="store_true", help="Show locations catalog")
    p_cat.add_argument("--weather", action="store_true", help="Show weather & atmosphere catalog")
    p_cat.add_argument("--region", type=str, default=None, help="Filter wardrobe by region")
    p_cat.add_argument("--category", type=str, default=None, help="Filter locations by category")
    p_cat.add_argument("--tag", type=str, default=None, help="Filter wardrobe by use-case tag")
    p_cat.add_argument("--surprise", action="store_true", help="Suggest a cross-region creative remix")
    p_cat.add_argument("--wild", action="store_true", help="Bias remix toward hidden-gem or surreal locations")
    p_cat.add_argument("--seed", type=int, default=None, help="Deterministic seed for remix")
    p_cat.add_argument("--save-custom-json", type=str, default=None, help="Save custom item JSON into custom_catalog.json")
    p_cat.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_hooks = st_sub.add_parser("hooks", help="Select bilingual hook formulas")
    p_hooks.add_argument("--category", type=str, default=None, help="Hook category filter")
    p_hooks.add_argument("--funnel", type=str, default=None, help="Funnel filter")
    p_hooks.add_argument("--lang", choices=["id", "en"], default="id", help="Hook template language")
    p_hooks.add_argument("--topic", type=str, default="", help="Topic text for keyword overlap ranking")
    p_hooks.add_argument("--exclude", type=str, default="", help="Comma-separated hook IDs to exclude")
    p_hooks.add_argument("--limit", type=int, default=3, help="Max hooks to return")
    p_hooks.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_brief = st_sub.add_parser("brief", help="Compile and QA-lint an episode brief")
    p_brief.add_argument("--prompt", type=str, default=None, help="Plain topic prompt (offline fallback)")
    p_brief.add_argument("--spec-file", type=str, default=None, help="Host-LLM structured JSON spec file")
    p_brief.add_argument("--id", type=str, default=None, help="Episode slug ID")
    p_brief.add_argument("--style", type=str, default=None, help="Style preset ID")
    p_brief.add_argument("--character", type=str, default=None, help="Character preset ID")
    p_brief.add_argument("--aspect", choices=["9:16", "16:9"], default=None, help="Video aspect ratio")
    p_brief.add_argument("--duration", type=int, default=30, help="Target duration in seconds")
    p_brief.add_argument("--mode", choices=["hybrid_ai", "programmatic"], default="hybrid_ai", help="Asset mode")
    p_brief.add_argument("--lang", choices=["auto", "id", "en"], default="auto", help="Language selection")
    p_brief.add_argument("--audio", type=str, default=None, help="Optional pre-staged speech audio path")
    p_brief.add_argument("--wardrobe", type=str, default=None, help="Wardrobe catalog ID or freeform styling text")
    p_brief.add_argument("--location", type=str, default=None, help="Location catalog ID or freeform setting text")
    p_brief.add_argument("--weather", type=str, default=None, help="Weather catalog ID or freeform lighting/atmosphere")
    p_brief.add_argument("--twist", type=str, default=None, help="Custom surreal/creative twist text or ID")
    p_brief.add_argument("--surprise", action="store_true", help="Auto-mix open-reference wardrobe, location, and weather")
    p_brief.add_argument("--wild", action="store_true", help="Prefer surreal or hidden-gem locations when remixing")
    p_brief.add_argument("--seed", type=int, default=None, help="Optional deterministic seed for --surprise/--wild")
    p_brief.add_argument("--save-custom-json", type=str, default=None, help="JSON item to persist in custom_catalog.json")
    p_brief.add_argument("--export-prompts", action="store_true", help="Write prompts_external.json")
    p_brief.add_argument(
        "--objective",
        choices=["follows", "replies", "leads", "clicks", "watch_complete", "saves"],
        default=None,
        help="Bind one measurable conversion objective",
    )
    p_brief.add_argument("--strict-critic", action="store_true", help="Fail brief when critic finds ERROR issues")
    p_brief.add_argument("--formula", type=str, default=None, help="TrendRadar formula id, e.g. F03")
    p_brief.add_argument("--market", type=str, default=None, help="TrendRadar market filter: JP, KR, ID, US, CN, GLOBAL")
    p_brief.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_lint = st_sub.add_parser("lint", help="Run QA-01..QA-15 lint on an existing episode")
    p_lint.add_argument("episode_id", type=str, help="Episode ID")
    p_lint.add_argument("--strict-growth", action="store_true", help="Promote GROWTH-01..03 advisories to ERROR")
    p_lint.add_argument("--record-failures", action="store_true", help="Record QA ERROR findings as learned rules")
    p_lint.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_step = st_sub.add_parser("step", help="Advance episode state machine through assets, render, QA, and delivery")
    p_step.add_argument("--episode", type=str, required=True, help="Episode ID")
    p_step.add_argument("--audio", type=str, default=None, help="Optional speech audio path")
    p_step.add_argument("--force-720p", action="store_true", help="Force 720p render profile")
    p_step.add_argument("--reconcile-fallback", action="store_true", help="Fallback missing host images to local cards")
    p_step.add_argument("--mark-refused", type=str, default="", help="Comma-separated scene IDs refused by safety filter")
    p_step.add_argument("--dest-dir", type=str, default=None, help="Override delivery destination root")
    p_step.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_render = st_sub.add_parser("render", help="Render and verify an episode without auto-delivery")
    p_render.add_argument("episode_id", type=str, help="Episode ID")
    p_render.add_argument("--audio", type=str, default=None, help="Optional speech audio path")
    p_render.add_argument("--force-720p", action="store_true", help="Force 720p render profile")
    p_render.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_vmedia = st_sub.add_parser("verify-media", help="Run fail-closed rendered video QA and contact sheet check")
    p_vmedia.add_argument("target", type=str, help="Target .mp4 path")
    p_vmedia.add_argument("--audio-mode", choices=["speech", "lavfi_ambient"], default="lavfi_ambient", help="Loudness band")
    p_vmedia.add_argument("--sheet-out", type=str, default=None, help="Optional 6-tile contact sheet output path")
    p_vmedia.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_qc = st_sub.add_parser("qc", help="Run fail-closed UGC/affiliate video pre-post QC gate")
    p_qc.add_argument("--manifest", type=str, required=True, help="Path to UGC QC JSON manifest")
    p_qc.add_argument("--ass", type=str, default=None, help="Optional ASS subtitle file path")
    p_qc.add_argument("--srt", type=str, default=None, help="Optional SRT subtitle file path")
    p_qc.add_argument("--caption", type=str, default=None, help="Optional post caption text")
    p_qc.add_argument("--ocr-frames-dir", type=str, default=None, help="Optional frames directory for Tesseract OCR")
    p_qc.add_argument(
        "--platform",
        choices=["tiktok", "instagram", "facebook", "youtube_shorts"],
        default=None,
        help="Override target platform safe zone",
    )
    p_qc.add_argument("--output", type=str, default=None, help="Optional output JSON report path")
    p_qc.add_argument(
        "--confirm-manual-visual",
        action="store_true",
        help="Confirm manual visual check when OCR is unavailable/skipped",
    )
    p_qc.add_argument("--product-ref", type=str, default=None, help="Optional official product reference JSON path")
    p_qc.add_argument(
        "--require-product-ref",
        action="store_true",
        help="Require a valid official product reference and run product anatomy QC",
    )
    p_qc.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_deliv = st_sub.add_parser("deliver", help="Atomically deliver verified episode artifacts and attest in FactGate")
    p_deliv.add_argument("episode_id", type=str, help="Episode ID")
    p_deliv.add_argument("--dest-dir", type=str, default=None, help="Override delivery destination root")
    p_deliv.add_argument("--qc-manifest", type=str, default=None, help="Optional UGC QC manifest to gate delivery")
    p_deliv.add_argument("--product-ref", type=str, default=None, help="Optional official product reference JSON path for --qc-manifest")
    p_deliv.add_argument(
        "--confirm-manual-visual",
        action="store_true",
        help="Confirm manual visual check for optional --qc-manifest gate",
    )
    p_deliv.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_clip = st_sub.add_parser("clip", help="Score and optionally extract 5D EDL Shorts from long-form video")
    p_clip.add_argument("--source", type=str, required=True, help="Source video path")
    p_clip.add_argument("--transcript", type=str, default=None, help="Optional .srt/.vtt/.json transcript path")
    p_clip.add_argument("--extract", action="store_true", help="Extract, verify, and deliver top-K clips")
    p_clip.add_argument("--top-k", type=int, default=3, help="Number of top non-overlapping clips")
    p_clip.add_argument("--aspect", choices=["9:16", "16:9"], default="9:16", help="Target aspect ratio")
    p_clip.add_argument("--reframe", choices=["pillarbox", "crop"], default=None, help="Reframing mode (default: crop)")
    p_clip.add_argument(
        "--allow-letterbox",
        action="store_true",
        help="Allow blurry 16:9-in-9:16 letterbox padding (default: full-bleed crop)",
    )
    p_clip.add_argument("--force-720p", action="store_true", help="Force 720p extraction profile")
    p_clip.add_argument("--dest-dir", type=str, default=None, help="Override delivery destination root")
    _add_clip_packaging_args(p_clip)
    p_clip.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_list = st_sub.add_parser("list", help="List studio episodes")
    p_list.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_show = st_sub.add_parser("show", help="Show full episode.json payload")
    p_show.add_argument("episode_id", type=str, help="Episode ID")
    p_show.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_exp = st_sub.add_parser(
        "export-prompt",
        help="Export external scene prompts or 7-block single-clip video-gen prompt",
    )
    p_exp.add_argument("episode_id", type=str, help="Episode ID")
    p_exp.add_argument(
        "--format",
        choices=["external", "single-clip"],
        default="external",
        help="Prompt export format (default: external)",
    )
    p_exp.add_argument(
        "--framing",
        choices=["standard", "faceless_topdown"],
        default="standard",
        help="Framing mode for single-clip export",
    )
    p_exp.add_argument("--product", type=str, default="", help="Featured product description")
    p_exp.add_argument("--dimension-spec", type=str, default="", help="Real-world product dimensions")
    p_exp.add_argument("--voice", type=str, default="", help="Consistent presenter voice profile")
    p_exp.add_argument("--character-ref", type=str, default=None, help="Character reference asset path or URL")
    p_exp.add_argument("--product-ref", type=str, default=None, help="Product reference asset path or URL")
    p_exp.add_argument("--dimension-ref", type=str, default=None, help="Dimension reference asset path or URL")
    p_exp.add_argument("--max-duration", type=float, default=30.0, help="Single-clip duration cap in seconds")
    p_exp.add_argument("--strict-cap", action="store_true", help="Exit 12 if total duration exceeds max-duration")
    p_exp.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_res = st_sub.add_parser(
        "research",
        help="Analyze offline CSV/JSON creative research, score 0..8, build 3x9 hook matrix, and emit brief draft",
    )
    p_res.add_argument("--input", type=str, required=True, help="Path to local CSV or JSON research export")
    p_res.add_argument("--niche", type=str, required=True, help="Target product or content niche")
    p_res.add_argument("--product-facts", type=str, default="", help="Verified product facts for proof_evidence")
    p_res.add_argument("--lang", choices=["auto", "id", "en"], default="auto", help="Target output language")
    p_res.add_argument("--top-winners", type=int, default=12, help="Number of top-scored winners to return")
    p_res.add_argument("--emit-spec", type=str, default=None, help="Optional output path for studio brief spec draft")
    p_res.add_argument("--angle", type=int, choices=[1, 2, 3], default=1, help="3x9 matrix angle index (1..3)")
    p_res.add_argument(
        "--framing",
        choices=["standard", "faceless_topdown"],
        default="standard",
        help="Framing mode for emitted spec draft",
    )
    p_res.add_argument("--persist-memory", action="store_true", help="Store research summary in MemoryStore (14d TTL)")
    p_res.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_growth = st_sub.add_parser("growth", help="Creator growth diagnostics (hook, compliance, retention, outlier, triage, evidence, experiment)")
    g_sub = p_growth.add_subparsers(dest="growth_cmd", required=True)

    g_hook = g_sub.add_parser("hook", help="Score bilingual short-form hook anti-patterns")
    g_hook.add_argument("--text", type=str, required=True, help="Hook text to evaluate")
    g_hook.add_argument("--lang", choices=["id", "en"], default="id", help="Hook language")
    g_hook.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    g_comp = g_sub.add_parser("compliance", help="Audit copy for policy, regulatory, shadowban, and affiliate disclosure")
    g_comp.add_argument("--text", type=str, required=True, help="Copy text to audit")
    g_comp.add_argument("--category", type=str, default="general", help="Category (general, skincare, health, finance, supplement, affiliate)")
    g_comp.add_argument("--affiliate", action="store_true", help="Force affiliate disclosure check")
    g_comp.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    g_ret = g_sub.add_parser("retention", help="Analyze audience retention CSV for steepest drop-offs")
    g_ret.add_argument("--csv", type=str, required=True, help="Path to local retention CSV")
    g_ret.add_argument("--transcript", type=str, default=None, help="Optional JSON transcript path")
    g_ret.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    g_out = g_sub.add_parser("outlier", help="Compute per-account median-normalized breakout outliers")
    g_out.add_argument("--csv", type=str, required=True, help="Path to local views CSV")
    g_out.add_argument("--min-ratio", type=float, default=2.0, help="Minimum breakout ratio threshold")
    g_out.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    g_tri = g_sub.add_parser("triage", help="Calculate deterministic weighted idea triage rubric")
    g_tri.add_argument("--spec-file", type=str, required=True, help="JSON file containing scores dict")
    g_tri.add_argument("--goal", choices=["make_money", "open_source", "fun"], default="make_money", help="Rubric weighting goal")
    g_tri.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    g_ev = g_sub.add_parser("evidence", help="Evidence-graded short-form myth scan (QA-SF03) + brief QA-SF01..08")
    g_ev.add_argument("--text", type=str, default="", help="Copy text to scan for myth claims")
    g_ev.add_argument("--spec-file", type=str, default=None, help="JSON short-form brief to QA-lint")
    g_ev.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    g_exp = g_sub.add_parser("experiment", help="Paired-block A/B/C experiment decision (Wilcoxon, 15-25 pairs)")
    g_exp.add_argument("--spec-file", type=str, required=True, help="JSON {experiment_id, pairs:[{pair_id,a,b}]}")
    g_exp.add_argument("--experiment", choices=["A", "B", "C"], default=None, help="Experiment id override")
    g_exp.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_learn = st_sub.add_parser("learn", help="Record a failed hook, QA miss, or critic rejection as a reusable rule")
    p_learn.add_argument("--source", choices=["hook_fail", "qa_miss", "critic_reject"], required=True, help="Failure source")
    p_learn.add_argument("--rule", type=str, required=True, help="Reusable rule text")
    p_learn.add_argument("--pattern", type=str, default="", help="Optional match pattern or rule id")
    p_learn.add_argument("--topic", type=str, default="", help="Topic tags for later brief/review matching")
    p_learn.add_argument("--severity", choices=["WARN", "ERROR"], default="WARN", help="Rule severity")
    p_learn.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_rules = st_sub.add_parser("rules", help="List learned rules, optionally ranked by topic overlap")
    p_rules.add_argument("--topic", type=str, default="", help="Topic text used to rank relevant rules")
    p_rules.add_argument("--source", choices=["hook_fail", "qa_miss", "critic_reject"], default=None, help="Filter by source")
    p_rules.add_argument("--limit", type=int, default=20, help="Max rules to return")
    p_rules.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_pub = st_sub.add_parser("publish", help="Record post-publish metrics and rank converting hooks")
    pub_sub = p_pub.add_subparsers(dest="publish_cmd", required=True)
    p_pub_rec = pub_sub.add_parser("record", help="Record views vs follows/replies/leads/clicks for one post")
    p_pub_rec.add_argument("--hook", type=str, required=True, help="Hook formula ID, e.g. H01")
    p_pub_rec.add_argument("--format", type=str, required=True, help="Content format, e.g. 9:16")
    p_pub_rec.add_argument("--views", type=int, required=True, help="Total views")
    p_pub_rec.add_argument("--empty-views", type=int, default=None, help="Views with no conversion action")
    p_pub_rec.add_argument("--follows", type=int, default=0, help="Follow conversions")
    p_pub_rec.add_argument("--replies", type=int, default=0, help="Meaningful reply conversions")
    p_pub_rec.add_argument("--leads", type=int, default=0, help="Lead conversions")
    p_pub_rec.add_argument("--clicks", type=int, default=0, help="Click conversions")
    p_pub_rec.add_argument("--episode", type=str, default="", help="Optional episode ID")
    p_pub_rec.add_argument("--platform", type=str, default="", help="Optional platform name")
    p_pub_rec.add_argument(
        "--objective",
        choices=["follows", "replies", "leads", "clicks", "watch_complete", "saves"],
        default=None,
        help="Bound objective for this post",
    )
    p_pub_rec.add_argument("--post-id", type=str, default=None, help="Optional stable post ID")
    p_pub_rec.add_argument("--formula", type=str, default="", help="TrendRadar formula id used on the post")
    p_pub_rec.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")
    p_pub_top = pub_sub.add_parser("top", help="Rank hooks by conversion rate, ignoring empty-view vanity")
    p_pub_top.add_argument("--limit", type=int, default=5, help="Max hooks to return")
    p_pub_top.add_argument("--format", type=str, default=None, help="Optional format filter")
    p_pub_top.add_argument(
        "--objective",
        choices=["follows", "replies", "leads", "clicks", "watch_complete", "saves"],
        default=None,
        help="Optional objective filter",
    )
    p_pub_top.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")
    p_pub_list = pub_sub.add_parser("list", help="List recorded publish metric rows")
    p_pub_list.add_argument("--hook", type=str, default=None, help="Optional hook ID filter")
    p_pub_list.add_argument("--format", type=str, default=None, help="Optional format filter")
    p_pub_list.add_argument("--limit", type=int, default=50, help="Max rows")
    p_pub_list.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_iter = st_sub.add_parser("iterate", help="Rebuild a parent episode into a sharper linked V2")
    p_iter.add_argument("--episode", type=str, required=True, help="Parent episode ID")
    p_iter.add_argument("--id", type=str, default=None, help="Optional child episode ID")
    p_iter.add_argument(
        "--objective",
        choices=["follows", "replies", "leads", "clicks", "watch_complete", "saves"],
        default=None,
        help="Override or bind the measurable objective",
    )
    p_iter.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")

    p_crit = st_sub.add_parser("critic", help="Single-objective anti-slop critic for an existing episode")
    p_crit.add_argument("episode", type=str, help="Episode ID")
    p_crit.add_argument(
        "--objective",
        choices=["follows", "replies", "leads", "clicks", "watch_complete", "saves"],
        default=None,
        help="Override bound objective",
    )
    p_crit.add_argument("--strict", action="store_true", help="Treat critic findings as ERROR")
    p_crit.add_argument("--record", action="store_true", default=True, help="Record critic findings as learned rules")
    p_crit.add_argument("--no-record", action="store_false", dest="record", help="Do not record critic findings")
    p_crit.add_argument("--json", action="store_true", help="Output CLIEnvelope JSON")


def cmd_onboard(args: argparse.Namespace) -> None:
    from core.config import load_config
    from studio.onboarding import (
        apply_onboarding_step,
        check_onboarding_state,
        ingest_self_photo,
        quick_roll_character,
        skip_onboarding,
    )

    cfg = load_config()
    eff_home = Path(args.home_dir).resolve() if getattr(args, "home_dir", None) else Path.home().resolve()
    as_json = bool(getattr(args, "json", False))

    try:
        if getattr(args, "skip", False):
            res = skip_onboarding(cfg)
        elif getattr(args, "quick_roll", None):
            if not getattr(args, "name", None):
                raise ValueError("--quick-roll requires --name")
            res = quick_roll_character(
                cfg,
                archetype=args.quick_roll,
                name=args.name,
                visual_mode=args.mode or "photorealistic_fictional",
                slug=args.slug,
                wardrobe=args.wardrobe,
                location=args.location,
                weather=args.weather,
            )
        elif getattr(args, "ingest_photo", None):
            if not getattr(args, "slug", None):
                raise ValueError("--ingest-photo requires --slug")
            res = ingest_self_photo(cfg, slug=args.slug, source_path=Path(args.ingest_photo))
        elif getattr(args, "step", None) is not None:
            payload: Dict[str, Any] = {}
            if getattr(args, "input_json", None):
                parsed = json.loads(args.input_json)
                if not isinstance(parsed, dict):
                    raise ValueError("--input-json must decode to a JSON object")
                payload = parsed
            if getattr(args, "name", None) and "name" not in payload:
                payload["name"] = args.name
            if getattr(args, "slug", None) and "slug" not in payload:
                payload["slug"] = args.slug
            if getattr(args, "wardrobe", None) and "wardrobe" not in payload:
                payload["wardrobe"] = args.wardrobe
            if getattr(args, "location", None) and "location" not in payload:
                payload["location"] = args.location
            if getattr(args, "weather", None) and "weather" not in payload:
                payload["weather"] = args.weather
            if args.mode is not None and "visual_mode" not in payload:
                payload["visual_mode"] = args.mode
            res = apply_onboarding_step(cfg, home_dir=eff_home, step=int(args.step), payload=payload)
        else:
            res = check_onboarding_state(cfg, home_dir=eff_home)

        if as_json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"=== Muse7-Agency Onboarding ({res.get('state', 'OK')}) ===")
            print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(0)
    except (ValueError, FileNotFoundError, PermissionError, RuntimeError) as exc:
        if str(exc).startswith("CAPTCHA_GATE_DETECTED:"):
            err_payload = {
                "ok": False,
                "status": "BLOCKED_CAPTCHA",
                "error_code": "BLOCKED_CAPTCHA",
                "error": str(exc),
            }
            if as_json:
                print(json.dumps(err_payload, indent=2, ensure_ascii=False))
            else:
                print(f"[BLOCKED_CAPTCHA] {exc}", file=sys.stderr)
            sys.exit(int(ExitCode.POLICY_OR_DEAD_END))
        err_payload = {"ok": False, "error": str(exc)}
        if as_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)


def cmd_sosmed(args: argparse.Namespace) -> None:
    from tools.social_agent import caption_lint, detect, hookscore, humanize
    from tools import social_ops as ops

    db = Path(args.db) if getattr(args, "db", None) else None
    raw = args.text or ""
    if not raw and getattr(args, "input", None):
        raw = Path(args.input).read_text(encoding="utf-8")
    try:
        if args.action == "menu":
            res: Any = {
                "trigger": "/sosmed",
                "platforms": list(ops.ALL_PLATFORMS),
                "modes": [
                    "radar", "distro", "queue", "desk", "cuan", "proof",
                    "brief", "track", "ritual", "milestone", "export",
                    "caption", "humanize", "detect", "hookscore",
                    "short-video", "plan", "audit",
                ],
                "a5": ops.A5_NOTE,
            }
        elif args.action == "radar":
            kws = [k.strip() for k in (args.keywords or "").split(",") if k.strip()]
            res = ops.radar(ops.parse_signal_rows(raw), bar=args.bar, keywords=kws)
        elif args.action == "distro":
            plats = [p.strip() for p in (args.platforms or "").split(",") if p.strip()] or None
            res = (ops.distro_enqueue(raw, db_path=db, platforms=plats) if args.enqueue
                   else ops.distro(raw, platforms=plats))
        elif args.action == "queue":
            if args.op == "add":
                if not args.platform:
                    raise ValueError("--platform wajib untuk queue add")
                res = ops.queue_add(raw, args.platform, db_path=db)
            elif args.op == "due":
                res = ops.queue_list(due_only=True, db_path=db)
            elif args.op == "set":
                res = ops.queue_set_status(args.id, args.status, db_path=db)
            else:
                res = ops.queue_list(status=args.status or None, db_path=db)
        elif args.action == "desk":
            res = ops.desk_pack(raw, aspect=args.aspect, caption=args.caption,
                                alt_text=args.alt_text, title=args.title)
        elif args.action == "cuan":
            if args.op == "add":
                res = ops.cuan_add(args.name or raw, args.channel, intent=args.intent,
                                   notes=raw, db_path=db)
            elif args.op == "draft":
                res = ops.cuan_draft(args.id, db_path=db)
            elif args.op == "advance":
                res = ops.cuan_advance(args.id, db_path=db)
            elif args.op == "close":
                res = ops.cuan_close(args.id, status=args.status or "closed", db_path=db)
            elif args.op == "due":
                res = ops.cuan_due(db_path=db)
            else:
                res = ops.cuan_list(db_path=db)
        elif args.action == "proof":
            metrics = json.loads(args.metrics) if args.metrics else {}
            res = ops.proof_draft(raw, metrics=metrics, client=args.client)
        elif args.action in ("brief", "track", "ritual", "milestone", "export"):
            from tools import social_growth as growth
            if not getattr(args, "text", None):
                args.text = raw
            res = growth.dispatch(args.action, args, db_path=db)
        elif args.action == "caption":
            res = caption_lint(raw, platform=args.platform or "instagram")
        elif args.action == "humanize":
            res = humanize(raw)
        elif args.action == "detect":
            res = detect(raw)
        elif args.action == "hookscore":
            res = hookscore(raw.splitlines() or [raw])
        else:
            raise ValueError("unknown sosmed action: %s" % args.action)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "ERROR", "error": str(exc)}, ensure_ascii=False))
        sys.exit(2)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    sys.exit(0)


def cmd_ugc(args: argparse.Namespace) -> None:
    from core.config import load_config
    from studio.onboarding import build_ugc_hub, build_ugc_setup_entry
    from studio.presets import suggest_creative_remix
    from tools.capsule import export_capsule

    cfg = load_config()
    eff_home = Path(args.home_dir).resolve() if getattr(args, "home_dir", None) else Path.home().resolve()
    as_json = bool(getattr(args, "json", False))
    action = getattr(args, "action", "menu") or "menu"

    try:
        if action == "menu":
            res = build_ugc_hub(cfg, home_dir=eff_home)
        elif action == "setup":
            res = build_ugc_setup_entry(cfg, home_dir=eff_home)
        elif action == "wild":
            remix = suggest_creative_remix(
                wild=True,
                seed=getattr(args, "seed", None),
                data_dir=cfg.data_dir,
                assets_dir=cfg.assets_dir,
            )
            res = {"trigger": "/ugc wild", **remix}
        elif action == "adjustview":
            from studio.adjustview import build_adjustview_response

            raw_views = getattr(args, "views", None)
            view_list = [raw_views] if raw_views else None
            res = build_adjustview_response(
                cfg,
                character_slug=getattr(args, "character", None),
                pack=str(getattr(args, "pack", "starter") or "starter"),
                category=getattr(args, "category", None),
                view_ids=view_list,
                wave=int(getattr(args, "wave", 1)),
                aspect_ratio=str(getattr(args, "aspect", "9:16") or "9:16"),
                export_gallery=bool(getattr(args, "export_gallery", False)),
                home_dir=eff_home,
            )
        elif action == "testreview":
            from studio.testreview import build_testreview_response

            res = build_testreview_response(
                cfg,
                prompt=getattr(args, "prompt", None) or "",
                input_path=Path(args.input) if getattr(args, "input", None) else None,
                responses_file=Path(args.responses_file) if getattr(args, "responses_file", None) else None,
                embeddings_file=Path(args.embeddings_file) if getattr(args, "embeddings_file", None) else None,
                construct=str(getattr(args, "construct", "purchase_intent") or "purchase_intent"),
                lang=str(getattr(args, "lang", "id") or "id"),
                group_by=getattr(args, "group_by", None),
                temperature=float(getattr(args, "temperature", 1.0)),
                epsilon=float(getattr(args, "epsilon", 0.0)),
                export_report=bool(getattr(args, "export_report", False)),
                home_dir=eff_home,
            )
        elif action == "backup":
            passphrase = _resolve_capsule_passphrase(
                getattr(args, "passphrase_env", None),
                required=bool(getattr(args, "encrypt", False)),
            )
            cap = export_capsule(
                cfg,
                home_dir=eff_home,
                output_path=Path(args.output) if getattr(args, "output", None) else None,
                encrypt=bool(getattr(args, "encrypt", False)),
                passphrase=passphrase,
                redact_secrets=bool(getattr(args, "redact_secrets", False)),
            )
            res = {"trigger": "/ugc backup", **cap}
        else:
            raise ValueError(f"Unknown ugc action: {action}")

        if as_json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"=== Muse7-Agency UGC ({action}) ===")
            print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(0)
    except (ValueError, FileNotFoundError, PermissionError, RuntimeError) as exc:
        if str(exc).startswith("CAPTCHA_GATE_DETECTED:"):
            err_payload = {
                "ok": False,
                "status": "BLOCKED_CAPTCHA",
                "error_code": "BLOCKED_CAPTCHA",
                "error": str(exc),
            }
            if as_json:
                print(json.dumps(err_payload, indent=2, ensure_ascii=False))
            else:
                print(f"[BLOCKED_CAPTCHA] {exc}", file=sys.stderr)
            sys.exit(int(ExitCode.POLICY_OR_DEAD_END))
        err_payload = {"ok": False, "error": str(exc)}
        if as_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)


def _load_json_arg(raw: Optional[str]) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    text = str(raw).strip()
    if text.startswith("{") or text.startswith("["):
        parsed = json.loads(text)
    else:
        parsed = json.loads(Path(text).read_text(encoding="utf-8"))
    if isinstance(parsed, dict):
        return parsed
    raise ValueError("JSON argument must decode to an object")


def _print_json_cmd(res: Any, as_json: bool, label: str) -> None:
    payload = json.dumps(res, indent=2, ensure_ascii=False)
    if as_json:
        print(payload)
    else:
        print(f"=== Muse7-Agency {label} ===")
        print(payload)


def cmd_code_anim(args: argparse.Namespace) -> None:
    from studio.code_animation import (
        CodeAnimationError,
        default_scene_spec,
        produce_code_animation,
        validate_scene_spec,
    )

    as_json = bool(getattr(args, "json", False))
    try:
        spec_raw = _load_json_arg(getattr(args, "spec_file", None)) if getattr(args, "spec_file", None) else None
        if spec_raw is None:
            spec = default_scene_spec(
                str(getattr(args, "engine", None) or "kinetic_meme_2d"),
                title=str(getattr(args, "title", None) or "code animation"),
                duration_sec=float(getattr(args, "duration", 5.0) or 5.0),
                fps=int(getattr(args, "fps", 30) or 30),
                aspect=str(getattr(args, "aspect", None) or "9:16"),
                subject_image=getattr(args, "subject_image", None),
                mesh_url=getattr(args, "mesh", None),
                fisheye_strength=float(getattr(args, "fisheye", None) or 0.42),
            )
            words_file = getattr(args, "words_file", None)
            if words_file:
                spec["words"] = json.loads(Path(words_file).read_text(encoding="utf-8"))
                spec = validate_scene_spec(spec)
        else:
            if getattr(args, "engine", None):
                spec_raw["engine"] = args.engine
            if getattr(args, "subject_image", None):
                spec_raw["subject_image"] = args.subject_image
            if getattr(args, "mesh", None):
                spec_raw["mesh_url"] = args.mesh
            if getattr(args, "fisheye", None) is not None:
                spec_raw["fisheye_strength"] = args.fisheye
            words_file = getattr(args, "words_file", None)
            if words_file:
                spec_raw["words"] = json.loads(Path(words_file).read_text(encoding="utf-8"))
            spec = validate_scene_spec(spec_raw)
        res = produce_code_animation(
            spec,
            dest_dir=Path(args.dest_dir) if getattr(args, "dest_dir", None) else None,
            output_mp4=Path(args.output) if getattr(args, "output", None) else None,
            dry_run=bool(getattr(args, "dry_run", False)),
            keep_frames=bool(getattr(args, "keep_frames", False)),
        )
        _print_json_cmd(res, as_json, "CodeAnim")
        sys.exit(0 if res.get("ok") else 12)
    except CodeAnimationError as exc:
        err_payload = {"ok": False, "error": str(exc), "error_code": exc.error_code}
        _print_json_cmd(err_payload, as_json, "CodeAnim")
        sys.exit(12)
    except (ValueError, FileNotFoundError, PermissionError, RuntimeError, OSError, json.JSONDecodeError) as exc:
        err_payload = {"ok": False, "error": str(exc)}
        code = getattr(exc, "error_code", None) or getattr(exc, "code", None)
        if code:
            err_payload["error_code"] = str(code)
        _print_json_cmd(err_payload, as_json, "CodeAnim")
        sys.exit(1)


def cmd_remake(args: argparse.Namespace) -> None:
    from core.config import load_config
    from studio.remake import (
        build_remake_hub,
        plan_remake,
        produce_remake,
        remake_status,
        run_gates,
        search_sources,
    )
    from studio.source_dissect import RemakeClosedError, dissect_source_video

    cfg = load_config()
    as_json = bool(getattr(args, "json", False))
    action = getattr(args, "action", "menu") or "menu"
    try:
        if action == "menu":
            res: Any = build_remake_hub()
        elif action == "search":
            res = search_sources(
                query=getattr(args, "query", None),
                url=getattr(args, "url", None),
                source_file=Path(args.source_file) if getattr(args, "source_file", None) else None,
                market=getattr(args, "market", None),
                data_dir=cfg.data_dir,
            )
        elif action == "dissect":
            videos = [p for p in (getattr(args, "source_video", None) or []) if p]
            target = (
                videos[0]
                if videos
                else (getattr(args, "source_file", None) or getattr(args, "url", None))
            )
            if not target:
                raise ValueError("remake dissect requires --source-video, --file, or --url")
            dest = cfg.data_dir / "remake" / "dissect"
            dest.mkdir(parents=True, exist_ok=True)
            res = dissect_source_video(str(target), dest)
        elif action == "plan":
            source = _load_json_arg(getattr(args, "source_json", None))
            uses_s00 = bool(
                getattr(args, "uses_s00_assets", False) or getattr(args, "uses_assets", False)
            ) or None
            videos = [p for p in (getattr(args, "source_video", None) or []) if p]
            res = plan_remake(
                source,
                query=str(getattr(args, "query", None) or ""),
                url=getattr(args, "url", None),
                source_file=Path(args.source_file) if getattr(args, "source_file", None) else (
                    Path(videos[0]) if videos else None
                ),
                formula_id=getattr(args, "formula", None),
                market=getattr(args, "market", None),
                character_preset=getattr(args, "character", None),
                product_ref=getattr(args, "product_ref", None),
                uses_character_assets=uses_s00,
                uses_s00_assets=uses_s00,
                preserve_core=getattr(args, "preserve_core", None),
                allow_meta_content=bool(getattr(args, "allow_meta_content", False)),
                allow_static_slideshow=bool(getattr(args, "allow_static_slideshow", False)),
                production_route=getattr(args, "route", None),
                remake_fidelity=getattr(args, "fidelity", None),
                source_visual_spec=_load_json_arg(getattr(args, "source_visual_spec", None)),
                allow_unverified_source=bool(getattr(args, "allow_unverified_source", False)),
                force_stock_remix=bool(getattr(args, "force_stock_remix", False)),
                data_dir=cfg.data_dir,
                code_animation_engine=getattr(args, "engine", None),
            )
        elif action == "produce":
            plan = _load_json_arg(getattr(args, "plan_json", None))
            if plan is None:
                st = remake_status(cfg.data_dir)
                plan = st.get("plan") if isinstance(st.get("plan"), dict) else None
            videos = [Path(p) for p in (getattr(args, "source_video", None) or []) if p]
            res = produce_remake(
                plan,
                query=str(getattr(args, "query", None) or ""),
                url=getattr(args, "url", None),
                source_file=Path(args.source_file) if getattr(args, "source_file", None) else None,
                source_videos=videos or None,
                footage_dir=Path(args.footage_dir) if getattr(args, "footage_dir", None) else None,
                formula_id=getattr(args, "formula", None),
                market=getattr(args, "market", None),
                voiceover=Path(args.voiceover) if getattr(args, "voiceover", None) else None,
                transcript_path=Path(args.transcript) if getattr(args, "transcript", None) else None,
                hook_text=getattr(args, "hook_text", None),
                allow_static_slideshow=bool(getattr(args, "allow_static_slideshow", False)),
                production_route=getattr(args, "route", None),
                remake_fidelity=getattr(args, "fidelity", None),
                force_720p=bool(getattr(args, "force_720p", False)),
                dest_dir=Path(args.dest_dir) if getattr(args, "dest_dir", None) else None,
                data_dir=cfg.data_dir,
                allow_unmatched_broll=bool(getattr(args, "allow_unmatched_broll", False)),
                silent_ok=bool(getattr(args, "silent_ok", False)),
                bgm=Path(args.bgm) if getattr(args, "bgm", None) else None,
                clip_map=_load_json_arg(getattr(args, "clip_map", None)),
                allow_unverified_source=bool(getattr(args, "allow_unverified_source", False)),
                force_stock_remix=bool(getattr(args, "force_stock_remix", False)),
                allow_wikimedia_broll=bool(getattr(args, "allow_wikimedia_broll", False)),
                allow_letterbox=bool(getattr(args, "allow_letterbox", False)),
                source_visual_spec=_load_json_arg(getattr(args, "source_visual_spec", None)),
                code_animation_engine=getattr(args, "engine", None),
            )
        elif action == "gates":
            plan = _load_json_arg(getattr(args, "plan_json", None))
            if plan is None:
                st = remake_status(cfg.data_dir)
                plan = st.get("plan") if isinstance(st.get("plan"), dict) else None
            if not isinstance(plan, dict):
                raise ValueError("remake gates requires a plan (run remake plan first or pass --plan-json)")
            res = run_gates(
                plan,
                critic_report=_load_json_arg(getattr(args, "critic_json", None)),
                reviewtest_report=_load_json_arg(getattr(args, "reviewtest_json", None)),
                video_qa_report=_load_json_arg(getattr(args, "video_qa_json", None)),
                character_profile=_load_json_arg(getattr(args, "character_json", None)),
                mp4_path=Path(args.mp4) if getattr(args, "mp4", None) else None,
                data_dir=cfg.data_dir,
                allow_meta_content=True if getattr(args, "allow_meta_content", False) else None,
                allow_unverified_source=bool(getattr(args, "allow_unverified_source", False)),
                allow_letterbox=bool(getattr(args, "allow_letterbox", False)),
                silent_ok=bool(getattr(args, "silent_ok", False)),
            )
        elif action == "status":
            res = remake_status(cfg.data_dir)
        else:
            raise ValueError(f"unknown remake action: {action}")
        _print_json_cmd(res, as_json, f"Remake ({action})")
        if isinstance(res, dict) and res.get("ok") is False:
            sys.exit(1)
        sys.exit(0)
    except (ValueError, FileNotFoundError, PermissionError, RuntimeError, OSError, json.JSONDecodeError) as exc:
        if str(exc).startswith("CAPTCHA_GATE_DETECTED:"):
            err_payload = {
                "ok": False,
                "status": "BLOCKED_CAPTCHA",
                "error_code": "BLOCKED_CAPTCHA",
                "error": str(exc),
            }
            _print_json_cmd(err_payload, as_json, "Remake")
            sys.exit(int(ExitCode.POLICY_OR_DEAD_END))
        err_payload = {"ok": False, "error": str(exc)}
        code = getattr(exc, "error_code", None) or getattr(exc, "code", None)
        if code:
            err_payload["error_code"] = str(code)
        if as_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)


def cmd_clip(args: argparse.Namespace) -> None:
    from core.config import load_config
    from studio.onboarding import build_clipper_sosmed_hub

    cfg = load_config()
    as_json = bool(getattr(args, "json", False))
    eff_home = Path(args.home_dir).resolve() if getattr(args, "home_dir", None) else Path.home().resolve()
    try:
        if getattr(args, "source", None):
            from studio.edl_clipper import clip_video
            from tools.social_ops import A5_NOTE

            clip_res = clip_video(
                source_path=Path(args.source),
                transcript_path=Path(args.transcript) if getattr(args, "transcript", None) else None,
                extract=bool(getattr(args, "extract", False)),
                top_k=int(getattr(args, "top_k", 3) or 3),
                aspect_ratio=getattr(args, "aspect", None) or "9:16",
                allow_letterbox=bool(getattr(args, "allow_letterbox", False)),
                **_clip_packaging_kwargs(args),
            )
            hub = build_clipper_sosmed_hub(cfg, home_dir=eff_home)
            res = {
                **clip_res,
                "trigger": "/clip",
                "sosmed_command": hub["sosmed_command"],
                "a5": A5_NOTE,
                "stage_c_notes": hub["stage_c_notes"],
                "creative_gates": clip_res.get("creative_gates") or hub.get("creative_gates"),
                "preserve_raw_delivery": True,
            }
            _print_json_cmd(res, as_json, "Clip")
            sys.exit(0 if clip_res.get("ok") else int(clip_res.get("exit_code") or 1))
        res = build_clipper_sosmed_hub(cfg, home_dir=eff_home)
        _print_json_cmd(res, as_json, "Clip")
        sys.exit(0)
    except (ValueError, FileNotFoundError, PermissionError, RuntimeError, OSError) as exc:
        err_payload = {"ok": False, "error": str(exc)}
        if as_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)


def _resolve_capsule_passphrase(passphrase_env: Optional[str], required: bool = False) -> Optional[str]:
    if passphrase_env:
        val = os.environ.get(passphrase_env)
        if not val:
            raise ValueError(f"Environment variable {passphrase_env!r} is empty or unset")
        return val
    val = os.environ.get("MUSE7_CAPSULE_PASSPHRASE")
    if required and not val:
        raise ValueError(
            "Passphrase required: provide --passphrase-env <ENV_VAR> or set MUSE7_CAPSULE_PASSPHRASE"
        )
    return val or None


def cmd_capsule(args: argparse.Namespace) -> None:
    from core.config import load_config
    from tools.capsule import export_capsule, import_capsule, inspect_capsule

    cfg = load_config()
    as_json = bool(getattr(args, "json", False))
    sub = getattr(args, "capsule_cmd", None)
    try:
        if sub == "export":
            eff_home = Path(args.home_dir).resolve() if getattr(args, "home_dir", None) else Path.home().resolve()
            passphrase = _resolve_capsule_passphrase(
                getattr(args, "passphrase_env", None),
                required=bool(getattr(args, "encrypt", False)),
            )
            res = export_capsule(
                cfg,
                home_dir=eff_home,
                output_path=Path(args.output) if args.output else None,
                encrypt=bool(args.encrypt),
                passphrase=passphrase,
                redact_secrets=bool(args.redact_secrets),
            )
        elif sub == "inspect":
            passphrase = _resolve_capsule_passphrase(getattr(args, "passphrase_env", None), required=False)
            res = inspect_capsule(Path(args.path), config=cfg, passphrase=passphrase)
        elif sub == "import":
            eff_home = Path(args.home_dir).resolve() if getattr(args, "home_dir", None) else Path.home().resolve()
            passphrase = _resolve_capsule_passphrase(getattr(args, "passphrase_env", None), required=False)
            res = import_capsule(
                cfg,
                home_dir=eff_home,
                capsule_path=Path(args.path),
                mode=args.mode,
                passphrase=passphrase,
            )
        else:
            raise ValueError(f"Unknown capsule subcommand: {sub}")

        if as_json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"=== Muse7-Agency Capsule ({sub}) ===")
            print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(0)
    except (ValueError, FileNotFoundError, PermissionError, RuntimeError) as exc:
        if str(exc).startswith("CAPTCHA_GATE_DETECTED:"):
            err_payload = {
                "ok": False,
                "status": "BLOCKED_CAPTCHA",
                "error_code": "BLOCKED_CAPTCHA",
                "error": str(exc),
            }
            if as_json:
                print(json.dumps(err_payload, indent=2, ensure_ascii=False))
            else:
                print(f"[BLOCKED_CAPTCHA] {exc}", file=sys.stderr)
            sys.exit(int(ExitCode.POLICY_OR_DEAD_END))
        err_payload = {"ok": False, "error": str(exc)}
        if as_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    """Entrypoint for Muse7-Agency Unified CLI."""
    parser = argparse.ArgumentParser(description="Muse7-Agency Control CLI")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    subparsers.add_parser("init", help="Initialize Muse7-Agency data directories and schemas").add_argument(
        "--json", action="store_true", help="Output in JSON"
    )

    st_parser = subparsers.add_parser("status", help="Check system resources, capabilities, and memory stats")
    st_parser.add_argument("--json", action="store_true", help="Output in JSON")

    subparsers.add_parser("govern", help="Evaluate governor policy decision")

    rt_parser = subparsers.add_parser("route", help="Route query to relevant skill using BM25 and synonyms")
    rt_parser.add_argument("query", type=str, help="Routing query")
    rt_parser.add_argument("--top", type=int, default=5, help="Top K results")
    rt_parser.add_argument("--installed-only", action="store_true", help="Search only installed skills")
    rt_parser.add_argument("--catalog-only", action="store_true", help="Search only catalog skills")
    rt_parser.add_argument("--json", action="store_true", help="Output in JSON")
    rt_parser.add_argument("--envelope", action="store_true", help="Wrap JSON output in CLIEnvelope")

    rg_parser = subparsers.add_parser("run-gated", help="Run command under taint guard, resource governor, and factgate")
    rg_parser.add_argument("--task-key", type=str, required=True, help="Task key for dead-end tracking")
    rg_parser.add_argument("--evidence-id", type=str, help="Evidence ledger ID")
    rg_parser.add_argument("--timeout", type=float, default=None, help="Timeout in seconds (defaults to worker_timeout_s)")
    rg_parser.add_argument("--bwrap", action="store_true", help="Run inside bwrap sandbox wrapper")
    rg_parser.add_argument("--watch", nargs="*", help="Watched files for FactGate SHA-256 witness")
    rg_parser.add_argument("cmd_args", nargs=argparse.REMAINDER, help="Command to execute")

    rp_parser = subparsers.add_parser("reap", help="Run resource reaper (orphans, tmp, gc, swap delta)")
    rp_parser.add_argument("--prune-memory", action="store_true", help="Prune expired memory entries")
    rp_parser.add_argument("--compact-sessions", action="store_true", help="Compact older session entries")

    vf_parser = subparsers.add_parser("verify", help="Verify FactGate witness ledger or git diff hygiene")
    vf_parser.add_argument("--evidence-id", type=str, help="Specific evidence ID to verify")
    vf_parser.add_argument("--diff", action="store_true", help="Scan git diff for hygiene issues")
    vf_parser.add_argument("--staged", action="store_true", help="Scan staged git diff (requires --diff)")
    vf_parser.add_argument("--base", type=str, help="Scan git diff against base ref (requires --diff)")
    vf_parser.add_argument("--strict", action="store_true", help="Fail if diff hygiene findings exist (requires --diff)")
    vf_parser.add_argument("--json", action="store_true", help="Output in JSON")
    vf_parser.add_argument("--envelope", action="store_true", help="Wrap JSON output in CLIEnvelope")

    mem_add_parser = subparsers.add_parser("mem-add", help="Add a memory entry")
    mem_add_parser.add_argument("--content", type=str, required=True, help="Memory content")
    mem_add_parser.add_argument("--category", type=str, default="general", help="Memory category")
    mem_add_parser.add_argument("--ttl-hours", type=float, default=24.0, help="TTL hours")
    mem_add_parser.add_argument("--json", action="store_true", help="Output JSON")

    mem_search_parser = subparsers.add_parser("mem-search", help="Search memory entries using FTS5")
    mem_search_parser.add_argument("query", type=str, help="Search query")
    mem_search_parser.add_argument("--limit", type=int, default=10, help="Max results")
    mem_search_parser.add_argument("--json", action="store_true", help="Output JSON")
    mem_search_parser.add_argument("--envelope", action="store_true", help="Wrap JSON output in CLIEnvelope")

    mem_forget_parser = subparsers.add_parser("mem-forget", help="Prune or forget expired memory entries")
    mem_forget_parser.add_argument("--hard-delete-hours", type=float, default=168.0, help="Hard delete hours older than")
    mem_forget_parser.add_argument("--json", action="store_true", help="Output JSON")

    der_parser = subparsers.add_parser("dead-end-reset", help="Reset dead-end tracker entry for task key")
    der_parser.add_argument("--task-key", type=str, required=True, help="Task key to reset")
    der_parser.add_argument("--json", action="store_true", help="Output JSON")

    ins_parser = subparsers.add_parser("inspect", help="Inspect artifact blueprint")
    ins_parser.add_argument("target", type=str, help="Target file or directory")
    ins_parser.add_argument("--max-files", type=int, default=500, help="Max files to scan")
    ins_parser.add_argument("--json", action="store_true", help="Output JSON")

    scan_parser = subparsers.add_parser("scan-sec", help="Scan path for secrets and unsafe sinks")
    scan_parser.add_argument("target", type=str, help="Target file or directory")
    scan_parser.add_argument("--max-files", type=int, default=500, help="Max files to scan")
    scan_parser.add_argument("--json", action="store_true", help="Output JSON")

    mq_parser = subparsers.add_parser("media-qa", help="Inspect media properties and render contact sheet")
    mq_parser.add_argument("target", type=str, help="Target media file")
    mq_parser.add_argument("--check-black", action="store_true", help="Check black frames")
    mq_parser.add_argument("--contact-sheet", type=str, help="Contact sheet output image path")
    mq_parser.add_argument("--cols", type=int, default=4, help="Contact sheet columns")
    mq_parser.add_argument("--rows", type=int, default=3, help="Contact sheet rows")
    mq_parser.add_argument("--json", action="store_true", help="Output JSON")

    hum_parser = subparsers.add_parser("humanize", help="Extract text and analyze office/academic humanizer metrics")
    hum_parser.add_argument("target", type=str, help="Target document file")
    hum_parser.add_argument("--json", action="store_true", help="Output JSON")

    off_parser = subparsers.add_parser("offload-plan", help="Plan cloud offload pathway")
    off_parser.add_argument("--task-type", type=str, required=True, help="Task type")
    off_parser.add_argument("--ram-mib", type=float, default=100.0, help="Estimated RAM MiB")
    off_parser.add_argument("--needs-gpu", action="store_true", help="Requires GPU")
    off_parser.add_argument("--needs-browser", action="store_true", help="Requires browser")
    off_parser.add_argument("--endpoint", type=str, help="GPU endpoint")
    off_parser.add_argument("--json", action="store_true", help="Output JSON")

    wh_parser = subparsers.add_parser("wire-home", help="Wire Muse7-Agency profile blocks in home directory")
    wh_parser.add_argument("--home-dir", type=str, help="Target home directory")
    wh_parser.add_argument("--muse7-home", type=str, help="Muse7-Agency home/root directory")
    wh_parser.add_argument("--data-dir", type=str, help="Muse7-Agency data directory")
    wh_parser.add_argument("--dry-run", action="store_true", help="Dry run without writing files")
    wh_parser.add_argument("--unwire", action="store_true", help="Remove wiring blocks")
    wh_parser.add_argument("--no-shim", action="store_true", help="Do not install command shim")
    wh_parser.add_argument("--json", action="store_true", help="Output in JSON")

    update_parser = subparsers.add_parser("update", help="Run Muse7-Agency self-update or check for updates")
    update_parser.add_argument("--check", action="store_true", help="Check only without updating")
    update_parser.add_argument("--dry-run", action="store_true", help="Dry run update")
    update_parser.add_argument("--no-wire", action="store_true", help="Skip home wiring during update")
    update_parser.add_argument("--wire-home", action="store_true", help="Compatibility alias ensuring home wiring runs")
    update_parser.add_argument("--no-tests", action="store_true", help="Skip post-update test suite")
    update_parser.add_argument("--no-shim", action="store_true", help="Skip command shim installation")
    update_parser.add_argument("--rollback", action="store_true", help="Rollback to previous commit")
    update_parser.add_argument("--remote", type=str, default="origin", help="Git remote")
    update_parser.add_argument("--branch", type=str, default="main", help="Git branch")
    update_parser.add_argument("--home-dir", type=str, help="User home directory")
    update_parser.add_argument("--muse7-home", type=str, help="Muse7-Agency home directory")
    update_parser.add_argument("--data-dir", type=str, help="Muse7-Agency data directory")
    update_parser.add_argument("--json", action="store_true", help="Output JSON")

    doc_parser = subparsers.add_parser("doctor", help="Run self-healing checks and maintenance")
    doc_parser.add_argument("--fix", action="store_true", help="Apply auto-fixes")
    doc_parser.add_argument("--json", action="store_true", help="Output JSON")

    forge_parser = subparsers.add_parser("forge-skill", help="Forge and validate custom skill")
    forge_parser.add_argument("--slug", type=str, required=True, help="Skill slug")
    forge_parser.add_argument("--name", type=str, required=True, help="Skill name")
    forge_parser.add_argument("--domain", type=str, default="software_engineering", help="Skill domain")
    forge_parser.add_argument("--description", type=str, required=True, help="Skill description")
    forge_parser.add_argument("--instructions", type=str, help="Skill instructions")
    forge_parser.add_argument("--instructions-file", type=str, help="Instructions markdown file path")
    forge_parser.add_argument("--test-query", type=str, help="Query to test routing")
    forge_parser.add_argument("--json", action="store_true", help="Output JSON")

    acq_parser = subparsers.add_parser("acquire-skill", help="Acquire or remove skill from catalog")
    acq_parser.add_argument("slug", type=str, help="Catalog skill slug")
    acq_parser.add_argument("--remove", action="store_true", help="Remove acquired skill")
    acq_parser.add_argument("--dry-run", action="store_true", help="Dry run action")
    acq_parser.add_argument("--json", action="store_true", help="Output JSON")

    ui_parser = subparsers.add_parser("ui-audit", help="Audit static HTML/CSS/DESIGN.md against anti-slop guidelines")
    ui_parser.add_argument("target", type=str, nargs="?", default=".", help="Target file or directory")
    ui_parser.add_argument("--json", action="store_true", help="Output JSON")

    mp_parser = subparsers.add_parser("motion-plan", help="Generate motion graphics plan and scene script")
    mp_parser.add_argument("--title", type=str, default="Cinematic Promo", help="Motion title")
    mp_parser.add_argument("--duration", type=float, default=10.0, help="Duration in seconds")
    mp_parser.add_argument("--fps", type=int, default=30, help="Frames per second")
    mp_parser.add_argument("--resolution", type=str, default="1080x1920", help="Resolution WxH")
    mp_parser.add_argument("--output-dir", type=str, help="Output directory for scene files")
    mp_parser.add_argument("--write", action="store_true", help="Write scene files to output directory")
    mp_parser.add_argument(
        "--engine",
        type=str,
        default=None,
        help="Optional code_animation_render engine (kinetic_meme_2d, pixel_sim_explainer, threejs_retro_3d)",
    )
    mp_parser.add_argument("--json", action="store_true", help="Output JSON")

    ca_parser = subparsers.add_parser(
        "code-anim",
        help="Render a deterministic code_animation_render MP4 (kinetic_meme_2d, pixel_sim_explainer, threejs_retro_3d)",
    )
    ca_parser.add_argument(
        "--engine",
        type=str,
        default="kinetic_meme_2d",
        help="Engine preset: kinetic_meme_2d, pixel_sim_explainer, threejs_retro_3d",
    )
    ca_parser.add_argument("--title", type=str, default="code animation", help="Scene title")
    ca_parser.add_argument("--duration", type=float, default=5.0, help="Duration in seconds (1-12)")
    ca_parser.add_argument("--fps", type=int, default=30, help="Frames per second")
    ca_parser.add_argument("--aspect", type=str, default="9:16", help="9:16, 1:1, or 16:9")
    ca_parser.add_argument("--spec-file", type=str, default=None, help="JSON scene spec path")
    ca_parser.add_argument("--subject-image", type=str, default=None, help="Optional subject still for kinetic_meme_2d")
    ca_parser.add_argument("--fisheye", type=float, default=None, help="Barrel fisheye strength for kinetic_meme_2d")
    ca_parser.add_argument("--words-file", type=str, default=None, help="faster-whisper / whisperX JSON word timestamps")
    ca_parser.add_argument("--mesh", type=str, default=None, help="Optional local .glb/.gltf path hook for threejs_retro_3d")
    ca_parser.add_argument("--dest-dir", type=str, default=None, help="Work/output directory")
    ca_parser.add_argument("--output", type=str, default=None, help="Output MP4 path")
    ca_parser.add_argument("--dry-run", action="store_true", help="Write HTML + FFmpeg command, skip Chrome render")
    ca_parser.add_argument("--keep-frames", action="store_true", help="Keep PNG frames after mux")
    ca_parser.add_argument("--json", action="store_true", help="Output JSON")

    ri_parser = subparsers.add_parser("research-ingest", help="Ingest cloud web research with CAPTCHA check and taint guard")
    ri_parser.add_argument("--url", type=str, required=True, help="Source URL")
    ri_parser.add_argument("--text", type=str, help="Raw research text")
    ri_parser.add_argument("--input", type=str, help="Input file path containing raw research")
    ri_parser.add_argument("--topic", type=str, default="general", help="Research topic")
    ri_parser.add_argument("--ttl-hours", type=float, default=24.0, help="TTL hours")
    ri_parser.add_argument("--json", action="store_true", help="Output JSON")

    wf_parser = subparsers.add_parser("offload-workflow", help="Generate GitHub Actions CI workflow YAML")
    wf_parser.add_argument("--kind", type=str, default="heavy-test", help="Job kind (rust, go, docker, blender, heavy-test)")
    wf_parser.add_argument("--repo", type=str, default="muse7-agency", help="Repository name")
    wf_parser.add_argument("--cmd", action="append", help="Commands to execute")
    wf_parser.add_argument("--output", type=str, help="Output YAML file path")
    wf_parser.add_argument("--timeout-min", type=int, default=30, help="Timeout in minutes")
    wf_parser.add_argument("--json", action="store_true", help="Output JSON")

    onb_parser = subparsers.add_parser("onboard", help="Interactive creator onboarding and character setup")
    onb_parser.add_argument("--check", action="store_true", help="Check onboarding state without mutating disk")
    onb_parser.add_argument("--step", type=int, default=None, help="Advance onboarding step (1..3)")
    onb_parser.add_argument("--input-json", type=str, default=None, help="JSON payload for onboarding step")
    onb_parser.add_argument("--quick-roll", type=str, default=None, help="Quick-create character from starter archetype")
    onb_parser.add_argument("--name", type=str, default=None, help="Character display name")
    onb_parser.add_argument(
        "--mode",
        choices=["anime", "photorealistic_fictional", "self_photo", "real_footage_product"],
        default=None,
        help="Character visual mode (UGC/Komik only; ignored for Remake Viral and Clipper)",
    )
    onb_parser.add_argument("--ingest-photo", type=str, default=None, help="Path to user self-photo for EXIF-stripped S00 lock")
    onb_parser.add_argument("--slug", type=str, default=None, help="Character slug")
    onb_parser.add_argument("--wardrobe", type=str, default=None, help="Default wardrobe ID or freeform text")
    onb_parser.add_argument("--location", type=str, default=None, help="Default location ID or freeform text")
    onb_parser.add_argument("--weather", type=str, default=None, help="Default weather ID or freeform text")
    onb_parser.add_argument("--skip", action="store_true", help="Defer onboarding quietly")
    onb_parser.add_argument("--home-dir", type=str, default=None, help="Override home directory for Soul inspection")
    onb_parser.add_argument("--json", action="store_true", help="Output JSON")

    cap_root = subparsers.add_parser("capsule", help="Export, inspect, and import portable account migration capsules")
    cap_sub = cap_root.add_subparsers(dest="capsule_cmd", required=True)

    cap_exp = cap_sub.add_parser("export", help="Export portable .tar.gz or encrypted migration capsule")
    cap_exp.add_argument("--output", type=str, default=None, help="Destination file or directory path")
    cap_exp.add_argument("--encrypt", action="store_true", help="Encrypt capsule with openssl PBKDF2 + HMAC")
    cap_exp.add_argument("--passphrase-env", type=str, default=None, help="Environment variable holding capsule passphrase")
    cap_exp.add_argument("--redact-secrets", action="store_true", help="Redact detected secret tokens in staged export copy")
    cap_exp.add_argument("--home-dir", type=str, default=None, help="Override home directory")
    cap_exp.add_argument("--json", action="store_true", help="Output JSON")

    cap_imp = cap_sub.add_parser("import", help="Verify and import a migration capsule")
    cap_imp.add_argument("path", type=str, help="Path to .tar.gz or .muse7capsule.enc file")
    cap_imp.add_argument("--mode", choices=["dry-run", "merge", "replace"], default="dry-run", help="Import conflict mode")
    cap_imp.add_argument("--passphrase-env", type=str, default=None, help="Environment variable holding capsule passphrase")
    cap_imp.add_argument("--home-dir", type=str, default=None, help="Override home directory")
    cap_imp.add_argument("--json", action="store_true", help="Output JSON")

    cap_ins = cap_sub.add_parser("inspect", help="Inspect capsule integrity and manifest without applying")
    cap_ins.add_argument("path", type=str, help="Path to .tar.gz or .muse7capsule.enc file")
    cap_ins.add_argument("--passphrase-env", type=str, default=None, help="Environment variable holding capsule passphrase")
    cap_ins.add_argument("--json", action="store_true", help="Output JSON")

    komik_parser = subparsers.add_parser("komik", help="Komik Bersuara projects (/komik setup|new|list), many titles")
    komik_parser.add_argument("action", nargs="?", default="setup", choices=["setup", "new", "list"])
    komik_parser.add_argument("--title", type=str, default=None)
    komik_parser.add_argument("--genre", type=str, default="")
    komik_parser.add_argument("--engine", type=str, default="full_muse", choices=["full_muse", "mix", "full_elevenlabs"])
    komik_parser.add_argument("--json", action="store_true")

    ugc_parser = subparsers.add_parser("ugc", help="Creator Hub (/ugc) menu, setup, wild remix, adjustview, testreview, and backup")
    ugc_parser.add_argument(
        "action",
        nargs="?",
        default="menu",
        choices=["menu", "setup", "wild", "adjustview", "testreview", "backup"],
        help="UGC hub action (default: menu)",
    )
    ugc_parser.add_argument("--home-dir", type=str, default=None, help="Override home directory")
    ugc_parser.add_argument("--seed", type=int, default=None, help="Deterministic seed for wild remix")
    ugc_parser.add_argument("--pack", type=str, choices=["starter", "all108"], default="starter", help="AdjustView pack (starter=12 or all108=108)")
    ugc_parser.add_argument("--category", type=str, default=None, help="AdjustView category filter")
    ugc_parser.add_argument("--wave", type=int, default=1, help="AdjustView pagination wave (4 calls/wave)")
    ugc_parser.add_argument("--character", type=str, default=None, help="Target character slug for adjustview")
    ugc_parser.add_argument("--aspect", type=str, choices=["9:16", "16:9", "1:1"], default="9:16", help="Aspect ratio for adjustview prompts")
    ugc_parser.add_argument("--views", type=str, default=None, help="Comma-separated AdjustView card IDs (e.g. AV003,AV049,AV108)")
    ugc_parser.add_argument("--export-gallery", action="store_true", help="Copy existing generated view images to ~/workspace/your_files/character_views/<slug>/")
    ugc_parser.add_argument("--prompt", type=str, default=None, help="Concept text prompt for testreview")
    ugc_parser.add_argument("--input", type=str, default=None, help="Concept text file path for testreview")
    ugc_parser.add_argument("--responses-file", type=str, default=None, help="Persona responses JSON path for testreview")
    ugc_parser.add_argument("--embeddings-file", type=str, default=None, help="SSR exact-embedding JSON path for testreview")
    ugc_parser.add_argument("--construct", type=str, choices=["purchase_intent", "watch_intent"], default="purchase_intent", help="Testreview construct")
    ugc_parser.add_argument("--lang", type=str, choices=["id", "en"], default="id", help="Testreview language")
    ugc_parser.add_argument("--group-by", type=str, default=None, help="Demographic grouping key (age_band or income_tier)")
    ugc_parser.add_argument("--temperature", type=float, default=1.0, help="SSR softmax temperature [0.05, 5.0]")
    ugc_parser.add_argument("--epsilon", type=float, default=0.0, help="SSR tie-safe Kronecker-delta epsilon")
    ugc_parser.add_argument("--export-report", action="store_true", help="Export testreview report JSON to ~/workspace/your_files/testreview/")
    ugc_parser.add_argument("--output", type=str, default=None, help="Destination path for backup capsule")
    ugc_parser.add_argument("--encrypt", action="store_true", help="Encrypt backup capsule with openssl PBKDF2 + HMAC")
    ugc_parser.add_argument("--passphrase-env", type=str, default=None, help="Environment variable holding capsule passphrase")
    ugc_parser.add_argument("--redact-secrets", action="store_true", help="Redact detected secret tokens in backup copy")
    ugc_parser.add_argument("--json", action="store_true", help="Output JSON")

    remake_parser = subparsers.add_parser(
        "remake",
        help="Remake Viral (/remake) search, plan, produce, gates, and status",
    )
    remake_parser.add_argument(
        "action",
        nargs="?",
        default="menu",
        choices=["menu", "search", "dissect", "plan", "produce", "gates", "status"],
        help="Remake action (default: menu)",
    )
    remake_parser.add_argument("--query", type=str, default=None, help="Search or plan query")
    remake_parser.add_argument("--url", type=str, default=None, help="Manual source URL")
    remake_parser.add_argument("--file", dest="source_file", type=str, default=None, help="Manual local source file")
    remake_parser.add_argument("--formula", type=str, default=None, help="TrendRadar formula id F01-F12")
    remake_parser.add_argument("--market", type=str, default=None, help="Market filter (JP, KR, ID, US, CN, GLOBAL)")
    remake_parser.add_argument("--source-json", type=str, default=None, help="Source JSON object or file path")
    remake_parser.add_argument("--plan-json", type=str, default=None, help="Plan JSON object or file path for gates")
    remake_parser.add_argument("--character", type=str, default=None, help="Character preset slug when S00 assets are used")
    remake_parser.add_argument("--product-ref", type=str, default=None, help="Product reference id or path")
    remake_parser.add_argument(
        "--preserve-core",
        action="append",
        default=None,
        help="Sacred Jiwa Viral element (repeat up to 2; do-not-cut across gates)",
    )
    remake_parser.add_argument(
        "--uses-s00-assets",
        action="store_true",
        help="Remake uses recurring S00 character/product assets (enables /ugc reviewtest)",
    )
    remake_parser.add_argument("--uses-assets", action="store_true", help="Alias of --uses-s00-assets")
    remake_parser.add_argument("--critic-json", type=str, default=None, help="EGM/critic report JSON object or file")
    remake_parser.add_argument("--reviewtest-json", type=str, default=None, help="UGC reviewtest report JSON object or file")
    remake_parser.add_argument("--video-qa-json", type=str, default=None, help="video_qa report JSON object or file")
    remake_parser.add_argument("--character-json", type=str, default=None, help="Character profile JSON object or file")
    remake_parser.add_argument("--mp4", type=str, default=None, help="Mastered MP4 path for video_qa")
    remake_parser.add_argument(
        "--allow-meta-content",
        action="store_true",
        help="Opt in to creator-education / meta V2 (otherwise EGM-META blocks bedah-hook tutorials)",
    )
    remake_parser.add_argument(
        "--source-video",
        action="append",
        default=None,
        help="Local moving-video file for remake produce (repeatable)",
    )
    remake_parser.add_argument(
        "--footage-dir",
        type=str,
        default=None,
        help="Directory of local footage (default probe: ~/workspace/footage/)",
    )
    remake_parser.add_argument("--voiceover", type=str, default=None, help="Optional voiceover audio to mix")
    remake_parser.add_argument("--transcript", type=str, default=None, help="Optional transcript for subtitle burn-in")
    remake_parser.add_argument("--hook-text", type=str, default=None, help="Optional 1-line upper-third hook")
    remake_parser.add_argument(
        "--allow-static-slideshow",
        action="store_true",
        help="Opt in to static Ken Burns photo slideshow (blocked by default in Mode 3)",
    )
    remake_parser.add_argument(
        "--route",
        type=str,
        default=None,
        help=(
            "Production route: real_footage_remix (default), external_full_motion_ai, "
            "stylized_composite_1to1, code_animation_render, or static_photo_slideshow"
        ),
    )
    remake_parser.add_argument(
        "--engine",
        type=str,
        default=None,
        help="code_animation_render engine: kinetic_meme_2d, pixel_sim_explainer, threejs_retro_3d",
    )
    remake_parser.add_argument("--force-720p", action="store_true", help="Force 720p remix profile")
    remake_parser.add_argument("--dest-dir", type=str, default=None, help="Override delivery destination root")
    remake_parser.add_argument(
        "--allow-unmatched-broll",
        action="store_true",
        help="Override Visual-Beat Relevance Gate (otherwise unmatched footage is REMAKE-VISUAL-MISMATCH)",
    )
    remake_parser.add_argument(
        "--silent-ok",
        action="store_true",
        help="Allow mid/tail dead silence >= 1.5s in video_qa (default: fail-closed)",
    )
    remake_parser.add_argument("--bgm", type=str, default=None, help="Optional BGM bed ducked under clip audio")
    remake_parser.add_argument(
        "--clip-map",
        type=str,
        default=None,
        help="JSON object mapping clip stems/paths to visual_anchors",
    )
    remake_parser.add_argument(
        "--fidelity",
        type=str,
        default=None,
        help="Remake fidelity: concept_1to1 (default for a specific source video) or loose_formula",
    )
    remake_parser.add_argument(
        "--source-visual-spec",
        type=str,
        default=None,
        help="source_visual_spec.json object or file path",
    )
    remake_parser.add_argument(
        "--allow-unverified-source",
        action="store_true",
        help="Override source visual dissection (offline/unit-test only; stamps QA WARN/BLOCKED, never PASS)",
    )
    remake_parser.add_argument(
        "--force-stock-remix",
        action="store_true",
        help="Force real_footage_remix on a stylized 1:1 concept (otherwise REMAKE-ROUTE-MISMATCH)",
    )
    remake_parser.add_argument(
        "--allow-wikimedia-broll",
        action="store_true",
        help="Allow Wikimedia Commons clips (blocked by default: REMAKE-WIKIMEDIA-BLOCKED)",
    )
    remake_parser.add_argument(
        "--allow-letterbox",
        action="store_true",
        help="Allow 16:9-in-9:16 blurry letterbox padding (default: full-bleed crop)",
    )
    remake_parser.add_argument("--json", action="store_true", help="Output JSON")

    clip_parser = subparsers.add_parser(
        "clip",
        help="Clipper hub (/clip) wired to studio clip and /sosmed drafts",
    )
    clip_parser.add_argument("--source", type=str, default=None, help="Source video path (omit for hub menu)")
    clip_parser.add_argument("--transcript", type=str, default=None, help="Optional transcript path")
    clip_parser.add_argument("--extract", action="store_true", help="Extract, verify, and deliver top-K clips")
    clip_parser.add_argument("--top-k", type=int, default=3, help="Number of top non-overlapping clips")
    clip_parser.add_argument("--aspect", choices=["9:16", "16:9"], default="9:16", help="Target aspect ratio")
    clip_parser.add_argument("--home-dir", type=str, default=None, help="Override home directory")
    _add_clip_packaging_args(clip_parser)
    clip_parser.add_argument(
        "--allow-letterbox",
        action="store_true",
        help="Allow blurry 16:9-in-9:16 letterbox padding (default: full-bleed crop)",
    )
    clip_parser.add_argument("--json", action="store_true", help="Output JSON")

    sosmed_parser = subparsers.add_parser(
        "sosmed",
        help="Multi-social drafts and growth loop (/sosmed)",
    )
    sosmed_parser.add_argument(
        "action",
        nargs="?",
        default="menu",
        choices=["menu", "radar", "distro", "queue", "desk", "cuan", "proof",
                 "brief", "track", "ritual", "milestone", "export",
                 "caption", "humanize", "detect", "hookscore"],
    )
    sosmed_parser.add_argument("--text", type=str, default=None)
    sosmed_parser.add_argument("--input", type=str, default=None)
    sosmed_parser.add_argument("--platform", type=str, default="")
    sosmed_parser.add_argument("--platforms", type=str, default="")
    sosmed_parser.add_argument("--keywords", type=str, default="")
    sosmed_parser.add_argument("--bar", type=float, default=55.0)
    sosmed_parser.add_argument("--aspect", type=str, default="9:16",
                               choices=["9:16", "1:1", "16:9"])
    sosmed_parser.add_argument("--caption", type=str, default="")
    sosmed_parser.add_argument("--alt-text", type=str, default="")
    sosmed_parser.add_argument("--title", type=str, default="")
    sosmed_parser.add_argument("--enqueue", action="store_true")
    sosmed_parser.add_argument("--op", type=str, default="list",
                               help="queue/cuan sub-action: add|list|due|set|draft|advance|close")
    sosmed_parser.add_argument("--id", type=str, default="")
    sosmed_parser.add_argument("--status", type=str, default="")
    sosmed_parser.add_argument("--channel", type=str, default="email")
    sosmed_parser.add_argument("--intent", type=str, default="unknown")
    sosmed_parser.add_argument("--name", type=str, default="")
    sosmed_parser.add_argument("--client", type=str, default="")
    sosmed_parser.add_argument("--metrics", type=str, default="")
    sosmed_parser.add_argument("--db", type=str, default=None)
    sosmed_parser.add_argument("--day", type=str, default="")
    sosmed_parser.add_argument("--url", type=str, default="")
    sosmed_parser.add_argument("--hook", type=str, default="")
    sosmed_parser.add_argument("--format", type=str, default="")
    sosmed_parser.add_argument("--view", type=str, default="posts_log")
    sosmed_parser.add_argument("--priority", type=int, default=50)
    sosmed_parser.add_argument("--followers", type=int, default=0)
    sosmed_parser.add_argument("--delta", type=int, default=0)
    sosmed_parser.add_argument("--replies", type=int, default=0)
    sosmed_parser.add_argument("--rest-day", action="store_true")
    sosmed_parser.add_argument("--account", type=str, default="")
    sosmed_parser.add_argument("--out", type=str, default=None)
    sosmed_parser.add_argument("--json", action="store_true")

    _build_studio_parser(subparsers)
    _build_trend_parser(subparsers)

    args = parser.parse_args()

    if args.subcommand == "wire-home":
        cmd_wire_home(args)
    elif args.subcommand == "mem-add":
        cmd_mem_add(args)
    elif args.subcommand == "mem-search":
        cmd_mem_search(args)
    elif args.subcommand == "mem-forget":
        cmd_mem_forget(args)
    elif args.subcommand == "dead-end-reset":
        cmd_dead_end_reset(args)
    elif args.subcommand == "update":
        cmd_update(args)
    elif args.subcommand == "init":
        cmd_init(args)
    elif args.subcommand == "status":
        cmd_status(args)
    elif args.subcommand == "govern":
        cmd_govern(args)
    elif args.subcommand == "route":
        cmd_route(args)
    elif args.subcommand == "run-gated":
        cmd_run_gated(args)
    elif args.subcommand == "reap":
        cmd_reap(args)
    elif args.subcommand == "verify":
        cmd_verify(args)
    elif args.subcommand == "inspect":
        cmd_inspect(args)
    elif args.subcommand == "scan-sec":
        cmd_scan_sec(args)
    elif args.subcommand == "media-qa":
        cmd_media_qa(args)
    elif args.subcommand == "humanize":
        cmd_humanize(args)
    elif args.subcommand == "offload-plan":
        cmd_offload_plan(args)
    elif args.subcommand == "doctor":
        from tools.doctor import run_doctor

        res = run_doctor(fix=getattr(args, "fix", False))
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
        else:
            print(f"Overall Status: {res['overall_status']}")
            for k, v in res["checks"].items():
                print(f" - {k}: {v['status']}")
        sys.exit(0 if res["overall_status"] != "UNHEALTHY" else 1)
    elif args.subcommand == "forge-skill":
        from tools.skill_forge import forge_skill

        if getattr(args, "instructions", None):
            instructions_text = args.instructions
        elif getattr(args, "instructions_file", None):
            instructions_text = Path(args.instructions_file).read_text(encoding="utf-8")
        else:
            instructions_text = f"Execute steps for {args.name}."

        res = forge_skill(
            slug=args.slug,
            name=args.name,
            domain=args.domain,
            description=args.description,
            instructions=instructions_text,
            test_query=args.test_query,
        )
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
        else:
            print(f"Status: {res['status']} | Slug: {res['slug']} | Verified: {res['routed_verified']}")
        sys.exit(0 if res["status"] == "CREATED" else 1)
    elif args.subcommand == "acquire-skill":
        cmd_acquire_skill(args)
    elif args.subcommand == "ui-audit":
        from tools.ui_audit import audit_ui

        res = audit_ui(Path(args.target))
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
        else:
            print(f"Status: {res['status']} | Score: {res['score']}/100 | Files: {res['files_audited']}")
        sys.exit(0 if res["score"] >= 70 else 1)
    elif args.subcommand == "code-anim":
        cmd_code_anim(args)
    elif args.subcommand == "motion-plan":
        from tools.motion_pipeline import generate_motion_plan

        res = generate_motion_plan(
            title=args.title,
            duration_sec=args.duration,
            fps=args.fps,
            resolution=args.resolution,
            output_dir=Path(args.output_dir) if args.output_dir else None,
            write_files=args.write,
            engine=getattr(args, "engine", None),
        )
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
        else:
            print(f"Motion Plan: {res['title']} ({res['resolution']} @ {res['fps']}fps)")
        sys.exit(0)
    elif args.subcommand == "research-ingest":
        from tools.research_synthesizer import ingest_research

        raw_txt = args.text or (Path(args.input).read_text(encoding="utf-8") if args.input else "")
        res = ingest_research(
            source_url=args.url,
            raw_content=raw_txt,
            topic=args.topic,
            ttl_hours=args.ttl_hours,
        )
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
        else:
            print(f"Status: {res['status']}")
        if res["status"] == "BLOCKED_CAPTCHA":
            sys.exit(4)
        sys.exit(0 if res["status"] == "INGESTED" else 1)
    elif args.subcommand == "offload-workflow":
        from tools.cloud_offload import generate_github_workflow

        try:
            res = generate_github_workflow(
                job_kind=args.kind,
                repo_name=args.repo,
                commands=args.cmd,
                output_path=Path(args.output) if args.output else None,
                timeout_minutes=args.timeout_min,
            )
            if getattr(args, "json", False):
                print(json.dumps({"status": "SUCCESS", **res}, indent=2))
            else:
                print(f"Workflow Generated for {res['job_kind']} (Output: {res['output_path']})")
            sys.exit(0)
        except Exception as e:
            err_data = {"status": "ERROR", "error": str(e)}
            if getattr(args, "json", False):
                print(json.dumps(err_data, indent=2))
            else:
                print(f"Error: {e}", file=sys.stderr)
            sys.exit(5)
    elif args.subcommand == "onboard":
        cmd_onboard(args)
    elif args.subcommand == "capsule":
        cmd_capsule(args)
    elif args.subcommand == "komik":
        from core.config import Muse7Config
        from studio.comic_projects import create_project, list_projects
        cfg = Muse7Config()
        try:
            if args.action == "new":
                if not args.title:
                    raise ValueError("--title wajib untuk komik new")
                res = create_project(cfg.data_dir, args.title, args.genre, args.engine)
            elif args.action == "list":
                res = {"projects": list_projects(cfg.data_dir)}
            else:
                from studio.comic_plan import CREATOR_TRACK_LABELS, CREATOR_TRACKS
                res = {
                    "menu": [f"{idx}. {CREATOR_TRACK_LABELS[track]}" for idx, track in enumerate(CREATOR_TRACKS, 1)],
                    "tracks": list(CREATOR_TRACKS),
                    "projects": list_projects(cfg.data_dir),
                    "next": "komik new --title \"...\" untuk judul baru",
                    "commands": {
                        "ugc": "muse7agency ugc --json",
                        "komik_bersuara": "muse7agency komik new --title \"...\" --json",
                        "remake_viral": "muse7agency remake --json",
                        "clipper_sosmed": "muse7agency clip --json",
                    },
                }
            print(json.dumps(res, indent=2, ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"status": "ERROR", "error": str(e)})); sys.exit(5)
    elif args.subcommand == "ugc":
        cmd_ugc(args)
    elif args.subcommand == "remake":
        cmd_remake(args)
    elif args.subcommand == "clip":
        cmd_clip(args)
    elif args.subcommand == "studio":
        cmd_studio(args)
    elif args.subcommand == "trend":
        cmd_trend(args)
    elif args.subcommand == "sosmed":
        cmd_sosmed(args)


if __name__ == "__main__":
    main()
