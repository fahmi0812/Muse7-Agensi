"""Layer-2 strict leaf for creator growth diagnostics, compliance auditing, and analytics."""
import csv
import io
import json
import math
import re
import statistics
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.taint_guard import (
    TaintGuard,
    canonicalize_for_captcha,
    check_captcha_text,
    read_safe_text_file,
    strip_control_and_bidi,
)

_VALID_COMPLIANCE_CATEGORIES: Tuple[str, ...] = (
    "general",
    "skincare",
    "health",
    "finance",
    "supplement",
    "affiliate",
)
_NEGATION_RE = re.compile(
    r"\b(?:bukan|jangan|tidak|tanpa|not|never|avoid|don't|dont)\b",
    re.IGNORECASE,
)
_LEET_MAP = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t"})
_SPACED_LETTERS_RE = re.compile(r"\b(?:[a-z](?:[.\s_-]+[a-z]){2,})\b", re.IGNORECASE)
_HASHTAG_RE = re.compile(r"#[A-Za-z0-9_]+")

_HOOK_GREETING_RES: Tuple[Tuple[str, re.Pattern], ...] = (
    ("greeting_hey_guys", re.compile(r"\bhey\s+guys\b", re.IGNORECASE)),
    ("greeting_welcome_back", re.compile(r"\bwelcome\s+back\b", re.IGNORECASE)),
    ("greeting_whats_up", re.compile(r"\bwhat'?s\s+up\b", re.IGNORECASE)),
    ("greeting_halo_guys", re.compile(r"\bhalo\s+guys\b", re.IGNORECASE)),
    ("greeting_hai_semua", re.compile(r"\bhai\s+semua\b", re.IGNORECASE)),
    ("greeting_assalamualaikum_teman", re.compile(r"\bassalamu'?alaikum\s+teman\b", re.IGNORECASE)),
)
_HOOK_PREAMBLE_RES: Tuple[Tuple[str, re.Pattern], ...] = (
    ("preamble_in_this_video", re.compile(r"\bin\s+this\s+video\b", re.IGNORECASE)),
    ("preamble_today_i_want", re.compile(r"\btoday\s+i\s+want\s+to\b", re.IGNORECASE)),
    ("preamble_di_video_ini", re.compile(r"\bdi\s+video\s+ini\b", re.IGNORECASE)),
    ("preamble_hari_ini_kita", re.compile(r"\bhari\s+ini\s+kita\s+akan\b", re.IGNORECASE)),
)
_HOOK_CLICHE_RES: Tuple[Tuple[str, re.Pattern], ...] = (
    ("cliche_stop_scrolling", re.compile(r"\bstop\s+scrolling\b", re.IGNORECASE)),
    ("cliche_jangan_scroll", re.compile(r"\bjangan\s+scroll\b", re.IGNORECASE)),
)

_SPECIFICITY_RE = re.compile(
    r"(?:\b\d+(?:[.,]\d+)?%?\b|\b(?:rb|ribu|jt|juta|gocap|ceban|setengah\s+juta|detik|menit|hari|minggu|bulan|tahun|rp|usd)\b|%)",
    re.IGNORECASE,
)
_STAKES_RE = re.compile(
    r"\b(?:boncos|rungkad|rugi|jebol|bruntusan|gagal|bahaya|parah|fatal|bocor|hancur|salah|hilang|habis|"
    r"mistake|lose|loss|waste|wasted|wrong|stop|danger|broken|fail|failed|risk|cost|costly|regret)\b",
    re.IGNORECASE,
)
_ADDRESS_EXPLICIT_RE = re.compile(
    r"\b(?:you|your|you're|you'll|kamu|anda|lu|lo|kalian|bund|bro|kak|bestie)\b",
    re.IGNORECASE,
)
_ADDRESS_PRO_DROP_RE = re.compile(
    r"^(?:masih|pernah|jangan|coba|tahu|tau|yakin)\s+|\?",
    re.IGNORECASE,
)

_RETENTION_POS_ALIASES: Tuple[str, ...] = (
    "second",
    "seconds",
    "timestamp_sec",
    "time_sec",
    "video_position_pct",
    "position_pct",
    "position",
)
_RETENTION_VAL_ALIASES: Tuple[str, ...] = (
    "retention_pct",
    "audience_retention_pct",
    "retention",
    "pct",
    "percent",
    "remaining_pct",
)
_OUTLIER_ACCOUNT_ALIASES: Tuple[str, ...] = ("account", "creator", "channel", "handle")
_OUTLIER_VIEWS_ALIASES: Tuple[str, ...] = ("views", "view_count", "plays")
_OUTLIER_TITLE_ALIASES: Tuple[str, ...] = ("title", "caption", "video_title", "hook")
_OUTLIER_ID_ALIASES: Tuple[str, ...] = ("video_id", "id", "url")

_RUBRIC_DIMENSIONS: Tuple[str, ...] = (
    "real_problem",
    "money",
    "adoption",
    "immediate_appeal",
    "fun",
    "defensibility",
    "simplicity",
    "distribution",
)
_RUBRIC_WEIGHTS: Dict[str, Dict[str, float]] = {
    "make_money": {
        "real_problem": 2.0,
        "money": 2.0,
        "adoption": 1.0,
        "immediate_appeal": 1.0,
        "fun": 1.0,
        "defensibility": 1.0,
        "simplicity": 1.0,
        "distribution": 1.0,
    },
    "open_source": {
        "real_problem": 2.0,
        "money": 1.0,
        "adoption": 2.0,
        "immediate_appeal": 1.0,
        "fun": 1.0,
        "defensibility": 1.0,
        "simplicity": 1.0,
        "distribution": 1.0,
    },
    "fun": {
        "real_problem": 1.0,
        "money": 1.0,
        "adoption": 1.0,
        "immediate_appeal": 2.0,
        "fun": 2.0,
        "defensibility": 1.0,
        "simplicity": 1.0,
        "distribution": 1.0,
    },
}

_FOLD_LIMITS: Dict[str, int] = {
    "instagram": 125,
    "tiktok": 100,
    "youtube": 60,
    "shorts": 60,
    "reels": 125,
}


def _count_leading_emojis(text: str, prefix_len: int = 12) -> int:
    head = text[:prefix_len]
    count = 0
    for ch in head:
        cp = ord(ch)
        if (0x1F300 <= cp <= 0x1FAFF) or (0x2600 <= cp <= 0x27BF):
            count += 1
    return count


def _fold_algospeak(text: str) -> str:
    collapsed = _SPACED_LETTERS_RE.sub(
        lambda m: re.sub(r"[.\s_-]+", "", m.group(0)),
        text,
    )
    return collapsed.translate(_LEET_MAP)


def _load_compliance_rules(assets_dir: Optional[Path] = None) -> Dict[str, Any]:
    eff_assets = (
        Path(assets_dir).resolve()
        if assets_dir is not None
        else Path(__file__).resolve().parents[1] / "assets"
    )
    rules_path = eff_assets / "compliance_rules_id_en.json"
    if not rules_path.is_file():
        raise FileNotFoundError(f"Compliance rules not found: {rules_path}")
    data = json.loads(rules_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise ValueError("Invalid compliance_rules_id_en.json format")
    return data


def _find_matching_header(headers: List[str], aliases: Tuple[str, ...]) -> Optional[str]:
    norm_map = {h.strip().lower(): h for h in headers if h is not None}
    for alias in aliases:
        if alias in norm_map:
            return norm_map[alias]
    return None


def _parse_finite_float(raw: Any) -> Optional[float]:
    if isinstance(raw, bool):
        return None
    text = str(raw or "").strip().replace(",", "")
    if not text:
        return None
    if text.endswith("%"):
        text = text[:-1].strip()
    try:
        val = float(text)
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    return val


def score_hook_bilingual(hook_text: str, lang: str = "id") -> Dict[str, Any]:
    """Structural anti-pattern linter for bilingual (ID/EN) short-form video hooks."""
    eff_lang = str(lang or "id").strip().lower()
    if eff_lang not in ("id", "en"):
        eff_lang = "id"

    clean = " ".join(strip_control_and_bidi(str(hook_text or "")).split()).strip()
    words = clean.split()
    word_count = len(words)

    dealbreakers: List[str] = []
    for label, pat in _HOOK_GREETING_RES + _HOOK_PREAMBLE_RES + _HOOK_CLICHE_RES:
        if pat.search(clean):
            dealbreakers.append(label)
    if _count_leading_emojis(clean, 12) >= 2:
        dealbreakers.append("leading_emoji_spam")

    if word_count == 0:
        frontload = 0
    elif dealbreakers:
        frontload = 4
    elif word_count >= 3 and (_SPECIFICITY_RE.search(" ".join(words[:5])) or _STAKES_RE.search(" ".join(words[:5]))):
        frontload = 20
    elif word_count >= 3:
        frontload = 14
    else:
        frontload = 10

    spec_hits = len(_SPECIFICITY_RE.findall(clean))
    specificity = min(20, spec_hits * 7) if spec_hits > 0 else (4 if word_count >= 5 else 0)

    stakes_hits = len(_STAKES_RE.findall(clean))
    stakes = min(20, stakes_hits * 10) if stakes_hits > 0 else 0

    if _ADDRESS_EXPLICIT_RE.search(clean):
        address = 20
    elif _ADDRESS_PRO_DROP_RE.search(clean):
        address = 16
    else:
        address = 4 if word_count > 0 else 0

    if 4 <= word_count <= 18:
        conciseness = 20
    elif 19 <= word_count <= 26:
        conciseness = max(6, 20 - (word_count - 18) * 2)
    elif word_count > 26:
        conciseness = max(0, 6 - (word_count - 26))
    elif word_count > 0:
        conciseness = word_count * 4
    else:
        conciseness = 0

    raw_total = frontload + specificity + stakes + address + conciseness
    score = min(raw_total, 45) if dealbreakers else min(raw_total, 100)

    if score >= 75:
        tier = "STRONG"
    elif score >= 50:
        tier = "OK"
    else:
        tier = "WEAK"

    return {
        "score": int(score),
        "tier": tier,
        "dealbreakers": dealbreakers,
        "breakdown": {
            "frontload": int(frontload),
            "specificity": int(specificity),
            "stakes": int(stakes),
            "address": int(address),
            "conciseness": int(conciseness),
        },
        "lang": eff_lang,
        "note": "Structural anti-pattern linter only; not a retention or virality prediction.",
    }


def audit_compliance(
    text: str,
    category: str = "general",
    is_affiliate: bool = False,
    *,
    assets_dir: Optional[Path] = None,
    today_iso: Optional[str] = None,
) -> Dict[str, Any]:
    """Audit ID/EN copy against policy, regulatory, shadowban, and affiliate disclosure rules."""
    eff_category = str(category or "general").strip().lower()
    if eff_category not in _VALID_COMPLIANCE_CATEGORIES:
        raise ValueError(
            f"Invalid category {category!r}; expected one of {_VALID_COMPLIANCE_CATEGORIES}"
        )

    rules_data = _load_compliance_rules(assets_dir=assets_dir)
    regulated_categories = {str(c).lower() for c in rules_data.get("regulated_categories", [])}
    rules_version = str(rules_data.get("rules_version") or "unknown")
    last_reviewed_date = str(rules_data.get("last_reviewed_date") or "")

    warnings: List[str] = []
    rules_stale_warning = False
    if last_reviewed_date:
        ref_date = date.fromisoformat(today_iso) if today_iso else date.today()
        rev_date = date.fromisoformat(last_reviewed_date)
        age_days = (ref_date - rev_date).days
        if age_days > 180:
            rules_stale_warning = True
            warnings.append(
                f"Compliance rules last reviewed {age_days} days ago ({last_reviewed_date}); review recommended."
            )

    norm = " ".join(
        strip_control_and_bidi(unicodedata.normalize("NFKC", str(text or ""))).lower().split()
    ).strip()
    folded = _fold_algospeak(norm)

    findings: List[Dict[str, Any]] = []
    seen_hits = set()
    domains: Tuple[str, ...] = ("policy_compliance", "regulatory_compliance", "shadowban_risk")

    if norm:
        for rule in rules_data.get("rules", []):
            if not isinstance(rule, dict):
                continue
            rule_id = str(rule.get("id") or "RULE")
            domain = str(rule.get("category") or "policy_compliance")
            pattern_str = str(rule.get("pattern") or "")
            if not pattern_str:
                continue
            compiled = re.compile(pattern_str, re.IGNORECASE)

            for source_label, candidate_text in (("normalized", norm), ("algospeak_folded", folded)):
                match = compiled.search(candidate_text)
                if not match:
                    continue
                hit_key = (rule_id, match.group(0))
                if hit_key in seen_hits:
                    continue
                seen_hits.add(hit_key)
                ctx_start = max(0, match.start() - 36)
                before_ctx = candidate_text[ctx_start : match.start()]
                negated = bool(_NEGATION_RE.search(before_ctx))
                findings.append(
                    {
                        "rule_id": rule_id,
                        "domain": domain,
                        "matched_text": match.group(0),
                        "match_surface": source_label,
                        "status": "review_negated_context" if negated else "fail",
                        "severity": "WARN",
                        "negated_context": negated,
                        "suggestion": str(rule.get("suggestion") or ""),
                        "source_basis": str(rule.get("source_basis") or ""),
                    }
                )
                break

        trigger_cues = [str(c).lower() for c in rules_data.get("affiliate_trigger_cues", [])]
        disclosure_cues = [str(c).lower() for c in rules_data.get("affiliate_disclosure_cues", [])]
        has_trigger = is_affiliate or any(c in norm or c in folded for c in trigger_cues)
        if has_trigger:
            has_disclosure = any(c in norm or c in folded for c in disclosure_cues)
            if not has_disclosure:
                findings.append(
                    {
                        "rule_id": "AFF-DISC-01",
                        "domain": "regulatory_compliance",
                        "matched_text": "missing_affiliate_disclosure",
                        "match_surface": "disclosure_check",
                        "status": "fail",
                        "severity": "WARN",
                        "negated_context": False,
                        "suggestion": "Tambahkan pengungkapan afiliasi/iklan yang jelas (mis. #ad, #iklan, #affiliate, kerja sama berbayar).",
                        "source_basis": "affiliate_transparency_guideline",
                    }
                )

    states: Dict[str, str] = {}
    if not norm:
        for dom in domains:
            states[dom] = "unknown"
    else:
        for dom in domains:
            dom_findings = [f for f in findings if f["domain"] == dom]
            if any(f["status"] == "fail" for f in dom_findings):
                states[dom] = "fail"
            elif any(f["status"] == "review_negated_context" for f in dom_findings):
                states[dom] = "review_negated_context"
            elif dom == "regulatory_compliance" and eff_category in regulated_categories:
                states[dom] = "unknown"
            else:
                states[dom] = "pass"

    if any(v == "fail" for v in states.values()):
        overall_status = "fail"
    elif any(v == "review_negated_context" for v in states.values()):
        overall_status = "review_negated_context"
    elif any(v == "unknown" for v in states.values()):
        overall_status = "unknown"
    else:
        overall_status = "pass"

    return {
        "overall_status": overall_status,
        "states": states,
        "findings": findings,
        "category": eff_category,
        "is_affiliate": bool(is_affiliate),
        "rules_version": rules_version,
        "last_reviewed_date": last_reviewed_date,
        "rules_stale_warning": rules_stale_warning,
        "warnings": warnings,
        "disclaimer": "Advisory heuristic compliance screen; not legal or regulatory advice.",
    }


def analyze_retention_csv(
    csv_path: Path,
    transcript_rows: Optional[List[Dict[str, Any]]] = None,
    *,
    max_bytes: int = 2 * 1024 * 1024,
) -> Dict[str, Any]:
    """Parse an audience retention CSV and report the top-5 steepest drop-off points."""
    raw = read_safe_text_file(Path(csv_path), max_bytes=max_bytes)
    check_captcha_text(canonicalize_for_captcha(raw, max_raw_chars=len(raw)))
    cleaned = raw.lstrip("\ufeff")

    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        raise ValueError("Retention CSV has no header row")

    pos_col = _find_matching_header(list(reader.fieldnames), _RETENTION_POS_ALIASES)
    ret_col = _find_matching_header(list(reader.fieldnames), _RETENTION_VAL_ALIASES)
    if pos_col is None or ret_col is None:
        raise ValueError(
            f"Unrecognized retention CSV headers: {reader.fieldnames!r}"
        )

    pos_unit = "percent" if pos_col.strip().lower() in ("video_position_pct", "position_pct") else "seconds"
    warnings: List[str] = []
    parsed_rows: List[Tuple[float, float, bool]] = []
    saw_pct_symbol = False

    for line_no, row in enumerate(reader, start=2):
        raw_pos = row.get(pos_col)
        raw_ret = row.get(ret_col)
        if isinstance(raw_ret, str) and "%" in raw_ret:
            saw_pct_symbol = True
        pos_val = _parse_finite_float(raw_pos)
        ret_val = _parse_finite_float(raw_ret)
        if pos_val is None or ret_val is None:
            warnings.append(f"Skipped invalid numeric row at line {line_no}")
            continue
        parsed_rows.append((pos_val, ret_val, isinstance(raw_ret, str) and "%" in raw_ret))

    if len(parsed_rows) < 2:
        raise ValueError("Retention CSV requires at least 2 valid numeric rows")

    all_unit_interval = all(0.0 <= r <= 1.0 for _, r, _ in parsed_rows)
    scale = 100.0 if (all_unit_interval and not saw_pct_symbol) else 1.0
    points = sorted(((p, r * scale) for p, r, _ in parsed_rows), key=lambda item: item[0])

    guard = TaintGuard()
    clean_transcript: List[Dict[str, Any]] = []
    if transcript_rows:
        for t_row in transcript_rows:
            if not isinstance(t_row, dict):
                continue
            start_s = _parse_finite_float(t_row.get("start_sec"))
            end_s = _parse_finite_float(t_row.get("end_sec"))
            if start_s is None or end_s is None:
                continue
            safe_txt, hits = guard.scrub_untrusted_text(
                strip_control_and_bidi(str(t_row.get("text") or ""))
            )
            if hits:
                warnings.append(f"Transcript row scrubbed: {', '.join(hits)}")
            clean_transcript.append({"start_sec": start_s, "end_sec": end_s, "text": safe_txt})

    dropoffs: List[Dict[str, Any]] = []
    for idx in range(1, len(points)):
        prev_pos, prev_ret = points[idx - 1]
        curr_pos, curr_ret = points[idx]
        drop_pp = round(prev_ret - curr_ret, 2)
        entry: Dict[str, Any] = {
            "from_pos": prev_pos,
            "to_pos": curr_pos,
            "from_retention_pct": round(prev_ret, 2),
            "to_retention_pct": round(curr_ret, 2),
            "drop_pp": drop_pp,
        }
        if clean_transcript and pos_unit == "seconds":
            midpoint = (prev_pos + curr_pos) / 2.0
            nearest = min(
                clean_transcript,
                key=lambda tr: 0.0
                if tr["start_sec"] <= midpoint <= tr["end_sec"]
                else min(abs(midpoint - tr["start_sec"]), abs(midpoint - tr["end_sec"])),
            )
            entry["transcript_text"] = nearest["text"]
        dropoffs.append(entry)

    dropoffs.sort(key=lambda d: d["drop_pp"], reverse=True)
    ret_values = [r for _, r in points]

    return {
        "row_count": len(points),
        "avg_retention_pct": round(sum(ret_values) / len(ret_values), 2),
        "start_retention_pct": round(points[0][1], 2),
        "end_retention_pct": round(points[-1][1], 2),
        "steepest_dropoffs": dropoffs[:5],
        "position_unit": pos_unit,
        "warnings": warnings,
    }


def compute_outliers(
    csv_path: Path,
    *,
    min_breakout_ratio: float = 2.0,
    max_bytes: int = 2 * 1024 * 1024,
) -> Dict[str, Any]:
    """Compute per-account median-normalized breakout ratios from a views CSV."""
    if isinstance(min_breakout_ratio, bool) or not math.isfinite(float(min_breakout_ratio)):
        raise ValueError("min_breakout_ratio must be a finite number")

    raw = read_safe_text_file(Path(csv_path), max_bytes=max_bytes)
    check_captcha_text(canonicalize_for_captcha(raw, max_raw_chars=len(raw)))
    cleaned = raw.lstrip("\ufeff")

    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        raise ValueError("Outliers CSV has no header row")

    headers = list(reader.fieldnames)
    acc_col = _find_matching_header(headers, _OUTLIER_ACCOUNT_ALIASES)
    views_col = _find_matching_header(headers, _OUTLIER_VIEWS_ALIASES)
    title_col = _find_matching_header(headers, _OUTLIER_TITLE_ALIASES)
    id_col = _find_matching_header(headers, _OUTLIER_ID_ALIASES)

    if views_col is None:
        raise ValueError(f"Unrecognized outliers CSV headers (missing views column): {headers!r}")

    warnings: List[str] = []
    if acc_col is None:
        warnings.append("Missing account/creator column; using 'default' account group.")

    rows: List[Dict[str, Any]] = []
    by_account: Dict[str, List[float]] = {}

    for line_no, row in enumerate(reader, start=2):
        views_val = _parse_finite_float(row.get(views_col))
        if views_val is None or views_val < 0:
            warnings.append(f"Skipped invalid views row at line {line_no}")
            continue
        account = strip_control_and_bidi(str(row.get(acc_col) or "default")).strip() if acc_col else "default"
        if not account:
            account = "default"
        title = strip_control_and_bidi(str(row.get(title_col) or "")).strip() if title_col else ""
        vid = strip_control_and_bidi(str(row.get(id_col) or "")).strip() if id_col else ""
        item = {
            "account": account,
            "video_id": vid,
            "title": title,
            "views": views_val,
        }
        rows.append(item)
        by_account.setdefault(account, []).append(views_val)

    if not rows:
        raise ValueError("Outliers CSV contains no valid rows")

    medians = {acc: float(statistics.median(vals)) for acc, vals in by_account.items()}
    counts = {acc: len(vals) for acc, vals in by_account.items()}

    ranked: List[Dict[str, Any]] = []
    for item in rows:
        acc = item["account"]
        med = medians[acc]
        single_video = counts[acc] == 1
        if med == 0.0:
            ratio = 0.0
        else:
            ratio = round(item["views"] / med, 4)
        is_outlier = (not single_video) and (ratio >= float(min_breakout_ratio))
        ranked.append(
            {
                **item,
                "account_median_views": round(med, 2),
                "breakout_ratio": ratio,
                "single_video_account": single_video,
                "is_outlier": is_outlier,
            }
        )

    ranked.sort(key=lambda r: (r["breakout_ratio"], r["views"]), reverse=True)
    outliers = [r for r in ranked if r["is_outlier"]]

    return {
        "row_count": len(ranked),
        "account_count": len(by_account),
        "min_breakout_ratio": float(min_breakout_ratio),
        "outliers": outliers,
        "ranked": ranked,
        "warnings": warnings,
    }


def calculate_cuan_rubric(scores: Dict[str, Any], goal: str = "make_money") -> Dict[str, Any]:
    """Pure deterministic weighted rubric calculator over 8 explicit 0..4 user-supplied scores."""
    eff_goal = str(goal or "make_money").strip().lower()
    if eff_goal not in _RUBRIC_WEIGHTS:
        raise ValueError(f"Invalid goal {goal!r}; expected one of {tuple(_RUBRIC_WEIGHTS)}")
    if not isinstance(scores, dict):
        raise ValueError("scores must be a dict mapping dimension names to numbers in [0, 4]")

    weights = dict(_RUBRIC_WEIGHTS[eff_goal])
    dim_100: Dict[str, float] = {}
    weighted_sum = 0.0
    total_weight = 0.0

    for dim in _RUBRIC_DIMENSIONS:
        if dim not in scores:
            raise ValueError(f"Missing required rubric dimension: {dim!r}")
        raw_val = scores[dim]
        if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
            raise ValueError(f"Invalid score for {dim!r}: expected number in [0, 4]")
        fval = float(raw_val)
        if not math.isfinite(fval) or not (0.0 <= fval <= 4.0):
            raise ValueError(f"Score for {dim!r} out of bounds [0, 4]: {raw_val!r}")
        scaled = round(fval * 25.0, 2)
        dim_100[dim] = scaled
        weighted_sum += scaled * weights[dim]
        total_weight += weights[dim]

    final_score = round(weighted_sum / total_weight, 1)

    understandability: Optional[float] = None
    if "understandability" in scores and scores["understandability"] is not None:
        raw_u = scores["understandability"]
        if isinstance(raw_u, bool) or not isinstance(raw_u, (int, float)):
            raise ValueError("understandability must be a number in [0, 1]")
        fu = float(raw_u)
        if not math.isfinite(fu) or not (0.0 <= fu <= 1.0):
            raise ValueError(f"understandability out of bounds [0, 1]: {raw_u!r}")
        understandability = fu

    if understandability is not None and understandability < 0.3:
        verdict = "NEEDS_DETAIL"
    elif final_score < 50.0:
        verdict = "KILL"
    elif final_score < 65.0:
        verdict = "FIX"
    else:
        verdict = "SHIP"

    return {
        "goal": eff_goal,
        "final_score": final_score,
        "verdict": verdict,
        "weights": weights,
        "dimension_scores_100": dim_100,
        "understandability": understandability,
        "note": "Deterministic calculator only; supply explicit human-judged 0..4 scores.",
    }


def preview_caption_fold(caption: str, platform: str = "instagram") -> Dict[str, Any]:
    """Preview visible above-the-fold caption slice and hashtag hygiene per platform."""
    eff_platform = str(platform or "instagram").strip().lower()
    if eff_platform not in _FOLD_LIMITS:
        raise ValueError(
            f"Invalid platform {platform!r}; expected one of {tuple(_FOLD_LIMITS)}"
        )

    clean = strip_control_and_bidi(str(caption or ""), allow_newlines=True).strip()
    limit = _FOLD_LIMITS[eff_platform]
    truncated = len(clean) > limit
    visible_fold = clean[:limit]
    hashtag_count = len(_HASHTAG_RE.findall(clean))
    hygiene_ok = hashtag_count <= 5
    warnings: List[str] = []
    if not hygiene_ok:
        warnings.append(f"Too many hashtags ({hashtag_count} > 5); consider trimming.")

    return {
        "platform": eff_platform,
        "fold_limit": limit,
        "total_chars": len(clean),
        "visible_fold": visible_fold,
        "truncated": truncated,
        "hashtag_count": hashtag_count,
        "hashtag_hygiene_ok": hygiene_ok,
        "warnings": warnings,
    }
