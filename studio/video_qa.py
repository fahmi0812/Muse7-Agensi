"""Fail-closed remake mastering gate wrapping tools.media_qa.verify_rendered_video."""
from pathlib import Path
from typing import Any, Dict, Optional

from studio.contracts import MediaQAReport
from tools.media_qa import verify_rendered_video

_PASS_STATUSES = frozenset({"PASS", "OK", "READY_TO_POST"})


def _normalize_report(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, MediaQAReport):
        payload = raw.to_dict()
    elif isinstance(raw, dict):
        payload = dict(raw)
    else:
        return {
            "ok": False,
            "status": "FAIL",
            "reason": "video_qa_report_invalid",
            "errors": ["video_qa report must be a MediaQAReport or dict"],
        }
    status = str(payload.get("status") or "").upper()
    ok = bool(payload.get("ok")) or status in _PASS_STATUSES
    errors = [str(item) for item in (payload.get("errors") or [])]
    if ok and errors:
        ok = False
        status = "FAIL"
    elif ok:
        status = "PASS"
    else:
        status = status if status and status not in _PASS_STATUSES else "FAIL"
    out = dict(payload)
    out["ok"] = ok
    out["status"] = status
    out["errors"] = errors
    if not ok and not out.get("reason"):
        out["reason"] = errors[0] if errors else "video_qa_failed"
    return out


def evaluate_video_qa(
    mp4_path: Optional[Path] = None,
    report: Optional[Any] = None,
    *,
    expected_width: int = 1080,
    expected_height: int = 1920,
    expected_fps: int = 30,
    audio_mode: str = "lavfi_ambient",
    contact_sheet_path: Optional[Path] = None,
    require_audio: bool = True,
) -> Dict[str, Any]:
    """PASS only when a mastered MP4 clears media_qa, or an explicit PASS report is supplied."""
    if report is not None:
        return _normalize_report(report)
    if mp4_path is None:
        return {
            "ok": False,
            "status": "FAIL",
            "reason": "mastered_mp4_missing",
            "errors": ["FFmpeg mastering output missing; video_qa cannot PASS"],
        }
    qa = verify_rendered_video(
        Path(mp4_path),
        expected_width=int(expected_width),
        expected_height=int(expected_height),
        expected_fps=int(expected_fps),
        audio_mode=str(audio_mode),
        contact_sheet_path=Path(contact_sheet_path) if contact_sheet_path is not None else None,
        require_audio=bool(require_audio),
    )
    return _normalize_report(qa)
