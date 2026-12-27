"""Layer 0 pure data contracts for Muse7-Agency Creator Studio (stdlib only)."""
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Dict, List, Optional, Tuple


class EpisodeState:
    """Valid episode lifecycle states."""

    INIT = "INIT"
    BRIEF_LINTED = "BRIEF_LINTED"
    AWAITING_HOST_ASSETS = "AWAITING_HOST_ASSETS"
    READY_TO_RENDER = "READY_TO_RENDER"
    VERIFIED = "VERIFIED"
    DELIVERED = "DELIVERED"
    FAILED_QA = "FAILED_QA"
    ALL = (
        INIT,
        BRIEF_LINTED,
        AWAITING_HOST_ASSETS,
        READY_TO_RENDER,
        VERIFIED,
        DELIVERED,
        FAILED_QA,
    )


class AssetMode:
    """Supported asset sourcing modes for episode production."""

    FRAME_SEQUENCE_TTS = "frame_sequence_tts"
    HYBRID_AI = "hybrid_ai"
    PROGRAMMATIC = "programmatic"
    DEFAULT = FRAME_SEQUENCE_TTS
    ALL = (FRAME_SEQUENCE_TTS, HYBRID_AI, PROGRAMMATIC)


class ExitCode(IntEnum):
    """Deterministic CLI exit codes."""

    OK = 0
    GENERAL_ERROR = 1
    CLI_OR_THROTTLE = 2
    ABORT_PRESSURE = 3
    POLICY_OR_DEAD_END = 4
    SECURITY_VIOLATION = 5
    AWAITING_HOST_ASSETS = 10
    RENDER_LOCK_BUSY = 11
    MEDIA_RENDER_OR_QA_FAILED = 12


@dataclass
class CameraSpec:
    """Bounded 2D raster camera motion parameters for a scene."""

    motion: str
    zoom_start: float
    zoom_end: float
    pan_x_start: float
    pan_x_end: float
    pan_y_start: float
    pan_y_end: float
    roll_deg: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "motion": self.motion,
            "zoom_start": float(self.zoom_start),
            "zoom_end": float(self.zoom_end),
            "pan_x_start": float(self.pan_x_start),
            "pan_x_end": float(self.pan_x_end),
            "pan_y_start": float(self.pan_y_start),
            "pan_y_end": float(self.pan_y_end),
            "roll_deg": float(self.roll_deg),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CameraSpec":
        return cls(
            motion=str(data.get("motion", "push_in_subtle")),
            zoom_start=float(data.get("zoom_start", 1.0)),
            zoom_end=float(data.get("zoom_end", 1.06)),
            pan_x_start=float(data.get("pan_x_start", 0.0)),
            pan_x_end=float(data.get("pan_x_end", 0.0)),
            pan_y_start=float(data.get("pan_y_start", 0.0)),
            pan_y_end=float(data.get("pan_y_end", 0.0)),
            roll_deg=float(data.get("roll_deg", 0.0)),
        )


@dataclass
class CaptionChunk:
    """Timed kinetic caption chunk for a scene."""

    text: str
    start_sec: float
    end_sec: float
    highlight_word: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "start_sec": float(self.start_sec),
            "end_sec": float(self.end_sec),
            "highlight_word": self.highlight_word,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CaptionChunk":
        return cls(
            text=str(data.get("text", "")),
            start_sec=float(data.get("start_sec", 0.0)),
            end_sec=float(data.get("end_sec", 0.0)),
            highlight_word=str(data.get("highlight_word", "")),
        )


@dataclass
class SceneSpec:
    """Single scene specification inside an episode."""

    scene_id: str
    duration_sec: float
    narration: str
    visual_prompt: str
    visual_source: str
    card_headline: str
    card_subtext: str
    camera: CameraSpec
    captions: List[CaptionChunk]
    target_frames: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scene_id": self.scene_id,
            "duration_sec": float(self.duration_sec),
            "narration": self.narration,
            "visual_prompt": self.visual_prompt,
            "visual_source": self.visual_source,
            "card_headline": self.card_headline,
            "card_subtext": self.card_subtext,
            "camera": self.camera.to_dict(),
            "captions": [c.to_dict() for c in self.captions],
            "target_frames": int(self.target_frames),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SceneSpec":
        cam_raw = data.get("camera") or {}
        caps_raw = data.get("captions") or []
        return cls(
            scene_id=str(data.get("scene_id", "S01")),
            duration_sec=float(data.get("duration_sec", 3.0)),
            narration=str(data.get("narration", "")),
            visual_prompt=str(data.get("visual_prompt", "")),
            visual_source=str(data.get("visual_source", "local_card")),
            card_headline=str(data.get("card_headline", "")),
            card_subtext=str(data.get("card_subtext", "")),
            camera=cam_raw if isinstance(cam_raw, CameraSpec) else CameraSpec.from_dict(cam_raw),
            captions=[
                c if isinstance(c, CaptionChunk) else CaptionChunk.from_dict(c)
                for c in caps_raw
            ],
            target_frames=int(data.get("target_frames", 0)),
        )


@dataclass
class Brief6Slot:
    """Six-slot narrative brief plus editorial metadata."""

    hook_tension: str
    audience_stakes: str
    core_twist: str
    proof_evidence: str
    payoff_loop: str
    style_preset: str
    character_preset: Optional[str]
    ai_disclosure: str
    pacing_wpm: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hook_tension": self.hook_tension,
            "audience_stakes": self.audience_stakes,
            "core_twist": self.core_twist,
            "proof_evidence": self.proof_evidence,
            "payoff_loop": self.payoff_loop,
            "style_preset": self.style_preset,
            "character_preset": self.character_preset,
            "ai_disclosure": self.ai_disclosure,
            "pacing_wpm": int(self.pacing_wpm),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Brief6Slot":
        char_val = data.get("character_preset")
        return cls(
            hook_tension=str(data.get("hook_tension", "")),
            audience_stakes=str(data.get("audience_stakes", "")),
            core_twist=str(data.get("core_twist", "")),
            proof_evidence=str(data.get("proof_evidence", "")),
            payoff_loop=str(data.get("payoff_loop", "")),
            style_preset=str(data.get("style_preset", "cyber-forensics")),
            character_preset=str(char_val) if char_val is not None else None,
            ai_disclosure=str(data.get("ai_disclosure", "stylized_exempt")),
            pacing_wpm=int(data.get("pacing_wpm", 90)),
        )


@dataclass
class HostSyscallItem:
    """One host media.generate_image call item inside HostSyscallBatch."""

    call_index: int
    phase: int
    tool: str
    target_id: str
    role: str
    depends_on: Optional[str]
    prompt: str
    negative_prompt: str
    aspect_ratio: str
    output_path: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "call_index": int(self.call_index),
            "phase": int(self.phase),
            "tool": self.tool,
            "target_id": self.target_id,
            "role": self.role,
            "depends_on": self.depends_on,
            "prompt": self.prompt,
            "negative_prompt": self.negative_prompt,
            "aspect_ratio": self.aspect_ratio,
            "output_path": self.output_path,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "HostSyscallItem":
        dep = data.get("depends_on")
        return cls(
            call_index=int(data.get("call_index", 1)),
            phase=int(data.get("phase", 1)),
            tool=str(data.get("tool", "media.generate_image")),
            target_id=str(data.get("target_id", "S00")),
            role=str(data.get("role", "anchor")),
            depends_on=str(dep) if dep is not None else None,
            prompt=str(data.get("prompt", "")),
            negative_prompt=str(data.get("negative_prompt", "")),
            aspect_ratio=str(data.get("aspect_ratio", "9:16")),
            output_path=str(data.get("output_path", "")),
        )


@dataclass
class HostSyscallBatch:
    """Two-phase continuation manifest emitted when pausing for host image generation."""

    schema_version: str
    batch_id: str
    episode_id: str
    batch_path: str
    max_calls: int
    items: List[HostSyscallItem]
    card_fallback_scenes: List[str]
    resume_command: str
    instructions: str
    anchor_image_path: Optional[str] = None
    anchor_reuse_hint: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "schema_version": self.schema_version,
            "batch_id": self.batch_id,
            "episode_id": self.episode_id,
            "batch_path": self.batch_path,
            "max_calls": int(self.max_calls),
            "items": [it.to_dict() for it in self.items],
            "card_fallback_scenes": list(self.card_fallback_scenes),
            "resume_command": self.resume_command,
            "instructions": self.instructions,
        }
        if self.anchor_image_path is not None:
            out["anchor_image_path"] = self.anchor_image_path
        if self.anchor_reuse_hint is not None:
            out["anchor_reuse_hint"] = self.anchor_reuse_hint
        return out

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "HostSyscallBatch":
        items_raw = data.get("items") or []
        aip = data.get("anchor_image_path")
        arh = data.get("anchor_reuse_hint")
        return cls(
            schema_version=str(data.get("schema_version", "1.0")),
            batch_id=str(data.get("batch_id", "")),
            episode_id=str(data.get("episode_id", "")),
            batch_path=str(data.get("batch_path", "")),
            max_calls=int(data.get("max_calls", 4)),
            items=[
                it if isinstance(it, HostSyscallItem) else HostSyscallItem.from_dict(it)
                for it in items_raw
            ],
            card_fallback_scenes=[str(s) for s in (data.get("card_fallback_scenes") or [])],
            resume_command=str(data.get("resume_command", "")),
            instructions=str(data.get("instructions", "")),
            anchor_image_path=str(aip) if aip is not None else None,
            anchor_reuse_hint=str(arh) if arh is not None else None,
        )


@dataclass
class MediaQAReport:
    """Fail-closed rendered video verification report."""

    ok: bool
    status: str
    width: int
    height: int
    fps: float
    video_codec: str
    pix_fmt: str
    audio_codec: str
    video_duration_sec: float
    audio_duration_sec: float
    av_drift_sec: float
    faststart_moov: bool
    integrated_lufs: Optional[float]
    true_peak_dbtp: Optional[float]
    black_intervals: List[Tuple[float, float]]
    freeze_intervals: List[Tuple[float, float]]
    offending_scenes: List[str]
    contact_sheet_path: Optional[str]
    errors: List[str] = field(default_factory=list)
    max_volume_db: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "status": self.status,
            "width": int(self.width),
            "height": int(self.height),
            "fps": float(self.fps),
            "video_codec": self.video_codec,
            "pix_fmt": self.pix_fmt,
            "audio_codec": self.audio_codec,
            "video_duration_sec": float(self.video_duration_sec),
            "audio_duration_sec": float(self.audio_duration_sec),
            "av_drift_sec": float(self.av_drift_sec),
            "faststart_moov": bool(self.faststart_moov),
            "integrated_lufs": float(self.integrated_lufs) if self.integrated_lufs is not None else None,
            "true_peak_dbtp": float(self.true_peak_dbtp) if self.true_peak_dbtp is not None else None,
            "black_intervals": [[float(a), float(b)] for a, b in self.black_intervals],
            "freeze_intervals": [[float(a), float(b)] for a, b in self.freeze_intervals],
            "offending_scenes": list(self.offending_scenes),
            "contact_sheet_path": self.contact_sheet_path,
            "errors": list(self.errors),
            "max_volume_db": float(self.max_volume_db) if self.max_volume_db is not None else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MediaQAReport":
        lufs = data.get("integrated_lufs")
        tp = data.get("true_peak_dbtp")
        cs = data.get("contact_sheet_path")
        max_vol = data.get("max_volume_db")
        return cls(
            ok=bool(data.get("ok", False)),
            status=str(data.get("status", "FAIL")),
            width=int(data.get("width", 0)),
            height=int(data.get("height", 0)),
            fps=float(data.get("fps", 0.0)),
            video_codec=str(data.get("video_codec", "")),
            pix_fmt=str(data.get("pix_fmt", "")),
            audio_codec=str(data.get("audio_codec", "")),
            video_duration_sec=float(data.get("video_duration_sec", 0.0)),
            audio_duration_sec=float(data.get("audio_duration_sec", 0.0)),
            av_drift_sec=float(data.get("av_drift_sec", 0.0)),
            faststart_moov=bool(data.get("faststart_moov", False)),
            integrated_lufs=float(lufs) if lufs is not None else None,
            true_peak_dbtp=float(tp) if tp is not None else None,
            black_intervals=[(float(p[0]), float(p[1])) for p in (data.get("black_intervals") or [])],
            freeze_intervals=[(float(p[0]), float(p[1])) for p in (data.get("freeze_intervals") or [])],
            offending_scenes=[str(s) for s in (data.get("offending_scenes") or [])],
            contact_sheet_path=str(cs) if cs is not None else None,
            errors=[str(e) for e in (data.get("errors") or [])],
            max_volume_db=float(max_vol) if max_vol is not None else None,
        )


VISUAL_STYLES: Tuple[str, ...] = (
    "stylized_meme_composite",
    "real_world_single_shot",
    "real_world_multi_clip",
    "talking_head",
    "animation_2d_3d",
)
CAMERA_LENSES: Tuple[str, ...] = ("fisheye_0.5x", "closeup", "standard")
BACKGROUND_TYPES: Tuple[str, ...] = ("solid_white", "masked_clean", "real_room", "outdoor")
AUDIO_VIBES: Tuple[str, ...] = (
    "cute_high_pitched_voice_plus_music_box",
    "natural_clip_audio",
    "voiceover",
)
REMAKE_FIDELITIES: Tuple[str, ...] = ("concept_1to1", "loose_formula")
REMAKE_MOODS: Tuple[str, ...] = ("cute_wholesome", "funny_absurd", "dramatic", "neutral", "tense")


@dataclass
class SourceVisualSpec:
    """Fail-closed source visual dissection. Caption/bio guesses are not FACT."""

    source_visual_verified: bool
    visual_style: str
    camera_lens: str
    background_type: str
    overlay_props: List[str]
    audio_vibe: str
    mood: str
    preserve_core_visual: str
    contact_sheet_path: Optional[str]
    source_path: Optional[str] = None
    width: int = 0
    height: int = 0
    aspect_ratio: str = ""
    duration_sec: float = 0.0
    shot_count: int = 0
    scene_cut_count: int = 0
    mean_luma: Optional[float] = None
    background_uniformity: Optional[float] = None
    mean_lufs: Optional[float] = None
    max_lufs: Optional[float] = None
    speech_present: bool = False
    visual_anchors: List[str] = field(default_factory=list)
    qa_stamp: str = "BLOCKED"
    unverified_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_visual_verified": bool(self.source_visual_verified),
            "visual_style": self.visual_style,
            "camera_lens": self.camera_lens,
            "background_type": self.background_type,
            "overlay_props": list(self.overlay_props),
            "audio_vibe": self.audio_vibe,
            "mood": self.mood,
            "preserve_core_visual": self.preserve_core_visual,
            "contact_sheet_path": self.contact_sheet_path,
            "source_path": self.source_path,
            "width": int(self.width),
            "height": int(self.height),
            "aspect_ratio": self.aspect_ratio,
            "duration_sec": float(self.duration_sec),
            "shot_count": int(self.shot_count),
            "scene_cut_count": int(self.scene_cut_count),
            "mean_luma": float(self.mean_luma) if self.mean_luma is not None else None,
            "background_uniformity": (
                float(self.background_uniformity) if self.background_uniformity is not None else None
            ),
            "mean_lufs": float(self.mean_lufs) if self.mean_lufs is not None else None,
            "max_lufs": float(self.max_lufs) if self.max_lufs is not None else None,
            "speech_present": bool(self.speech_present),
            "visual_anchors": list(self.visual_anchors),
            "qa_stamp": self.qa_stamp,
            "unverified_reason": self.unverified_reason,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SourceVisualSpec":
        cs = data.get("contact_sheet_path")
        sp = data.get("source_path")
        return cls(
            source_visual_verified=bool(data.get("source_visual_verified", False)),
            visual_style=str(data.get("visual_style") or "real_world_single_shot"),
            camera_lens=str(data.get("camera_lens") or "standard"),
            background_type=str(data.get("background_type") or "real_room"),
            overlay_props=[str(x) for x in (data.get("overlay_props") or []) if str(x).strip()],
            audio_vibe=str(data.get("audio_vibe") or "natural_clip_audio"),
            mood=str(data.get("mood") or "neutral"),
            preserve_core_visual=str(data.get("preserve_core_visual") or ""),
            contact_sheet_path=str(cs) if cs else None,
            source_path=str(sp) if sp else None,
            width=int(data.get("width") or 0),
            height=int(data.get("height") or 0),
            aspect_ratio=str(data.get("aspect_ratio") or ""),
            duration_sec=float(data.get("duration_sec") or 0.0),
            shot_count=int(data.get("shot_count") or 0),
            scene_cut_count=int(data.get("scene_cut_count") or 0),
            mean_luma=float(data["mean_luma"]) if data.get("mean_luma") is not None else None,
            background_uniformity=(
                float(data["background_uniformity"]) if data.get("background_uniformity") is not None else None
            ),
            mean_lufs=float(data["mean_lufs"]) if data.get("mean_lufs") is not None else None,
            max_lufs=float(data["max_lufs"]) if data.get("max_lufs") is not None else None,
            speech_present=bool(data.get("speech_present", False)),
            visual_anchors=[str(x) for x in (data.get("visual_anchors") or []) if str(x).strip()],
            qa_stamp=str(data.get("qa_stamp") or ("PASS" if data.get("source_visual_verified") else "BLOCKED")),
            unverified_reason=str(data["unverified_reason"]) if data.get("unverified_reason") else None,
        )


@dataclass
class CLIEnvelope:
    """Standard JSON envelope emitted by studio CLI subcommands."""

    ok: bool
    status: str
    error_code: Optional[str]
    trace_id: str
    message: str
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "status": self.status,
            "error_code": self.error_code,
            "trace_id": self.trace_id,
            "message": self.message,
            "details": dict(self.details),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CLIEnvelope":
        err = data.get("error_code")
        return cls(
            ok=bool(data.get("ok", False)),
            status=str(data.get("status", "ERROR")),
            error_code=str(err) if err is not None else None,
            trace_id=str(data.get("trace_id", "")),
            message=str(data.get("message", "")),
            details=dict(data.get("details") or {}),
        )


OVERLAY_STYLE_PROFILES: Dict[str, Dict[str, Any]] = {
    "frameless": {
        "mode": "frameless",
        "border_px": 0,
        "outline_px": 1,
        "outline_hex": "#000000",
        "outline_alpha": 0.60,
        "shadow_px": 2,
        "blur_px": 1.5,
        "bg_alpha_max": 0.38,
        "show_grid": False,
        "fade_ms": 250,
        "pill_for_micro_badge": True,
    },
    "hud_panel": {
        "mode": "hud_panel",
        "border_px": 2,
        "outline_px": 2,
        "outline_hex": "#000000",
        "outline_alpha": 0.85,
        "shadow_px": 1,
        "blur_px": 0.0,
        "bg_alpha_max": 0.85,
        "show_grid": True,
        "fade_ms": 150,
        "pill_for_micro_badge": False,
    },
}

_HUD_PRESETS: Tuple[str, ...] = ("cyber-forensics", "retro-console", "paper-comic")
_HUD_MOOD_KEYWORDS: Tuple[str, ...] = ("hud", "cyber", "forensic", "retro", "comic")


def resolve_overlay_profile(preset_id: str = "", mood: str = "") -> Dict[str, Any]:
    """Resolve a shallow copy of the overlay style profile for a preset ID and/or mood."""
    pid = str(preset_id or "").strip().lower()
    mood_low = str(mood or "").strip().lower()
    if pid in _HUD_PRESETS or any(kw in mood_low for kw in _HUD_MOOD_KEYWORDS):
        return dict(OVERLAY_STYLE_PROFILES["hud_panel"])
    return dict(OVERLAY_STYLE_PROFILES["frameless"])
