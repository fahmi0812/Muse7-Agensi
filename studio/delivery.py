"""Publish-pack compiler, atomic staging to your_files, FactGate attestation, and intermediate cleanup."""
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import Muse7Config, load_config
from core.factgate import FactGate
from studio.contracts import EpisodeState
from studio.episodes import (
    atomic_write_text,
    clear_scene_renders,
    get_episode_dir,
    load_episode,
    now_iso,
    resolve_safe_path,
    save_episode,
)
from studio.linter import lint_publish_pack
from studio.shortform import render_metrics_template


def _atomic_stage_bytes(src_path: Path, dst_path: Path) -> Path:
    src = Path(src_path)
    dst = Path(dst_path)
    if not src.is_file() or src.stat().st_size == 0:
        raise FileNotFoundError(f"Cannot stage missing or empty file: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst.parent / f".tmp.{dst.name}"
    try:
        with open(src, "rb") as rf, open(tmp_path, "wb") as wf:
            while True:
                chunk = rf.read(65536)
                if not chunk:
                    break
                wf.write(chunk)
            wf.flush()
            os.fsync(wf.fileno())
        os.replace(tmp_path, dst)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return dst


def _atomic_stage_text(content: str, dst_path: Path) -> Path:
    dst = Path(dst_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst.parent / f".tmp.{dst.name}"
    try:
        with open(tmp_path, "w", encoding="utf-8") as wf:
            wf.write(content)
            wf.flush()
            os.fsync(wf.fileno())
        os.replace(tmp_path, dst)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return dst


def _remake_gates_stamp(episode: Dict[str, Any]) -> Optional[str]:
    """Never stamp Gates: PASS when source_visual_verified is False."""
    spec = episode.get("source_visual_spec") if isinstance(episode.get("source_visual_spec"), dict) else {}
    if "source_visual_verified" not in episode and not spec:
        return None
    verified = bool(episode.get("source_visual_verified")) or bool(spec.get("source_visual_verified"))
    if not verified:
        return "BLOCKED"
    qa = str(episode.get("qa_stamp") or spec.get("qa_stamp") or "").upper()
    if qa in {"PASS", "OK"}:
        return "PASS"
    return "BLOCKED"


def compile_publish_pack(episode: Dict[str, Any]) -> str:
    """Compile a 7-platform publish_pack.md draft validated against QA-01, QA-06, QA-10, QA-14, and QA-15."""
    ep_id = str(episode.get("episode_id") or "episode")
    title = str(episode.get("title") or ep_id)
    topic = str(episode.get("topic") or title)
    lang = str(episode.get("language") or "id")
    aspect = str(episode.get("aspect_ratio") or "9:16")
    audio_mode = str(episode.get("audio_mode") or "lavfi_ambient")
    dur = float(episode.get("audio_duration_sec") or episode.get("target_duration_sec") or 0.0)
    brief = episode.get("brief_6slot") if isinstance(episode.get("brief_6slot"), dict) else {}
    disclosure = str(brief.get("ai_disclosure") or "stylized_exempt")
    hook = str(brief.get("hook_tension") or title)
    payoff = str(brief.get("payoff_loop") or topic)
    gates_stamp = _remake_gates_stamp(episode)
    gates_line = f"- Gates: `{gates_stamp}`" if gates_stamp else None

    if lang == "id":
        if disclosure == "realistic_synthetic":
            disc_line = (
                "Pengungkapan Media Sintetis (QA-14): Visual pada video ini dibuat dengan AI sintetis untuk keperluan ilustrasi."
            )
        else:
            disc_line = (
                "Pengungkapan Media (QA-14): Video ini memakai visual grafis bergaya (stylized_exempt) dengan fakta terukur."
            )

        body = "\n".join(
            [
                f"# Paket Publikasi: {title}",
                "",
                f"- ID Episode: `{ep_id}`",
                f"- Rasio & Durasi: `{aspect}` ({dur:.2f} detik)",
                f"- Mode Audio (`audio_mode`): `{audio_mode}`",
                f"- Status Pengungkapan (`ai_disclosure`): `{disclosure}`",
                f"- {disc_line}",
                "- Gerbang Manusia (`A5`): Wajib konfirmasi pengguna sebelum unggah ke akun eksternal.",
                *([gates_line] if gates_line else []),
                "",
                "## Ringkasan Inti",
                f"- Pembuka: {hook}",
                f"- Inti Solusi: {payoff}",
                "",
                "## Draf 7 Platform",
                "",
                "### 1. YouTube Shorts",
                f"- Judul: {title}",
                f"- Deskripsi: {hook} {payoff} #Shorts #Edukasi #Teknologi",
                "",
                "### 2. TikTok",
                f"- Keterangan: {hook} Simak detail pada topik {topic}. #Belajar #Sistem",
                "",
                "### 3. Instagram Reels",
                f"- Keterangan: {hook} {payoff} Simpan catatan ini untuk rujukan teknis.",
                "",
                "### 4. Facebook Reels",
                f"- Keterangan: {title}. {payoff}",
                "",
                "### 5. X",
                f"- Utas Pendek: {hook} {payoff}",
                "",
                "### 6. LinkedIn",
                f"- Catatan Profesional: Studi singkat mengenai {topic}. {payoff}",
                "",
                "### 7. Threads",
                f"- Utas: {hook} {payoff}",
                "",
            ]
        )
    else:
        if disclosure == "realistic_synthetic":
            disc_line = (
                "Synthetic Media Disclosure (QA-14): Visual elements in this video are AI-generated synthetic media for illustration."
            )
        else:
            disc_line = (
                "Media Disclosure (QA-14): This video uses stylized graphics (stylized_exempt) paired with verified factual copy."
            )

        body = "\n".join(
            [
                f"# Publish Pack: {title}",
                "",
                f"- Episode ID: `{ep_id}`",
                f"- Aspect & Duration: `{aspect}` ({dur:.2f} seconds)",
                f"- Audio Mode (`audio_mode`): `{audio_mode}`",
                f"- Disclosure Tier (`ai_disclosure`): `{disclosure}`",
                f"- {disc_line}",
                "- Human Gate (`A5`): Explicit human confirmation is required before external posting.",
                *([gates_line] if gates_line else []),
                "",
                "## Core Summary",
                f"- Hook: {hook}",
                f"- Takeaway: {payoff}",
                "",
                "## 7-Platform Drafts",
                "",
                "### 1. YouTube Shorts",
                f"- Title: {title}",
                f"- Description: {hook} {payoff} #Shorts #Systems #Engineering",
                "",
                "### 2. TikTok",
                f"- Caption: {hook} Breakdown for {topic}. #Tech #Systems #Learning",
                "",
                "### 3. Instagram Reels",
                f"- Caption: {hook} {payoff} Save this technical breakdown for later.",
                "",
                "### 4. Facebook Reels",
                f"- Caption: {title}. {payoff}",
                "",
                "### 5. X",
                f"- Post: {hook} {payoff}",
                "",
                "### 6. LinkedIn",
                f"- Post: Concise technical breakdown of {topic}. {payoff}",
                "",
                "### 7. Threads",
                f"- Post: {hook} {payoff}",
                "",
            ]
        )

    body = body + "\n" + render_metrics_template(
        str(brief.get("evidence_status") or "hipotesis"), language=lang
    )
    findings = lint_publish_pack(body, language=lang, ai_disclosure=disclosure, title=title)
    errors = [f for f in findings if f.get("severity") == "ERROR"]
    if errors:
        msgs = "; ".join(f"{f['rule_id']}: {f['message']}" for f in errors)
        raise ValueError(f"publish_pack.md failed studio linter: {msgs}")

    return body


def deliver_episode(
    episode_id: str,
    dest_dir: Optional[Path] = None,
    studio_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    cfg: Optional[Muse7Config] = None,
    qc_manifest_path: Optional[Path] = None,
    confirm_manual_visual: bool = False,
    product_ref_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Atomically stage verified deliverables to dest_dir/<id>/, attest via FactGate, and prune scene clips."""
    resolved_cfg = cfg or load_config()
    eff_studio_dir = Path(studio_dir) if studio_dir is not None else resolved_cfg.studio_dir
    eff_db_path = Path(db_path) if db_path is not None else resolved_cfg.db_path
    eff_dest_root = Path(dest_dir) if dest_dir is not None else resolved_cfg.your_files_dir

    if product_ref_path is not None and qc_manifest_path is None:
        raise ValueError("product_ref_path memerlukan qc_manifest_path")

    if qc_manifest_path is not None:
        from studio.ugc_qc import evaluate_ugc_qc

        qc_res = evaluate_ugc_qc(
            Path(qc_manifest_path),
            confirm_manual_visual=confirm_manual_visual,
            assets_dir=resolved_cfg.assets_dir,
            product_ref_path=Path(product_ref_path) if product_ref_path is not None else None,
        )
        if qc_res.get("qc_status") != "READY_TO_POST":
            reasons = "; ".join(qc_res.get("repair_actions") or [])[:300]
            raise RuntimeError(
                f"UGC_QC_BLOCKED:{qc_res.get('qc_status')}: {reasons or 'QC gate failed'}"
            )

    episode = load_episode(episode_id, studio_dir=eff_studio_dir)
    state = episode.get("agency_state")
    if state not in (EpisodeState.VERIFIED, EpisodeState.DELIVERED):
        raise RuntimeError(
            f"Episode {episode_id!r} must be VERIFIED before delivery (current state={state!r})"
        )

    ep_dir = get_episode_dir(episode_id, studio_dir=eff_studio_dir)
    src_mp4 = resolve_safe_path(ep_dir, f"renders/{episode_id}.mp4")
    src_sheet = resolve_safe_path(ep_dir, f"qa/{episode_id}_sheet6.jpg")
    if not src_mp4.is_file() or src_mp4.stat().st_size == 0:
        raise FileNotFoundError(f"Verified MP4 not found or empty: {src_mp4}")
    if not src_sheet.is_file() or src_sheet.stat().st_size == 0:
        raise FileNotFoundError(f"Verified contact sheet not found or empty: {src_sheet}")

    pack_content = compile_publish_pack(episode)
    local_pack = resolve_safe_path(ep_dir, "publish_pack.md")
    atomic_write_text(local_pack, pack_content)

    target_ep_dir = eff_dest_root / episode_id
    dest_mp4 = _atomic_stage_bytes(src_mp4, target_ep_dir / f"{episode_id}.mp4")
    dest_sheet = _atomic_stage_bytes(src_sheet, target_ep_dir / f"{episode_id}_sheet6.jpg")
    dest_pack = _atomic_stage_text(pack_content, target_ep_dir / "publish_pack.md")

    fg = FactGate(eff_db_path)
    evidence_id = f"studio_{episode_id}"
    fg.record_evidence(
        evidence_id=evidence_id,
        task_name=f"studio_deliver:{episode_id}",
        status="ATTESTED",
        stdout=f"Delivered {episode_id} (.mp4, _sheet6.jpg, publish_pack.md) to {target_ep_dir}",
        watched_paths=[dest_mp4, dest_sheet, dest_pack],
        command_kind="media_verify",
        command_summary=f"studio deliver {episode_id}",
        exit_code=0,
    )

    pruned_scenes = clear_scene_renders(ep_dir)

    deliverables = {
        "dest_dir": str(target_ep_dir.resolve()),
        "mp4_path": str(dest_mp4.resolve()),
        "contact_sheet_path": str(dest_sheet.resolve()),
        "publish_pack_path": str(dest_pack.resolve()),
        "evidence_id": evidence_id,
        "pruned_intermediate_clips": pruned_scenes,
        "delivered_at": now_iso(),
    }
    episode["agency_state"] = EpisodeState.DELIVERED
    episode["deliverables"] = deliverables
    episode["updated_at"] = now_iso()
    save_episode(episode, studio_dir=eff_studio_dir)
    return deliverables
