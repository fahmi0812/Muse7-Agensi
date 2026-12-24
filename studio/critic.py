"""Single-objective and anti-slop critic for briefs, treating generic first drafts as unfinished."""
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from studio.analytics import VALID_OBJECTIVES
from studio.feedback import match_learned_rules, relevant_rules_for_topic
from studio.growth import score_hook_bilingual
from tools.unslop import scan_unslop

CRITIC_SAFE_DRAFT_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("safe_cek_celah", re.compile(r"cek celah penting pada", re.IGNORECASE)),
    ("safe_banyak_keliru", re.compile(r"banyak yang keliru saat menilai", re.IGNORECASE)),
    ("safe_notice_bottleneck", re.compile(r"notice the hidden bottleneck inside", re.IGNORECASE)),
    ("safe_most_setups", re.compile(r"most setups miss why", re.IGNORECASE)),
    ("safe_impact_on", re.compile(r"\bimpact on\b", re.IGNORECASE)),
    ("safe_observed_evidence", re.compile(r"observed evidence for", re.IGNORECASE)),
    ("safe_actionable_takeaway", re.compile(r"actionable takeaway on", re.IGNORECASE)),
    ("safe_bukti_pengukuran", re.compile(r"bukti pengukuran menunjukkan lonjakan", re.IGNORECASE)),
)

CRITIC_AI_POLISH_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("polish_furthermore", re.compile(r"\bfurthermore\b", re.IGNORECASE)),
    ("polish_moreover", re.compile(r"\bmoreover\b", re.IGNORECASE)),
    ("polish_in_conclusion", re.compile(r"\bin conclusion\b", re.IGNORECASE)),
    ("polish_important_to_note", re.compile(r"it(?:'s| is) important to note", re.IGNORECASE)),
    ("polish_seamless", re.compile(r"\bseamless(?:ly)?\b", re.IGNORECASE)),
    ("polish_elevate", re.compile(r"\belevate your\b", re.IGNORECASE)),
    ("polish_unlock", re.compile(r"\bunlock(?:ing)? (?:the|your)\b", re.IGNORECASE)),
    ("polish_empower", re.compile(r"\bempower(?:s|ing)?\b", re.IGNORECASE)),
    ("polish_robust", re.compile(r"\brobust (?:solution|framework|approach)\b", re.IGNORECASE)),
    ("polish_cutting_edge", re.compile(r"\bcutting-edge\b", re.IGNORECASE)),
    ("polish_meticulously", re.compile(r"\bmeticulously\b", re.IGNORECASE)),
    ("polish_utilize", re.compile(r"\butilize[sd]?\b", re.IGNORECASE)),
    ("polish_landscape", re.compile(r"\blandscape of\b", re.IGNORECASE)),
    ("polish_selain_itu", re.compile(r"\bselain itu\b", re.IGNORECASE)),
    ("polish_dengan_demikian", re.compile(r"\bdengan demikian\b", re.IGNORECASE)),
    ("polish_pada_akhirnya", re.compile(r"\bpada akhirnya\b", re.IGNORECASE)),
    ("polish_secara_keseluruhan", re.compile(r"\bsecara keseluruhan\b", re.IGNORECASE)),
    ("polish_mari_kita", re.compile(r"\bmari kita\b", re.IGNORECASE)),
    ("polish_sangat_penting", re.compile(r"sangat penting untuk", re.IGNORECASE)),
)

_HUMAN_VOICE_RE = re.compile(
    r"\b(?:gue|aku|kamu|lu|lo|sih|kok|dong|nih|ya|deh|i'm|don't|can't|it's|that's|you're)\b",
    re.IGNORECASE,
)
_CTA_BUCKETS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("follows", re.compile(r"\b(?:follow|ikuti|follow akun|klik follow)\b", re.IGNORECASE)),
    ("replies", re.compile(r"\b(?:comment|komentar|reply|balas|tulis di komen)\b", re.IGNORECASE)),
    ("leads", re.compile(r"\b(?:dm|whatsapp|daftar|lead|konsultasi|isi form)\b", re.IGNORECASE)),
    ("clicks", re.compile(r"\b(?:klik|click|link bio|keranjang|tap link)\b", re.IGNORECASE)),
    ("saves", re.compile(r"\b(?:save|simpan|bookmark)\b", re.IGNORECASE)),
    ("watch_complete", re.compile(r"\b(?:tonton sampai|watch till|watch until|stay until)\b", re.IGNORECASE)),
)
_MULTI_OBJECTIVE_RE = re.compile(
    r"\b(?:follow|subscribe|like|comment|share|klik|click|beli|buy|daftar)\b",
    re.IGNORECASE,
)


def _finding(
    rule_id: str,
    scene_id: str,
    message: str,
    fix_hint: str,
    severity: str,
    matched_span: str = "",
) -> Dict[str, Any]:
    payload = {
        "rule_id": rule_id,
        "severity": severity,
        "scene_id": scene_id,
        "message": message,
        "fix_hint": fix_hint,
    }
    if matched_span:
        payload["matched_span"] = matched_span
    return payload


def _episode_corpus(episode: Dict[str, Any]) -> str:
    brief = episode.get("brief_6slot") if isinstance(episode.get("brief_6slot"), dict) else {}
    parts = [
        str(episode.get("title") or ""),
        str(episode.get("topic") or ""),
        str(brief.get("hook_tension") or ""),
        str(brief.get("audience_stakes") or ""),
        str(brief.get("core_twist") or ""),
        str(brief.get("proof_evidence") or ""),
        str(brief.get("payoff_loop") or ""),
    ]
    for scene in episode.get("scenes") or []:
        if isinstance(scene, dict):
            parts.append(str(scene.get("narration") or ""))
    return " ".join(p for p in parts if p.strip())


def normalize_objective(objective: Optional[str]) -> str:
    clean = str(objective or "").strip().lower()
    if not clean:
        return ""
    if clean not in VALID_OBJECTIVES:
        raise ValueError(f"Unknown objective {objective!r} (expected {VALID_OBJECTIVES})")
    return clean


def evaluate_critic(
    episode: Dict[str, Any],
    objective: Optional[str] = None,
    strict: bool = False,
    learned_rules: Optional[Sequence[Dict[str, Any]]] = None,
    data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Evaluate one measurable objective, reject safe first drafts, and flag AI-polished copy."""
    findings: List[Dict[str, Any]] = []
    sev = "ERROR" if strict else "WARN"
    bound = normalize_objective(objective)
    corpus = _episode_corpus(episode)
    language = str(episode.get("language") or "id")
    topic = str(episode.get("topic") or episode.get("title") or "")

    if not bound:
        findings.append(
            _finding(
                "CRITIC-01",
                "episode",
                "No single measurable objective is bound to this piece",
                "Bind exactly one objective: follows, replies, leads, clicks, watch_complete, or saves.",
                sev,
            )
        )
    else:
        cta_hits = [name for name, pattern in _CTA_BUCKETS if pattern.search(corpus)]
        competing = [name for name in cta_hits if name != bound]
        if competing:
            findings.append(
                _finding(
                    "CRITIC-02",
                    "episode",
                    f"Copy asks for competing actions {competing} while objective is {bound}",
                    f"Keep one CTA that serves the bound objective '{bound}'.",
                    sev,
                )
            )
        generic_ctas = _MULTI_OBJECTIVE_RE.findall(corpus)
        unique_ctas = {tok.lower() for tok in generic_ctas}
        if len(unique_ctas) >= 3:
            findings.append(
                _finding(
                    "CRITIC-02",
                    "episode",
                    f"Copy stacks {len(unique_ctas)} generic CTAs instead of one measurable objective",
                    "Drop extra like/subscribe/share asks and keep the single bound objective.",
                    sev,
                )
            )

    safe_hits = [name for name, pattern in CRITIC_SAFE_DRAFT_PATTERNS if pattern.search(corpus)]
    if safe_hits:
        findings.append(
            _finding(
                "CRITIC-03",
                "episode",
                f"Generic safe first-draft phrasing detected: {', '.join(safe_hits)}",
                "Replace template lines with a specific stake, proof, and overlooked angle.",
                sev,
            )
        )

    polish_hits = [name for name, pattern in CRITIC_AI_POLISH_PATTERNS if pattern.search(corpus)]
    human_voice = bool(_HUMAN_VOICE_RE.search(corpus))
    if polish_hits and not human_voice:
        findings.append(
            _finding(
                "CRITIC-04",
                "episode",
                f"Over-polished AI-sounding copy without spoken human voice: {', '.join(polish_hits)}",
                "Rewrite in plain spoken language with concrete nouns; keep contractions or local particles.",
                sev,
            )
        )
    elif len(polish_hits) >= 2:
        findings.append(
            _finding(
                "CRITIC-04",
                "episode",
                f"Stacked polished transitions detected: {', '.join(polish_hits)}",
                "Cut formal transitions and keep a natural human cadence.",
                sev,
            )
        )

    unslop_hits = scan_unslop(corpus, severity=sev)
    for hit in unslop_hits:
        findings.append(
            _finding(
                str(hit["rule_id"]),
                "episode",
                f"{hit['message']}: {hit['matched_span']}",
                str(hit["fix_hint"]),
                sev,
                matched_span=str(hit["matched_span"]),
            )
        )

    scenes = list(episode.get("scenes") or [])
    hook_text = ""
    if scenes and isinstance(scenes[0], dict):
        hook_text = str(scenes[0].get("narration") or "")
    if not hook_text:
        brief = episode.get("brief_6slot") if isinstance(episode.get("brief_6slot"), dict) else {}
        hook_text = str(brief.get("hook_tension") or episode.get("title") or "")
    hook_lang = language if language in ("id", "en") else "id"
    hook_res = score_hook_bilingual(hook_text, lang=hook_lang)
    if int(hook_res.get("score", 0)) < 50:
        findings.append(
            _finding(
                "CRITIC-05",
                str(scenes[0].get("scene_id") or "S01") if scenes else "episode",
                f"Opening hook scored {hook_res.get('score')}/100 ({hook_res.get('tier')})",
                "Front-load a concrete stake or specific number in the first line.",
                sev,
            )
        )

    rules = list(learned_rules) if learned_rules is not None else relevant_rules_for_topic(
        topic, limit=8, data_dir=data_dir
    )
    for hit in match_learned_rules(corpus, rules):
        findings.append(
            _finding(
                "CRITIC-06",
                "episode",
                f"Learned rule repeated: {hit.get('rule_text')}",
                "Apply the recorded fix before compiling or publishing this piece.",
                "ERROR" if strict or str(hit.get("severity")) == "ERROR" else "WARN",
            )
        )

    error_count = sum(1 for item in findings if item["severity"] == "ERROR")
    warn_count = sum(1 for item in findings if item["severity"] != "ERROR")
    return {
        "episode_id": str(episode.get("episode_id") or ""),
        "objective": bound,
        "strict": bool(strict),
        "passed": error_count == 0,
        "error_count": error_count,
        "warn_count": warn_count,
        "human_voice": human_voice,
        "safe_draft_hits": safe_hits,
        "polish_hits": polish_hits,
        "unslop_hits": unslop_hits,
        "learned_rules": rules,
        "findings": findings,
        "hook_score": hook_res,
    }
