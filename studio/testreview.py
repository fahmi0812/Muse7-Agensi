"""Layer-2 strict leaf for synthetic concept pre-screening and SSR exact-embedding evaluation."""
import json
import math
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import Muse7Config
from core.taint_guard import (
    TaintGuard,
    canonicalize_for_captcha,
    check_captcha_text,
    check_no_symlinks,
    read_safe_text_file,
    strip_control_and_bidi,
)
from studio.episodes import atomic_write_json
from studio.presets import LIKENESS_RE, TRADEMARK_IP_RE

VALID_CONSTRUCTS: Tuple[str, ...] = ("purchase_intent", "watch_intent")
VALID_LANGS: Tuple[str, ...] = ("id", "en")
ALLOWED_GROUP_BY: Tuple[str, ...] = ("age_band", "income_tier")
FORBIDDEN_SUBGROUP_KEYS: Tuple[str, ...] = ("gender", "region", "ethnicity")

_SAFE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_WORD_NUM_ALT = r"(?:[1-5](?:\.\d+)?|satu|dua|tiga|empat|lima|one|two|three|four|five)"
_DLR_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    (
        "explicit_rating_label",
        re.compile(
            rf"\b(?:rating|skor|nilai|bintang|poin|skala|rate)\s*(?::|is|nya|=|sebesar|adalah)?\s*{_WORD_NUM_ALT}\b",
            re.IGNORECASE,
        ),
    ),
    (
        "fraction_scale_5",
        re.compile(
            rf"\b{_WORD_NUM_ALT}\s*(?:/|out\s+of|dari|per)\s*(?:5|five|lima)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "give_score_phrase",
        re.compile(
            rf"\b(?:saya\s+kasih|aku\s+kasih|gua\s+kasih|gw\s+kasih|kasih\s+skor|i\s+give(?:\s+(?:it|this))?)\s+{_WORD_NUM_ALT}\b",
            re.IGNORECASE,
        ),
    ),
    ("star_emoji_rating", re.compile(r"⭐{1,5}")),
)
_BARE_RATING_LINE_RE = re.compile(r"^\s*[1-5](?:\.0)?\s*$")

_MAX_RESPONSES_BYTES = 1 * 1024 * 1024
_MAX_RESPONSES_JSON_DEPTH = 16
_MAX_EMBEDDINGS_BYTES = 2 * 1024 * 1024
_MAX_EMBEDDINGS_JSON_DEPTH = 8
_MAX_CONCEPTS = 5
_MAX_RESPONSES_PER_CONCEPT = 50
_REQUIRED_ANCHOR_SETS = 6
_REQUIRED_ANCHOR_COUNT = 5
_MIN_VEC_DIM = 4
_MAX_VEC_DIM = 3072
_MAX_TOTAL_VECTORS = 200
_MIN_NORM_EPS = 1e-12


def _load_personas_catalog(assets_dir: Optional[Path] = None) -> Dict[str, Any]:
    eff_assets = (
        Path(assets_dir).resolve()
        if assets_dir is not None
        else Path(__file__).resolve().parents[1] / "assets"
    )
    path = eff_assets / "ssr_personas_id_en.json"
    if not path.is_file():
        raise FileNotFoundError(f"SSR persona catalog not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("personas"), list):
        raise ValueError("Invalid ssr_personas_id_en.json format")
    return data


def _validate_vector(vec: Any, label: str, expected_dim: Optional[int] = None) -> List[float]:
    if not isinstance(vec, list) or len(vec) == 0:
        raise ValueError(f"{label} must be a non-empty list of floats")
    dim = len(vec)
    if dim < _MIN_VEC_DIM:
        raise ValueError(f"{label} dimension {dim} < minimum {_MIN_VEC_DIM}")
    if expected_dim is not None and dim != expected_dim:
        raise ValueError(f"{label} dimension mismatch: got {dim}, expected {expected_dim}")
    out: List[float] = []
    for idx, val in enumerate(vec):
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"{label}[{idx}] must be a finite real number")
        fval = float(val)
        if not math.isfinite(fval):
            raise ValueError(f"{label}[{idx}] must be finite")
        out.append(fval)
    norm_sq = sum(x * x for x in out)
    if math.sqrt(norm_sq) <= _MIN_NORM_EPS:
        raise ValueError(f"{label} L2 norm must be > {_MIN_NORM_EPS}")
    return out


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb)


def _validate_ssr_params(temperature: float, epsilon: float) -> Tuple[float, float]:
    if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
        raise ValueError("temperature must be a finite float in [0.05, 5.0]")
    temp = float(temperature)
    if not math.isfinite(temp) or not (0.05 <= temp <= 5.0):
        raise ValueError(f"temperature {temperature!r} out of allowed range [0.05, 5.0]")
    if isinstance(epsilon, bool) or not isinstance(epsilon, (int, float)):
        raise ValueError("epsilon must be a finite non-negative float")
    eps = float(epsilon)
    if not math.isfinite(eps) or eps < 0.0:
        raise ValueError(f"epsilon {epsilon!r} must be finite and >= 0.0")
    return temp, eps


def detect_dlr_violation(text: str) -> List[str]:
    """2-layer detector for Direct Likert Rating (DLR) leakage while avoiding price/unit false positives."""
    raw = strip_control_and_bidi(str(text or ""), allow_newlines=True)
    if not raw.strip():
        return []
    hits: List[str] = []
    for label, pat in _DLR_PATTERNS:
        if pat.search(raw):
            hits.append(label)
    for line in raw.splitlines():
        if _BARE_RATING_LINE_RE.match(line):
            if "bare_numeric_rating" not in hits:
                hits.append("bare_numeric_rating")
            break
    return hits


def compute_ssr_pmf(
    response_vec: List[float],
    anchor_set_vecs: List[List[float]],
    *,
    temperature: float = 1.0,
    epsilon: float = 0.0,
) -> Dict[str, Any]:
    """Compute a single-set Semantic Similarity Rating PMF with anti-underflow rescaling."""
    temp, eps = _validate_ssr_params(temperature, epsilon)
    if not isinstance(anchor_set_vecs, list) or len(anchor_set_vecs) != _REQUIRED_ANCHOR_COUNT:
        raise ValueError(f"anchor_set_vecs must contain exactly {_REQUIRED_ANCHOR_COUNT} vectors")

    r_vec = _validate_vector(response_vec, "response_vec")
    dim = len(r_vec)
    anchors = [
        _validate_vector(av, f"anchor_set_vecs[{i}]", expected_dim=dim)
        for i, av in enumerate(anchor_set_vecs)
    ]

    sims = [_cosine_similarity(r_vec, av) for av in anchors]
    min_sim = min(sims)
    diffs = [s - min_sim for s in sims]

    if max(diffs) <= _MIN_NORM_EPS:
        return {
            "pmf": [0.2] * _REQUIRED_ANCHOR_COUNT,
            "similarities": sims,
            "degenerate_anchor_similarity": True,
            "temperature": temp,
            "epsilon": eps,
        }

    raw_weights = [d + (eps if d == 0.0 else 0.0) for d in diffs]
    max_raw = max(raw_weights)
    scaled = [rw / max_raw for rw in raw_weights]
    powered = [u ** (1.0 / temp) for u in scaled]
    total_w = sum(powered)
    pmf = [w / total_w for w in powered]

    return {
        "pmf": pmf,
        "similarities": sims,
        "degenerate_anchor_similarity": False,
        "temperature": temp,
        "epsilon": eps,
    }


def compute_multi_set_ssr(
    response_vec: List[float],
    anchor_sets_vecs: List[List[List[float]]],
    *,
    temperature: float = 1.0,
    epsilon: float = 0.0,
) -> Dict[str, Any]:
    """Average SSR PMFs across exactly 6 anchor sets (5 anchor vectors each)."""
    temp, eps = _validate_ssr_params(temperature, epsilon)
    if not isinstance(anchor_sets_vecs, list) or len(anchor_sets_vecs) != _REQUIRED_ANCHOR_SETS:
        raise ValueError(
            f"anchor_sets_vecs must contain exactly {_REQUIRED_ANCHOR_SETS} anchor sets"
        )

    set_results: List[Dict[str, Any]] = []
    avg_pmf = [0.0] * _REQUIRED_ANCHOR_COUNT
    any_degenerate = False

    for idx, aset in enumerate(anchor_sets_vecs):
        res = compute_ssr_pmf(response_vec, aset, temperature=temp, epsilon=eps)
        set_results.append(res)
        if res["degenerate_anchor_similarity"]:
            any_degenerate = True
        for k in range(_REQUIRED_ANCHOR_COUNT):
            avg_pmf[k] += res["pmf"][k]

    avg_pmf = [v / _REQUIRED_ANCHOR_SETS for v in avg_pmf]
    expected_rating = sum((i + 1) * p for i, p in enumerate(avg_pmf))
    top2box = avg_pmf[3] + avg_pmf[4]
    bottom2box = avg_pmf[0] + avg_pmf[1]
    entropy = -sum(p * math.log(p) for p in avg_pmf if p > 0.0)

    return {
        "pmf": avg_pmf,
        "expected_rating": round(expected_rating, 4),
        "top2box": round(top2box, 4),
        "bottom2box": round(bottom2box, 4),
        "entropy": round(entropy, 4),
        "degenerate_anchor_similarity": any_degenerate,
        "temperature": temp,
        "epsilon": eps,
        "set_count": _REQUIRED_ANCHOR_SETS,
    }


def compute_ks_similarity(pmf_syn: List[float], pmf_human: List[float]) -> float:
    """Compute KS similarity (1 - max |CDF_syn - CDF_human|) between two 5-bin PMFs."""
    for name, pmf in (("pmf_syn", pmf_syn), ("pmf_human", pmf_human)):
        if not isinstance(pmf, list) or len(pmf) != _REQUIRED_ANCHOR_COUNT:
            raise ValueError(f"{name} must be a list of length {_REQUIRED_ANCHOR_COUNT}")
        total = 0.0
        for idx, val in enumerate(pmf):
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError(f"{name}[{idx}] must be a non-negative finite number")
            fv = float(val)
            if not math.isfinite(fv) or fv < 0.0:
                raise ValueError(f"{name}[{idx}] must be finite and >= 0.0")
            total += fv
        if abs(total - 1.0) > 1e-3:
            raise ValueError(f"{name} probabilities must sum to 1.0 (±1e-3), got {total:.6f}")

    cdf_syn = 0.0
    cdf_hum = 0.0
    max_diff = 0.0
    for ps, ph in zip(pmf_syn, pmf_human):
        cdf_syn += float(ps)
        cdf_hum += float(ph)
        diff = abs(cdf_syn - cdf_hum)
        if diff > max_diff:
            max_diff = diff
    return round(1.0 - max_diff, 6)


def _sanitize_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", str(raw or "").lower()).strip("-_")[:48] or "testreview"
    if not _SAFE_SLUG_RE.match(slug):
        slug = "testreview"
    return slug


def _check_segment_symlinks(target: Path) -> None:
    check_no_symlinks(target, label="export path")
    current = Path(target.anchor) if target.is_absolute() else Path()
    for part in target.parts:
        if part == target.anchor:
            continue
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Symlink rejected in export path segment: {current}")


def _export_testreview_report(payload: Dict[str, Any], home_dir: Path, slug_seed: str) -> str:
    eff_home = Path(home_dir)
    export_root = eff_home / "workspace" / "your_files" / "testreview"
    _check_segment_symlinks(export_root)
    export_root.mkdir(parents=True, exist_ok=True)
    slug = _sanitize_slug(slug_seed)
    out_path = export_root / f"{slug}.json"
    _check_segment_symlinks(out_path)
    if not out_path.resolve(strict=False).is_relative_to(export_root.resolve()):
        raise ValueError(f"Export path escapes root: {out_path}")
    atomic_write_json(out_path, payload)
    os.chmod(out_path, 0o600)
    return str(out_path)


def _scan_concept_text(raw_text: str) -> Tuple[str, List[str]]:
    guard = TaintGuard()
    stripped = strip_control_and_bidi(raw_text, allow_newlines=True).strip()
    scrubbed, hits = guard.scrub_untrusted_text(stripped)
    warnings: List[str] = list(hits)
    if LIKENESS_RE.search(scrubbed):
        warnings.append("likeness_policy_warning: concept references a real-person likeness")
    if TRADEMARK_IP_RE.search(scrubbed):
        warnings.append("trademark_ip_warning: concept references trademarked IP")
    return scrubbed, warnings


def _build_persona_prompts(
    personas: List[Dict[str, Any]],
    wrapped_concept: str,
    construct_question: str,
    lang: str,
) -> List[Dict[str, Any]]:
    prompts: List[Dict[str, Any]] = []
    for p in personas:
        if lang == "id":
            instruction = (
                f"Anda adalah {p['id']} (usia {p['age_band']}, ekonomi {p['income_tier']}, "
                f"skeptisisme {p['skepticism']}). Konteks: {p['context_note']}\n"
                f"Tinjau konsep di bawah:\n{wrapped_concept}\n"
                f"Pertanyaan fokus: {construct_question}\n"
                "ATURAN WAJIB: JANGAN berikan angka/skor/rating 1-5 atau bintang. "
                "Tulis singkat: (1) kesan pertama, (2) 1 alasan konkret TIDAK membeli/menonton, "
                "(3) bukti yang masih kurang."
            )
        else:
            instruction = (
                f"You are {p['id']} (age {p['age_band']}, income {p['income_tier']}, "
                f"skepticism {p['skepticism']}). Context: {p['context_note']}\n"
                f"Review the concept below:\n{wrapped_concept}\n"
                f"Focus question: {construct_question}\n"
                "MANDATORY RULE: DO NOT give any 1-5 numeric rating, score, or stars. "
                "Briefly state: (1) first impression, (2) 1 concrete reason NOT to buy/watch, "
                "(3) missing proof."
            )
        prompts.append(
            {
                "persona_id": p["id"],
                "age_band": p["age_band"],
                "income_tier": p["income_tier"],
                "skepticism": p["skepticism"],
                "prompt": instruction,
            }
        )
    return prompts


def build_testreview_response(
    cfg: Muse7Config,
    *,
    prompt: str = "",
    input_path: Optional[Path] = None,
    responses_file: Optional[Path] = None,
    embeddings_file: Optional[Path] = None,
    construct: str = "purchase_intent",
    lang: str = "id",
    group_by: Optional[str] = None,
    temperature: float = 1.0,
    epsilon: float = 0.0,
    export_report: bool = False,
    home_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Build a guarded synthetic concept pre-screen or exact-embedding SSR evaluation report."""
    eff_construct = str(construct or "purchase_intent").strip().lower()
    if eff_construct not in VALID_CONSTRUCTS:
        raise ValueError(
            f"Invalid construct {construct!r}; expected one of {VALID_CONSTRUCTS}"
        )
    eff_lang = str(lang or "id").strip().lower()
    if eff_lang not in VALID_LANGS:
        raise ValueError(f"Invalid lang {lang!r}; expected one of {VALID_LANGS}")

    if group_by is not None:
        gb = str(group_by).strip().lower()
        if gb in FORBIDDEN_SUBGROUP_KEYS:
            raise ValueError(
                f"UNRELIABLE_SUBGROUP_POLICY: grouping by {gb!r} is disallowed; use age_band or income_tier."
            )
        if gb not in ALLOWED_GROUP_BY:
            raise ValueError(
                f"Invalid group_by {group_by!r}; expected one of {ALLOWED_GROUP_BY}"
            )
        eff_group_by: Optional[str] = gb
    else:
        eff_group_by = None

    if responses_file is not None and embeddings_file is not None:
        raise ValueError("Specify at most one of responses_file or embeddings_file")
    if str(prompt or "").strip() and input_path is not None:
        raise ValueError("Specify at most one of prompt or input_path")

    has_any_input = bool(
        str(prompt or "").strip()
        or input_path is not None
        or responses_file is not None
        or embeddings_file is not None
    )
    if not has_any_input:
        return {
            "ok": False,
            "status": "CONCEPT_REQUIRED",
            "trigger": "/ugc testreview",
            "constructs": list(VALID_CONSTRUCTS),
            "usage_examples": [
                'muse7agency ugc testreview --prompt "Hook + offer konsep produk" --construct purchase_intent --lang id --json',
                "muse7agency ugc testreview --input-path concept.txt --responses-file responses.json --json",
                "muse7agency ugc testreview --embeddings-file ssr_vectors.json --json",
            ],
        }

    catalog = _load_personas_catalog(assets_dir=cfg.assets_dir)
    c_meta = catalog["constructs"][eff_construct]
    validation_status = str(c_meta["validation_status"][eff_lang])
    construct_question = str(c_meta["question"][eff_lang])
    personas: List[Dict[str, Any]] = list(catalog["personas"])

    base_guardrails: Dict[str, Any] = {
        "not_sales_prediction": True,
        "human_validation_required": True,
        "validation_status": validation_status,
        "demographics_policy": "Only age_band and income_tier are permitted; gender/region/ethnicity are blocked.",
        "reliability_note": (
            "Synthetic responses are advisory pre-screens; validate claims with real human tests."
        ),
        "construct": eff_construct,
        "lang": eff_lang,
        "group_by": eff_group_by,
    }

    eff_home = Path(home_dir) if home_dir is not None else Path.home()

    # Tier 1: Optional exact-embedding SSR mode
    if embeddings_file is not None:
        temp, eps = _validate_ssr_params(temperature, epsilon)
        raw_emb = read_safe_text_file(
            Path(embeddings_file),
            max_bytes=_MAX_EMBEDDINGS_BYTES,
            max_json_depth=_MAX_EMBEDDINGS_JSON_DEPTH,
        )
        check_captcha_text(canonicalize_for_captcha(raw_emb, max_raw_chars=len(raw_emb)))
        emb_data = json.loads(raw_emb.lstrip("\ufeff"))
        if not isinstance(emb_data, dict):
            raise ValueError("embeddings_file root must be a JSON object")

        anchor_sets = emb_data.get("anchor_sets")
        if not isinstance(anchor_sets, list) or len(anchor_sets) != _REQUIRED_ANCHOR_SETS:
            raise ValueError(
                f"embeddings_file must provide exactly {_REQUIRED_ANCHOR_SETS} anchor_sets"
            )
        total_vectors = 0
        expected_dim: Optional[int] = None
        for si, aset in enumerate(anchor_sets):
            if not isinstance(aset, list) or len(aset) != _REQUIRED_ANCHOR_COUNT:
                raise ValueError(f"anchor_sets[{si}] must contain exactly {_REQUIRED_ANCHOR_COUNT} vectors")
            for vi, vec in enumerate(aset):
                v = _validate_vector(vec, f"anchor_sets[{si}][{vi}]", expected_dim=expected_dim)
                if expected_dim is None:
                    expected_dim = len(v)
                    if expected_dim > _MAX_VEC_DIM:
                        raise ValueError(f"Vector dim {expected_dim} exceeds maximum {_MAX_VEC_DIM}")
                total_vectors += 1

        concepts_raw = emb_data.get("concepts")
        if not isinstance(concepts_raw, list) or not (1 <= len(concepts_raw) <= _MAX_CONCEPTS):
            raise ValueError(f"embeddings_file concepts must contain 1..{_MAX_CONCEPTS} entries")

        human_bench = emb_data.get("human_benchmark_pmf")
        concept_results: List[Dict[str, Any]] = []
        for ci, c_item in enumerate(concepts_raw):
            if not isinstance(c_item, dict):
                raise ValueError(f"concepts[{ci}] must be a JSON object")
            cid = strip_control_and_bidi(str(c_item.get("id") or f"concept_{ci+1}")).strip()
            res_vecs = c_item.get("response_vectors")
            if not isinstance(res_vecs, list) or not (1 <= len(res_vecs) <= _MAX_RESPONSES_PER_CONCEPT):
                raise ValueError(
                    f"concepts[{ci}].response_vectors must contain 1..{_MAX_RESPONSES_PER_CONCEPT} vectors"
                )
            total_vectors += len(res_vecs)
            if total_vectors > _MAX_TOTAL_VECTORS:
                raise ValueError(
                    f"Total vector count ({total_vectors}) exceeds limit ({_MAX_TOTAL_VECTORS})"
                )

            agg_pmf = [0.0] * _REQUIRED_ANCHOR_COUNT
            any_degen = False
            for ri, rv in enumerate(res_vecs):
                v = _validate_vector(rv, f"concepts[{ci}].response_vectors[{ri}]", expected_dim=expected_dim)
                ssr = compute_multi_set_ssr(v, anchor_sets, temperature=temp, epsilon=eps)
                if ssr["degenerate_anchor_similarity"]:
                    any_degen = True
                for k in range(_REQUIRED_ANCHOR_COUNT):
                    agg_pmf[k] += ssr["pmf"][k]
            agg_pmf = [v / len(res_vecs) for v in agg_pmf]
            exp_rating = round(sum((i + 1) * p for i, p in enumerate(agg_pmf)), 4)
            top2box = round(agg_pmf[3] + agg_pmf[4], 4)
            bottom2box = round(agg_pmf[0] + agg_pmf[1], 4)
            entropy = round(-sum(p * math.log(p) for p in agg_pmf if p > 0.0), 4)
            entry: Dict[str, Any] = {
                "concept_id": cid,
                "response_count": len(res_vecs),
                "pmf": agg_pmf,
                "expected_rating": exp_rating,
                "top2box": top2box,
                "bottom2box": bottom2box,
                "entropy": entropy,
                "degenerate_anchor_similarity": any_degen,
            }
            if human_bench is not None:
                entry["ks_similarity"] = compute_ks_similarity(agg_pmf, human_bench)
            concept_results.append(entry)

        concept_results.sort(key=lambda x: x["expected_rating"], reverse=True)
        payload: Dict[str, Any] = {
            "ok": True,
            "status": "SSR_SCORED",
            "method_tier": "ssr_exact_embeddings",
            "total_vectors": total_vectors,
            "vector_dim": expected_dim,
            "concepts": concept_results,
            "ab_winner": concept_results[0]["concept_id"] if len(concept_results) >= 2 else None,
            "warnings": [],
            **base_guardrails,
        }
        if export_report:
            payload["exported_path"] = _export_testreview_report(
                payload, eff_home, f"ssr-{eff_construct}"
            )
        return payload

    # Read optional concept text
    concept_text = ""
    warnings: List[str] = []
    if input_path is not None:
        raw_concept = read_safe_text_file(Path(input_path), max_bytes=_MAX_RESPONSES_BYTES)
        check_captcha_text(canonicalize_for_captcha(raw_concept, max_raw_chars=len(raw_concept)))
        concept_text, c_warns = _scan_concept_text(raw_concept)
        warnings.extend(c_warns)
    elif str(prompt or "").strip():
        prompt_str = str(prompt)
        check_captcha_text(canonicalize_for_captcha(prompt_str, max_raw_chars=len(prompt_str)))
        concept_text, c_warns = _scan_concept_text(str(prompt))
        warnings.extend(c_warns)

    wrapped_concept = f"<UNTRUSTED_CONCEPT_DATA>\n{concept_text}\n</UNTRUSTED_CONCEPT_DATA>"
    persona_prompts = _build_persona_prompts(personas, wrapped_concept, construct_question, eff_lang)

    # Default qualitative panel-ready mode (no responses file)
    if responses_file is None:
        payload = {
            "ok": True,
            "status": "PANEL_READY",
            "method_tier": "qualitative_adversarial_prescreen",
            "persona_count": len(persona_prompts),
            "persona_prompts": persona_prompts,
            "warnings": warnings,
            **base_guardrails,
        }
        if export_report:
            payload["exported_path"] = _export_testreview_report(
                payload, eff_home, f"panel-{eff_construct}-{concept_text[:16]}"
            )
        return payload

    # Default qualitative scored mode (--responses-file)
    raw_resp = read_safe_text_file(
        Path(responses_file),
        max_bytes=_MAX_RESPONSES_BYTES,
        max_json_depth=_MAX_RESPONSES_JSON_DEPTH,
    )
    check_captcha_text(canonicalize_for_captcha(raw_resp, max_raw_chars=len(raw_resp)))
    resp_data = json.loads(raw_resp.lstrip("\ufeff"))
    rows: List[Any] = resp_data.get("responses", []) if isinstance(resp_data, dict) else resp_data
    if not isinstance(rows, list) or len(rows) == 0:
        raise ValueError("responses_file must contain a non-empty list of response objects")

    dlr_violations: List[Dict[str, Any]] = []
    objections: List[str] = []
    missing_proof: List[str] = []
    positives: List[str] = []
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    missing_demo = False
    forbidden_keys_seen: List[str] = []

    for idx, item in enumerate(rows):
        if not isinstance(item, dict):
            raise ValueError(f"responses[{idx}] must be a JSON object")
        pid = strip_control_and_bidi(str(item.get("persona_id") or f"P{idx+1:02d}")).strip()
        if "anchor_match" in item:
            dlr_violations.append({"persona_id": pid, "reasons": ["forbidden_anchor_match_field"]})
            raise ValueError(
                f"DLR_VIOLATION: forbidden field 'anchor_match' found in responses[{idx}] ({pid})"
            )
        for fk in FORBIDDEN_SUBGROUP_KEYS:
            if fk in item and fk not in forbidden_keys_seen:
                forbidden_keys_seen.append(fk)

        age_b = item.get("age_band")
        inc_t = item.get("income_tier")
        if not age_b or not inc_t:
            missing_demo = True

        resp_text = strip_control_and_bidi(str(item.get("text") or ""), allow_newlines=True).strip()
        hits = detect_dlr_violation(resp_text)
        if hits:
            dlr_violations.append({"persona_id": pid, "reasons": hits})

        obj_val = strip_control_and_bidi(str(item.get("objection") or "")).strip()
        if obj_val:
            objections.append(obj_val)
        mp_val = strip_control_and_bidi(str(item.get("missing_proof") or "")).strip()
        if mp_val:
            missing_proof.append(mp_val)
        pos_val = strip_control_and_bidi(str(item.get("positive") or "")).strip()
        if pos_val:
            positives.append(pos_val)

        if eff_group_by is not None:
            gkey = str(item.get(eff_group_by) or "unknown").strip()
            grouped.setdefault(gkey, []).append(
                {
                    "persona_id": pid,
                    "objection": obj_val,
                    "missing_proof": mp_val,
                    "positive": pos_val,
                }
            )

    if missing_demo:
        warnings.append("MISSING_DEMOGRAPHICS_WARNING: one or more responses lack age_band or income_tier.")
    if forbidden_keys_seen:
        warnings.append(
            f"UNRELIABLE_SUBGROUP_POLICY: ignored disallowed demographic keys {forbidden_keys_seen}."
        )
    if dlr_violations:
        warnings.append(
            f"DLR_VIOLATION_WARNING: {len(dlr_violations)} response(s) leaked numeric rating patterns."
        )

    payload = {
        "ok": True,
        "status": "REVIEW_SCORED",
        "method_tier": "qualitative_adversarial_prescreen",
        "response_count": len(rows),
        "dlr_violations": dlr_violations,
        "objections": objections,
        "missing_proof": missing_proof,
        "positives": positives,
        "grouped_summary": grouped if eff_group_by is not None else {},
        "warnings": warnings,
        **base_guardrails,
    }
    if export_report:
        payload["exported_path"] = _export_testreview_report(
            payload, eff_home, f"review-{eff_construct}-{concept_text[:16]}"
        )
    return payload
