"""Deterministic QA-01..QA-15 pre-render and publish-pack linter for Muse7-Agency Studio."""
import math
import re
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from core.taint_guard import TaintGuard
from studio.contracts import AssetMode
from studio.growth import audit_compliance, preview_caption_fold, score_hook_bilingual
from studio.presets import LIKENESS_RE, TRADEMARK_IP_RE, load_preset
from studio.shortform import scan_myth_claims

NO_AI_SLOP_PATTERNS: Tuple[Tuple[str, str, re.Pattern], ...] = (
    ("SLOP-01", "di era digital", re.compile(r"di era digital", re.IGNORECASE)),
    ("SLOP-02", "pernahkah kamu/anda berpikir", re.compile(r"pernahkah (?:kamu|anda) berpikir", re.IGNORECASE)),
    ("SLOP-03", "dalam dunia yang terus berkembang", re.compile(r"dalam dunia yang terus berkembang", re.IGNORECASE)),
    ("SLOP-04", "in today's fast-paced", re.compile(r"in today'?s fast-paced", re.IGNORECASE)),
    ("SLOP-05", "have you ever wondered", re.compile(r"have you ever wondered", re.IGNORECASE)),
    ("SLOP-06", "bukan hanya X melainkan", re.compile(r"bukan hanya .{1,60} melainkan", re.IGNORECASE)),
    ("SLOP-07", "tidak hanya X tetapi juga", re.compile(r"tidak hanya .{1,60} tetapi juga", re.IGNORECASE)),
    ("SLOP-08", "it's not just X it's", re.compile(r"it'?s not just .{1,60} it'?s", re.IGNORECASE)),
    ("SLOP-09", "not about X it's about", re.compile(r"not about .{1,60} it'?s about", re.IGNORECASE)),
    ("SLOP-10", "what nobody tells you", re.compile(r"what nobody tells you", re.IGNORECASE)),
    ("SLOP-11", "rahasia yang disembunyikan", re.compile(r"rahasia yang disembunyikan", re.IGNORECASE)),
    ("SLOP-12", "the truth about X nobody", re.compile(r"the truth about .{1,50} nobody", re.IGNORECASE)),
    ("SLOP-13", "here's why that matters", re.compile(r"here'?s why that matters", re.IGNORECASE)),
    ("SLOP-14", "tonton sampai habis", re.compile(r"tonton sampai habis", re.IGNORECASE)),
    ("SLOP-15", "watch till/until the end", re.compile(r"watch (?:till|until) the end", re.IGNORECASE)),
    ("SLOP-16", "like dan subscribe sekarang", re.compile(r"like dan subscribe sekarang", re.IGNORECASE)),
    ("SLOP-17", "mind-blowing", re.compile(r"\bmind-blowing\b", re.IGNORECASE)),
    ("SLOP-18", "game-changer", re.compile(r"\bgame-changer\b", re.IGNORECASE)),
    ("SLOP-19", "revolutionary", re.compile(r"\brevolutionary\b", re.IGNORECASE)),
    ("SLOP-20", "unlock the power", re.compile(r"unlock the power", re.IGNORECASE)),
    ("SLOP-21", "delve into", re.compile(r"\bdelve(?:s|d)? into\b", re.IGNORECASE)),
    ("SLOP-22", "tapestry", re.compile(r"\btapestry\b", re.IGNORECASE)),
    ("SLOP-23", "testament to", re.compile(r"\btestament to\b", re.IGNORECASE)),
    ("SLOP-24", "kesimpulannya adalah", re.compile(r"kesimpulannya adalah", re.IGNORECASE)),
)

ID_STOPWORDS: FrozenSet[str] = frozenset(
    {
        "yang", "dan", "di", "ke", "dari", "ini", "itu", "untuk", "dengan",
        "pada", "adalah", "atau", "dalam", "saat", "bisa", "akan", "tidak",
        "bukan", "kenapa", "cara", "apa", "bagaimana", "karena", "namun",
        "tapi", "maka", "setiap", "hanya", "juga", "agar", "saatnya",
    }
)

EN_STOPWORDS: FrozenSet[str] = frozenset(
    {
        "the", "and", "of", "to", "in", "for", "on", "with", "that", "this",
        "is", "are", "was", "were", "it", "not", "but", "why", "how", "what",
        "from", "by", "as", "at", "or", "an", "be", "can", "will", "if", "when",
    }
)

_TOKEN_RE = re.compile(r"[a-z]+", re.IGNORECASE)
_DIGIT_TOKEN_RE = re.compile(r"\b\d+(?:[.,]\d+)?\b")
_PUNCT_CLUSTER_RE = re.compile(r"[!?]+")
_CONSECUTIVE_CAPS_RE = re.compile(r"\b[A-Z]{2,}\b(?:\s+\b[A-Z]{2,}\b){3,}")
_DOUBLE_QUOTE_RE = re.compile(r'"[^"\n]{2,}"')
_SINGLE_QUOTE_RE = re.compile(r"(?:^|[\s(\[{])'[^'\n]{2,}'(?=$|[\s.,!?;:)\]}])")
_ASPECT_9_16_RE = re.compile(r"\b9\s*:\s*16\b")
_ASPECT_16_9_RE = re.compile(r"\b16\s*:\s*9\b")
_VAGUE_CAMERA_RE = re.compile(
    r"\b(?:"
    r"(?:cinematic|epic|dynamic|dramatic)\s+camera(?:\s+(?:movement|motion|angle|shot))?|"
    r"(?:gerakan\s+)?kamera\s+(?:sinematik|epik|dinamis)|"
    r"gerakan\s+sinematik"
    r")\b",
    re.IGNORECASE,
)
_CONCRETE_CAMERA_RE = re.compile(
    r"\b(?:"
    r"push[\s-]?in|pull[\s-]?out|drift\s+(?:up|down)|dolly|"
    r"slow\s+orbit|camera\s+orbit|orbit\s+pelan|"
    r"pan\s+(?:left|right)|tilt\s+(?:up|down)|"
    r"tracking\s+shot|front[\s-]?tracking|tracking\s+depan|"
    r"hand[\s-]?held\s+(?:camera|shot|micro)|handheld\s+kecil|"
    r"lock[\s-]?off|top[\s-]?down|top\s+view|"
    r"overhead\s+(?:view|shot|angle|camera|flat[\s-]?lay)|"
    r"static\s+(?:tripod|shot|lock)|dutch\s+angle|"
    r"kamera\s+statis|geser\s+(?:kiri|kanan)|sudut\s+atas"
    r")\b",
    re.IGNORECASE,
)

_REALISTIC_DISCLOSURE_TRIGGER_RE = re.compile(
    r"\b(?:"
    r"photorealistic|35mm documentary|real human|human interview|news anchor|"
    r"breaking news|berita terkini|finansial|saham|kripto|investasi|ekonomi|"
    r"sejarah|historical|finance|economy|documentary footage"
    r")\b",
    re.IGNORECASE,
)

_PUBLISH_DISCLOSURE_RE = re.compile(
    r"\b(?:"
    r"ai|artificial\s+intelligence|synthetic|sintetis|ai-generated|"
    r"dibuat\s+dengan\s+ai|rekayasa\s+ai|konten\s+ai"
    r")\b",
    re.IGNORECASE,
)

_NEGATION_PREFIX_RE = re.compile(
    r"\b(?:no|not|never|without|avoid|tanpa|bukan)\s+(?:a\s+|an\s+|any\s+)?$",
    re.IGNORECASE,
)
_OILY_SKIN_RE = re.compile(
    r"\b(?:"
    r"(?:glossy|dewy|shiny)\s+(?:skin|face|forehead|cheeks?|complexion|nose)|"
    r"(?:skin|face|forehead|cheeks?|complexion|nose)\s+(?:is\s+|looks?\s+|with\s+)?(?:glossy|dewy|shiny)"
    r")\b",
    re.IGNORECASE,
)
_CRYING_GRIMACE_RE = re.compile(
    r"\b(?:crying|disgusted\s+frown|nose[\s-]?scrunch)\b",
    re.IGNORECASE,
)
_FINE_FINGER_RE = re.compile(
    r"\b(?:snapping\s+fingers|rapid\s+page\s+flipping|pinching\s+tiny|threading\s+a\s+needle)\b",
    re.IGNORECASE,
)


def _has_unnegated_match(pattern: re.Pattern, text: str) -> Optional[str]:
    for match in pattern.finditer(text):
        prefix = text[max(0, match.start() - 32):match.start()]
        if _NEGATION_PREFIX_RE.search(prefix):
            continue
        return match.group(0)
    return None


def _finding(
    rule_id: str,
    scene_id: str,
    message: str,
    fix_hint: str,
    severity: str = "ERROR",
) -> Dict[str, Any]:
    return {
        "rule_id": rule_id,
        "severity": severity,
        "scene_id": scene_id,
        "message": message,
        "fix_hint": fix_hint,
    }


def _check_slop(text: str, scene_id: str, findings: List[Dict[str, Any]]) -> None:
    if not text:
        return
    for slop_id, slop_desc, slop_re in NO_AI_SLOP_PATTERNS:
        if slop_re.search(text):
            findings.append(
                _finding(
                    "QA-01",
                    scene_id,
                    f"AI-slop phrase {slop_id} ({slop_desc}) detected",
                    "Replace generic AI filler phrase with concrete factual phrasing.",
                )
            )


def _check_language_parity(
    text: str,
    expected_lang: str,
    scene_id: str,
    findings: List[Dict[str, Any]],
) -> None:
    if expected_lang not in ("id", "en"):
        findings.append(
            _finding(
                "QA-15",
                scene_id,
                f"Unsupported language {expected_lang!r} (expected 'id' or 'en')",
                "Set language to 'id' or 'en'.",
            )
        )
        return
    tokens = [t.lower() for t in _TOKEN_RE.findall(text or "")]
    id_hits = sum(1 for t in tokens if t in ID_STOPWORDS)
    en_hits = sum(1 for t in tokens if t in EN_STOPWORDS)

    if expected_lang == "id":
        if (en_hits > id_hits and en_hits >= 2) or (id_hits == 0 and en_hits >= 1):
            findings.append(
                _finding(
                    "QA-15",
                    scene_id,
                    f"Language mismatch for 'id' (id_stopwords={id_hits}, en_stopwords={en_hits})",
                    "Rewrite text in Indonesian to match episode.language='id'.",
                )
            )
    else:
        if (id_hits > en_hits and id_hits >= 2) or (en_hits == 0 and id_hits >= 1):
            findings.append(
                _finding(
                    "QA-15",
                    scene_id,
                    f"Language mismatch for 'en' (en_stopwords={en_hits}, id_stopwords={id_hits})",
                    "Rewrite text in English to match episode.language='en'.",
                )
            )


def _check_title_hygiene(title: str, findings: List[Dict[str, Any]]) -> None:
    clean = str(title or "").strip()
    if not clean or len(clean) > 90:
        findings.append(
            _finding(
                "QA-06",
                "episode",
                f"Title length {len(clean)} must be 1..90 characters",
                "Trim title to <= 90 non-empty characters.",
            )
        )
    clusters = _PUNCT_CLUSTER_RE.findall(clean)
    if len(clusters) > 1:
        findings.append(
            _finding(
                "QA-06",
                "episode",
                f"Title has {len(clusters)} exclamation/question clusters (max 1)",
                "Keep at most one '!' or '?' cluster in title.",
            )
        )
    if _CONSECUTIVE_CAPS_RE.search(clean):
        findings.append(
            _finding(
                "QA-06",
                "episode",
                "Title contains > 3 consecutive ALL-CAPS words",
                "Use natural sentence or title casing without shouting.",
            )
        )


def lint_episode(
    episode: Dict[str, Any],
    host_batch: Optional[Dict[str, Any]] = None,
    assets_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    strict_growth: bool = False,
) -> Dict[str, Any]:
    """Run deterministic QA-01..QA-15 and GROWTH-01..03/05 checks over an episode dict and optional HostSyscallBatch."""
    findings: List[Dict[str, Any]] = []
    guard = TaintGuard()

    ep_id = str(episode.get("episode_id") or "")
    title = str(episode.get("title") or "")
    topic = str(episode.get("topic") or "")
    language = str(episode.get("language") or "")
    aspect_ratio = str(episode.get("aspect_ratio") or "")
    audio_mode = str(episode.get("audio_mode") or "lavfi_ambient").strip().lower()
    asset_mode = str(episode.get("asset_mode") or AssetMode.DEFAULT).strip().lower()
    brief = episode.get("brief_6slot") if isinstance(episode.get("brief_6slot"), dict) else {}
    ai_disclosure = str(brief.get("ai_disclosure") or "")
    scenes = list(episode.get("scenes") or [])

    # QA-06: Title hygiene
    _check_title_hygiene(title, findings)

    # QA-01 & QA-10 on root and brief fields
    root_fields: List[Tuple[str, str]] = [
        ("episode", title),
        ("episode", topic),
    ]
    for bkey in ("hook_tension", "audience_stakes", "core_twist", "proof_evidence", "payoff_loop"):
        root_fields.append(("episode", str(brief.get(bkey) or "")))

    for loc, txt in root_fields:
        _check_slop(txt, loc, findings)
        _, hits = guard.scrub_untrusted_text(txt)
        if hits:
            findings.append(
                _finding(
                    "QA-10",
                    loc,
                    f"TaintGuard detected untrusted pattern(s): {', '.join(hits)}",
                    "Remove prompt-injection directives or secret tokens from text.",
                )
            )

    # QA-04: Non-empty 6-slot fields & S01 <= 3.5s
    required_brief = ("hook_tension", "audience_stakes", "core_twist", "proof_evidence", "payoff_loop", "style_preset")
    empty_brief = [k for k in required_brief if not str(brief.get(k) or "").strip()]
    if empty_brief:
        findings.append(
            _finding(
                "QA-04",
                "episode",
                f"Empty Brief6Slot fields: {', '.join(empty_brief)}",
                "Populate all required Brief6Slot fields.",
            )
        )
    if not scenes:
        findings.append(
            _finding(
                "QA-04",
                "episode",
                "Episode has zero scenes",
                "Add at least one scene with S01 duration_sec <= 3.5.",
            )
        )
    else:
        s01_dur = float(scenes[0].get("duration_sec") or 0.0)
        if s01_dur <= 0.0 or s01_dur > 3.5:
            findings.append(
                _finding(
                    "QA-04",
                    str(scenes[0].get("scene_id") or "S01"),
                    f"Opening scene duration {s01_dur:.2f}s exceeds 3.5s cap",
                    "Shorten S01 opening hook to <= 3.5 seconds.",
                )
            )

    # QA-08: Aspect ratio and preset layout match
    style_id = str(episode.get("style_preset") or brief.get("style_preset") or "").strip()
    style_data: Optional[Dict[str, Any]] = None
    if style_id:
        try:
            style_data = load_preset(style_id, assets_dir=assets_dir, expected_kind="style")
        except (FileNotFoundError, ValueError):
            style_data = None
    char_id = str(episode.get("character_preset") or brief.get("character_preset") or "").strip()
    char_data: Optional[Dict[str, Any]] = None
    if char_id:
        try:
            char_data = load_preset(char_id, assets_dir=assets_dir, expected_kind="character", data_dir=data_dir)
        except (FileNotFoundError, ValueError):
            char_data = None
    if aspect_ratio not in ("9:16", "16:9"):
        findings.append(
            _finding(
                "QA-08",
                "episode",
                f"Unsupported aspect_ratio {aspect_ratio!r} (expected '9:16' or '16:9')",
                "Set aspect_ratio to '9:16' or '16:9'.",
            )
        )
    if style_data is None:
        findings.append(
            _finding(
                "QA-08",
                "episode",
                f"Unknown or invalid style_preset {style_id!r}",
                "Select a valid style preset from assets/presets/.",
            )
        )
    elif style_data.get("card_layout") not in ("split_stat", "center_statement", "forensic_grid"):
        findings.append(
            _finding(
                "QA-08",
                "episode",
                f"Preset {style_id!r} missing valid card_layout",
                "Set preset card_layout to split_stat, center_statement, or forensic_grid.",
            )
        )

    # QA-09: Causal progression for >= 3 scenes
    hook_tension = str(brief.get("hook_tension") or "")
    core_twist = str(brief.get("core_twist") or "")
    if len(scenes) >= 3:
        norm_hook = " ".join(hook_tension.lower().split())
        norm_twist = " ".join(core_twist.lower().split())
        if not norm_twist or norm_twist == norm_hook:
            findings.append(
                _finding(
                    "QA-09",
                    "episode",
                    "Multi-scene episode must have distinct core_twist != hook_tension",
                    "Provide a causal twist distinct from the opening hook_tension.",
                )
            )

    # QA-07: HostSyscallBatch bounds
    batch = host_batch if host_batch is not None else episode.get("host_batch")
    if isinstance(batch, dict):
        items = batch.get("items") or []
        max_calls = int(batch.get("max_calls", 4))
        if len(items) > 4 or max_calls > 4:
            findings.append(
                _finding(
                    "QA-07",
                    "episode",
                    f"HostSyscallBatch exceeds 4 calls (items={len(items)}, max_calls={max_calls})",
                    "Limit HostSyscallBatch to <= 4 total image calls.",
                )
            )
        for item in items:
            if not isinstance(item, dict):
                continue
            dep = item.get("depends_on")
            if dep not in (None, "", "S00"):
                findings.append(
                    _finding(
                        "QA-07",
                        str(item.get("target_id") or "episode"),
                        f"HostSyscallItem depends_on={dep!r} exceeds 1-hop S00 rule",
                        "Set phase-2 depends_on strictly to 'S00'.",
                    )
                )
            iprompt = str(item.get("prompt") or "")
            if LIKENESS_RE.search(iprompt) or TRADEMARK_IP_RE.search(iprompt):
                findings.append(
                    _finding(
                        "QA-13",
                        str(item.get("target_id") or "episode"),
                        "Blocked likeness or trademark IP token in host_batch prompt",
                        "Sanitize prompt to remove real-person likeness and trademark tokens.",
                    )
                )

    # Scene-level checks
    grounding_corpus = f"{brief.get('proof_evidence') or ''} {topic} {title}"
    prev_motion: Optional[str] = None
    total_dur = 0.0
    total_words = 0
    all_narrations: List[str] = []
    all_visuals: List[str] = []
    all_captions: List[str] = []

    for idx, scene in enumerate(scenes):
        sid = str(scene.get("scene_id") or f"S{idx + 1:02d}")
        dur = float(scene.get("duration_sec") or 0.0)
        total_dur += max(0.0, dur)
        narration = str(scene.get("narration") or "")
        visual_prompt = str(scene.get("visual_prompt") or "")
        card_headline = str(scene.get("card_headline") or "")
        card_subtext = str(scene.get("card_subtext") or "")

        all_narrations.append(narration)
        all_visuals.append(visual_prompt)
        total_words += len(narration.split())

        for txt in (narration, visual_prompt, card_headline, card_subtext):
            _check_slop(txt, sid, findings)
            _, hits = guard.scrub_untrusted_text(txt)
            if hits:
                findings.append(
                    _finding(
                        "QA-10",
                        sid,
                        f"TaintGuard detected untrusted pattern(s): {', '.join(hits)}",
                        "Remove prompt-injection directives or secret tokens.",
                    )
                )

        # QA-05: Per-scene Muse clip feasibility advisory (WARN only)
        if math.isfinite(dur) and dur > 0.0:
            if dur > 10.0:
                findings.append(
                    _finding(
                        "QA-05",
                        sid,
                        f"Scene exceeds 10.0s recommended single-clip Muse length ({dur:.1f}s)",
                        "Split into <= 10.0s segments for reliable lip-sync and motion.",
                        severity="WARN",
                    )
                )
            norm_narration = " ".join(str(narration or "").split())
            if norm_narration:
                chars_per_sec = len(norm_narration) / dur
                max_cps = 22.0 if language == "id" else 18.0
                if chars_per_sec > max_cps:
                    findings.append(
                        _finding(
                            "QA-05",
                            sid,
                            f"Narration density {chars_per_sec:.1f} chars/sec exceeds {max_cps:.0f} chars/sec ({language or 'en'}) Muse guideline",
                            "Trim narration copy or extend scene duration for natural lip-sync.",
                            severity="WARN",
                        )
                    )

        # QA-08 aspect conflict in visual prompt
        if aspect_ratio == "9:16" and _ASPECT_16_9_RE.search(visual_prompt) and not _ASPECT_9_16_RE.search(visual_prompt):
            findings.append(
                _finding(
                    "QA-08",
                    sid,
                    "visual_prompt specifies 16:9 inside a 9:16 episode",
                    "Align visual_prompt framing with 9:16 vertical aspect.",
                )
            )
        elif aspect_ratio == "16:9" and _ASPECT_9_16_RE.search(visual_prompt) and not _ASPECT_16_9_RE.search(visual_prompt):
            findings.append(
                _finding(
                    "QA-08",
                    sid,
                    "visual_prompt specifies 9:16 inside a 16:9 episode",
                    "Align visual_prompt framing with 16:9 landscape aspect.",
                )
            )

        # QA-08: Realistic human UGC anti-artifact advisory (visual_prompt only, WARN only)
        if ai_disclosure == "realistic_synthetic" and asset_mode != "programmatic" and visual_prompt:
            oily_hit = _has_unnegated_match(_OILY_SKIN_RE, visual_prompt)
            if oily_hit:
                findings.append(
                    _finding(
                        "QA-08",
                        sid,
                        f"Oily-skin trigger {oily_hit!r} in realistic visual_prompt can cause plastic glare",
                        "Use 'natural soft sheen' instead of glossy/dewy/shiny skin wording.",
                        severity="WARN",
                    )
                )
            grimace_hit = _has_unnegated_match(_CRYING_GRIMACE_RE, visual_prompt)
            if grimace_hit:
                findings.append(
                    _finding(
                        "QA-08",
                        sid,
                        f"Extreme facial distortion trigger {grimace_hit!r} in realistic visual_prompt",
                        "Use brief lip-press, quiet head-shake, relaxed forehead instead.",
                        severity="WARN",
                    )
                )
            finger_hit = _has_unnegated_match(_FINE_FINGER_RE, visual_prompt)
            if finger_hit:
                findings.append(
                    _finding(
                        "QA-08",
                        sid,
                        f"Fine-finger dexterity trap {finger_hit!r} in realistic visual_prompt risks hand artifacts",
                        "Replace with clear larger hand gestures.",
                        severity="WARN",
                    )
                )

        # QA-02 & QA-03: Camera motion & bounds
        cam = scene.get("camera") if isinstance(scene.get("camera"), dict) else {}
        motion = str(cam.get("motion") or "").strip()
        z0 = float(cam.get("zoom_start", 1.0))
        z1 = float(cam.get("zoom_end", 1.0))
        px0 = float(cam.get("pan_x_start", 0.0))
        px1 = float(cam.get("pan_x_end", 0.0))
        py0 = float(cam.get("pan_y_start", 0.0))
        py1 = float(cam.get("pan_y_end", 0.0))
        roll = float(cam.get("roll_deg", 0.0))

        zoom_delta = abs(z1 - z0)
        pan_delta = max(abs(px1 - px0), abs(py1 - py0))
        if zoom_delta < 0.03 and pan_delta < 0.02:
            findings.append(
                _finding(
                    "QA-02",
                    sid,
                    f"Camera is effectively static (zoom_delta={zoom_delta:.3f}, pan_delta={pan_delta:.3f})",
                    "Use a 4-axis preset with >= 0.03 zoom or >= 0.02 pan delta.",
                )
            )
        if prev_motion is not None and motion and motion == prev_motion:
            findings.append(
                _finding(
                    "QA-02",
                    sid,
                    f"Consecutive scenes share identical camera.motion {motion!r}",
                    "Alternate camera.motion across consecutive scenes.",
                )
            )
        prev_motion = motion

        if _VAGUE_CAMERA_RE.search(visual_prompt) and not _CONCRETE_CAMERA_RE.search(visual_prompt):
            findings.append(
                _finding(
                    "QA-02",
                    sid,
                    "Vague camera phrasing detected in visual_prompt without a concrete camera move",
                    "Replace vague camera words with a concrete 1-move-1-emotion directive (e.g., push-in, slow orbit, lateral dolly, static lock-off, subtle handheld, front tracking, or top-down lock-off).",
                )
            )

        if not (1.00 <= z0 <= 1.25 and 1.00 <= z1 <= 1.25):
            findings.append(
                _finding(
                    "QA-03",
                    sid,
                    f"Camera zoom out of bounds [1.00, 1.25]: {z0:.3f}->{z1:.3f}",
                    "Clamp zoom_start and zoom_end within [1.00, 1.25].",
                )
            )
        if max(abs(px0), abs(px1), abs(py0), abs(py1)) > 0.12:
            findings.append(
                _finding(
                    "QA-03",
                    sid,
                    "Camera pan exceeds [-0.12, 0.12] bound",
                    "Keep pan_x and pan_y within [-0.12, 0.12].",
                )
            )
        if abs(roll) > 3.0:
            findings.append(
                _finding(
                    "QA-03",
                    sid,
                    f"Camera roll_deg={roll:.2f} exceeds [-3.0, 3.0]",
                    "Keep |roll_deg| <= 3.0.",
                )
            )
        if abs(roll) >= 0.1 and min(z0, z1) < 1.08:
            findings.append(
                _finding(
                    "QA-03",
                    sid,
                    f"Roll {roll:.2f} deg requires min zoom >= 1.08 overscan (got {min(z0, z1):.3f})",
                    "Increase zoom_start/zoom_end to >= 1.08 when roll_deg != 0.",
                )
            )

        # QA-11: CaptionChunk bounds
        captions = scene.get("captions") or []
        for cidx, chunk in enumerate(captions):
            if not isinstance(chunk, dict):
                continue
            ctext = str(chunk.get("text") or "").strip()
            all_captions.append(ctext)
            cwords = ctext.split()
            if not (1 <= len(cwords) <= 4) or len(ctext) > 28:
                findings.append(
                    _finding(
                        "QA-11",
                        sid,
                        f"Caption[{cidx}] {ctext!r} violates 1..4 words / <= 28 chars",
                        "Split caption into 1..4 word chunks <= 28 characters.",
                    )
                )
            st = float(chunk.get("start_sec", 0.0))
            en = float(chunk.get("end_sec", 0.0))
            if st < 0.0 or en <= st or en > dur + 0.05:
                findings.append(
                    _finding(
                        "QA-11",
                        sid,
                        f"Caption[{cidx}] timing [{st:.2f}, {en:.2f}] invalid for scene dur={dur:.2f}s",
                        "Ensure 0 <= start_sec < end_sec <= duration_sec.",
                    )
                )
            if "y_pct" in chunk:
                yp = float(chunk["y_pct"])
                if aspect_ratio == "9:16" and not (60.0 <= yp <= 74.0):
                    findings.append(
                        _finding("QA-11", sid, f"Caption y_pct={yp} outside 9:16 [60, 74]", "Move caption into safe y zone.")
                    )
                elif aspect_ratio == "16:9" and not (76.0 <= yp <= 88.0):
                    findings.append(
                        _finding("QA-11", sid, f"Caption y_pct={yp} outside 16:9 [76, 88]", "Move caption into safe y zone.")
                    )
            if "margin_left_pct" in chunk or "margin_right_pct" in chunk:
                ml = float(chunk.get("margin_left_pct", 10.0))
                mr = float(chunk.get("margin_right_pct", 15.0))
                min_l, min_r = (8.0, 15.0) if aspect_ratio == "9:16" else (10.0, 10.0)
                if ml < min_l or mr < min_r:
                    findings.append(
                        _finding(
                            "QA-11",
                            sid,
                            f"Caption margins L={ml}%, R={mr}% below {aspect_ratio} minimum ({min_l}%, {min_r}%)",
                            "Increase left/right caption margins into safe zone.",
                        )
                    )

        # QA-12: No quoted dialogue in visual_prompt; digits after S01 must be grounded
        if _DOUBLE_QUOTE_RE.search(visual_prompt) or _SINGLE_QUOTE_RE.search(visual_prompt):
            findings.append(
                _finding(
                    "QA-12",
                    sid,
                    "Quoted dialogue/speech string detected in visual_prompt",
                    "Describe visual action without quoted dialogue or speech bubbles.",
                )
            )
        if idx >= 1:
            for num_tok in _DIGIT_TOKEN_RE.findall(narration):
                if num_tok not in grounding_corpus:
                    findings.append(
                        _finding(
                            "QA-12",
                            sid,
                            f"Ungrounded numeric token {num_tok!r} in narration after S01",
                            "Add supporting statistic to brief_6slot.proof_evidence or remove ungrounded digit.",
                        )
                    )

        # QA-13: Likeness and trademark tokens
        if LIKENESS_RE.search(visual_prompt) or LIKENESS_RE.search(narration):
            findings.append(
                _finding(
                    "QA-13",
                    sid,
                    "Blocked real-person likeness or voice-cloning trigger detected",
                    "Use stylized fictional character descriptions without real-person likeness.",
                )
            )
        if TRADEMARK_IP_RE.search(visual_prompt):
            findings.append(
                _finding(
                    "QA-13",
                    sid,
                    "Blocked trademarked studio/IP token detected in visual_prompt",
                    "Replace trademarked studio/character names with generic visual descriptors.",
                )
            )

    # QA-05: WPM ceiling
    max_wpm = 95.0 if audio_mode == "lavfi_ambient" else 145.0
    if total_dur > 0.0:
        actual_wpm = (total_words / total_dur) * 60.0
        if actual_wpm > max_wpm:
            findings.append(
                _finding(
                    "QA-05",
                    "episode",
                    f"Narration pace {actual_wpm:.1f} WPM exceeds {max_wpm:.0f} WPM limit for {audio_mode}",
                    "Trim scene narration word count or switch to speech audio.",
                )
            )
    pacing_wpm = brief.get("pacing_wpm")
    if isinstance(pacing_wpm, (int, float)) and not isinstance(pacing_wpm, bool):
        if float(pacing_wpm) > max_wpm:
            findings.append(
                _finding(
                    "QA-05",
                    "episode",
                    f"brief_6slot.pacing_wpm={pacing_wpm} exceeds {max_wpm:.0f} WPM limit for {audio_mode}",
                    "Lower pacing_wpm within audio_mode budget.",
                )
            )

    # QA-14: Synthetic media disclosure
    disclosure = ai_disclosure
    if disclosure not in ("stylized_exempt", "realistic_synthetic"):
        findings.append(
            _finding(
                "QA-14",
                "episode",
                f"Invalid ai_disclosure {disclosure!r}",
                "Set ai_disclosure to 'stylized_exempt' or 'realistic_synthetic'.",
            )
        )
    else:
        char_visual_mode = str(char_data.get("visual_mode") or "").strip().lower() if isinstance(char_data, dict) else ""
        char_needs_realistic = (
            char_visual_mode in ("photorealistic_fictional", "self_photo")
            and asset_mode != "programmatic"
        )
        needs_realistic = bool(
            (style_data and style_data.get("ai_disclosure_default") == "realistic_synthetic")
            or char_needs_realistic
            or _REALISTIC_DISCLOSURE_TRIGGER_RE.search(f"{title} {topic} {' '.join(all_visuals)}")
        )
        if needs_realistic and disclosure != "realistic_synthetic":
            findings.append(
                _finding(
                    "QA-14",
                    "episode",
                    "Realistic human/news/finance/history style or topic requires ai_disclosure='realistic_synthetic'",
                    "Set brief_6slot.ai_disclosure to 'realistic_synthetic'.",
                )
            )

    # QA-15: Language parity across hook, narration, captions
    parity_corpus = " ".join([hook_tension] + all_narrations + all_captions)
    _check_language_parity(parity_corpus, language, "episode", findings)

    # GROWTH-01..03 advisories (WARN by default, ERROR when strict_growth=True)
    growth_sev = "ERROR" if strict_growth else "WARN"
    growth_lang = language if language in ("id", "en") else "id"
    s01_narration = str(scenes[0].get("narration") or "").strip() if scenes else ""
    hook_candidate = s01_narration or title
    hook_scene_id = str(scenes[0].get("scene_id") or "S01") if (scenes and s01_narration) else "episode"
    hook_res = score_hook_bilingual(hook_candidate, lang=growth_lang)
    if int(hook_res.get("score", 0)) < 50:
        breakers = ", ".join(hook_res.get("dealbreakers") or [])
        detail_suffix = f" (dealbreakers: {breakers})" if breakers else ""
        findings.append(
            _finding(
                "GROWTH-01",
                hook_scene_id,
                f"Opening hook scored {hook_res['score']}/100 ({hook_res['tier']}){detail_suffix}",
                "Front-load concrete stakes, specificity, or direct address without generic greetings/cliches.",
                severity=growth_sev,
            )
        )

    brief_parts = [
        str(brief.get(k) or "")
        for k in ("hook_tension", "audience_stakes", "core_twist", "proof_evidence", "payoff_loop")
    ]
    compliance_corpus = " ".join(p for p in ([title, topic] + brief_parts + all_narrations) if p.strip())
    if compliance_corpus:
        comp_res = audit_compliance(compliance_corpus, category="general", assets_dir=assets_dir)
        for cf in comp_res.get("findings") or []:
            rule_id = str(cf.get("rule_id") or "")
            if rule_id == "AFF-DISC-01":
                findings.append(
                    _finding(
                        "GROWTH-03",
                        "episode",
                        "Missing affiliate/paid disclosure despite affiliate trigger cues",
                        str(cf.get("suggestion") or "Add explicit disclosure such as #ad, #iklan, or #affiliate."),
                        severity=growth_sev,
                    )
                )
            else:
                findings.append(
                    _finding(
                        "GROWTH-02",
                        "episode",
                        f"Compliance advisory {rule_id} ({cf.get('domain')}): matched {cf.get('matched_text')!r} [{cf.get('status')}]",
                        str(cf.get("suggestion") or "Review and soften unverified or risky claims."),
                        severity=growth_sev,
                    )
                )

    # GROWTH-05: evidence-graded myth-claim scan (QA-SF03)
    if compliance_corpus:
        for hit in scan_myth_claims(compliance_corpus)["findings"]:
            if hit["status"] == "fail":
                findings.append(
                    _finding(
                        "GROWTH-05",
                        "episode",
                        f"Myth claim {hit['myth_id']}: {hit['matched_text']!r}",
                        hit["suggestion"],
                        severity=growth_sev,
                    )
                )

    error_count = sum(1 for f in findings if f["severity"] == "ERROR")
    warn_count = sum(1 for f in findings if f["severity"] != "ERROR")
    return {
        "episode_id": ep_id,
        "passed": error_count == 0,
        "error_count": error_count,
        "warn_count": warn_count,
        "findings": findings,
    }


def lint_publish_pack(
    text: str,
    language: str,
    ai_disclosure: str,
    title: str = "",
) -> List[Dict[str, Any]]:
    """Validate publish_pack.md copy against QA-01, QA-06, QA-10, QA-14, QA-15, and GROWTH-04/05."""
    findings: List[Dict[str, Any]] = []
    guard = TaintGuard()

    if title:
        _check_title_hygiene(title, findings)
    _check_slop(text, "publish_pack", findings)
    if title:
        _check_slop(title, "publish_pack", findings)

    _, hits = guard.scrub_untrusted_text(text)
    if hits:
        findings.append(
            _finding(
                "QA-10",
                "publish_pack",
                f"TaintGuard detected untrusted pattern(s) in publish pack: {', '.join(hits)}",
                "Remove prompt-injection or secret text from publish_pack.md.",
            )
        )

    if ai_disclosure == "realistic_synthetic" and not _PUBLISH_DISCLOSURE_RE.search(text or ""):
        findings.append(
            _finding(
                "QA-14",
                "publish_pack",
                "publish_pack.md missing synthetic/AI disclosure notice required by realistic_synthetic",
                "Include an explicit AI-generated / synthetic media disclosure line.",
            )
        )

    _check_language_parity(text, language, "publish_pack", findings)

    # GROWTH-04: Caption fold & hashtag hygiene advisory (WARN)
    raw_pp = str(text or "")
    caption_block: Optional[str] = None
    cap_match = re.search(
        r"(?:^|\n)##\s+(?:caption|social\s+copy|deskripsi)[^\n]*\n(.*?)(?=\n##\s+|\Z)",
        raw_pp,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if cap_match:
        caption_block = cap_match.group(1).strip()
    else:
        ig_sec = re.search(
            r"(?:^|\n)###\s+3\.\s+Instagram\s+Reels[^\n]*\n(.*?)(?=\n#{2,3}\s+|\Z)",
            raw_pp,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if ig_sec:
            ig_line = re.search(
                r"(?:^|\n)-\s*(?:caption|keterangan)\s*:\s*(.+)",
                ig_sec.group(1),
                flags=re.IGNORECASE,
            )
            if ig_line:
                caption_block = ig_line.group(1).strip()
        if caption_block is None:
            any_line = re.search(
                r"(?:^|\n)-\s*(?:caption|keterangan)\s*:\s*(.+)",
                raw_pp,
                flags=re.IGNORECASE,
            )
            if any_line:
                caption_block = any_line.group(1).strip()

    if caption_block:
        fold_res = preview_caption_fold(caption_block, platform="instagram")
        if fold_res["total_chars"] > 125 or fold_res["hashtag_count"] > 5:
            reasons: List[str] = []
            if fold_res["total_chars"] > 125:
                reasons.append(f"length {fold_res['total_chars']} > 125 chars above IG fold")
            if fold_res["hashtag_count"] > 5:
                reasons.append(f"hashtags {fold_res['hashtag_count']} > 5")
            findings.append(
                _finding(
                    "GROWTH-04",
                    "publish_pack",
                    f"Caption fold/hashtag advisory: {'; '.join(reasons)}",
                    "Move the primary hook inside the first 125 characters and keep hashtags <= 5.",
                    severity="WARN",
                )
            )

    # GROWTH-05: evidence-graded myth-claim scan (QA-SF03, WARN in publish pack)
    for hit in scan_myth_claims(raw_pp)["findings"]:
        if hit["status"] == "fail":
            findings.append(
                _finding(
                    "GROWTH-05",
                    "publish_pack",
                    f"Myth claim {hit['myth_id']}: {hit['matched_text']!r}",
                    hit["suggestion"],
                    severity="WARN",
                )
            )
    return findings
