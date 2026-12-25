"""Evidence-graded short-form rules: myth-claim scan, brief QA, paired experiments.

Source knowledge: Audit Ilmiah Klaim Konten Pendek (Versi Bersih), 2026-12-22.
Every principle carries an evidence label (terverifikasi / sebagian / hipotesis);
hypotheses are tested with randomized paired blocks, never stated as algorithm law.
Zero external dependencies; deterministic pure functions over explicit inputs.
"""
import json
import math
import re
import statistics
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.taint_guard import strip_control_and_bidi

EVIDENCE_STATUSES: Tuple[str, ...] = ("terverifikasi", "sebagian", "hipotesis")
DURATION_BUCKETS: Dict[str, Tuple[float, float]] = {
    "15-25": (15.0, 25.0),
    "30-45": (30.0, 45.0),
    "50-70": (50.0, 70.0),
}
EXPERIMENTS: Dict[str, Dict[str, str]] = {
    "A": {"control": "format familiar", "treatment": "format hibrida (optimal differentiation)"},
    "B": {"control": "payoff-first", "treatment": "open loop terkalibrasi"},
    "C": {"control": "skrip terstruktur ketat", "treatment": "gaya bebas/persona (alter ego)"},
}
MIN_PAIRS = 15
RECOMMENDED_PAIRS = 20

_NEGATION_RE = re.compile(
    r"\b(?:bukan|tidak|jangan|tanpa|gagal|mitos|not|never|no|avoid|myth|fails?|failed)\b",
    re.IGNORECASE,
)
_GENERIC_SHARE_RE = re.compile(
    r"^\s*(?:share|bagikan|kirim(?:kan)?)\s+(?:ke\s+)?(?:teman(?:mu|nya)?|bestie|orang lain|your friends?)\s*[.!]?\s*$",
    re.IGNORECASE,
)

# (rule_id, label, pattern) -- claims the audit rejects as stated.
_MYTH_PATTERNS: Tuple[Tuple[str, str, re.Pattern], ...] = (
    (
        "SF-MYTH-AMYGDALA",
        "amygdala 3-second limit",
        re.compile(
            r"(?:amigdala|amygdala).{0,40}?\b3\s*(?:detik|seconds?|s)\b"
            r"|\b3\s*(?:detik|seconds?)\b.{0,40}?(?:amigdala|amygdala)",
            re.IGNORECASE,
        ),
    ),
    (
        "SF-MYTH-REWATCH",
        "rewatch/watch-time >100% equals peak satisfaction",
        re.compile(
            r"(?:rewatch|looping|watch\s*time).{0,60}?(?:>\s*100\s*%|di\s*atas\s*100\s*%|melampaui\s*100\s*%|over\s*100\s*%)"
            r".{0,60}?(?:puas|kepuasan|puncak|satisfaction|peak)"
            r"|(?:>\s*100\s*%|di\s*atas\s*100\s*%).{0,40}?(?:pasti|otomatis|berarti|equals?|means?).{0,30}?(?:puas|kepuasan|satisfaction)",
            re.IGNORECASE,
        ),
    ),
    (
        "SF-MYTH-POOL",
        "fixed TikTok testing-pool quota",
        re.compile(
            r"(?:tiktok).{0,60}?(?:testing\s*pool|pool\s*pengujian).{0,40}?\b\d[\d.,]*\b"
            r"|(?:testing\s*pool|pool\s*pengujian).{0,40}?\b\d[\d.,]*\s*(?:views?|tayangan|penonton)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "SF-MYTH-NOVELTY-RATIO",
        "universal familiar:novel ratio",
        re.compile(
            r"(?:rasio|ratio|perbandingan).{0,40}?(?:familiar|baru|novel).{0,40}?(?:universal|ideal|pasti|wajib|\d+\s*:\s*\d+)"
            r"|(?:familiar|novel).{0,30}?\b\d+\s*:\s*\d+\b.{0,30}?(?:ideal|universal|terbaik|optimal)",
            re.IGNORECASE,
        ),
    ),
    (
        "SF-MYTH-PREDICTION-ERROR",
        "prediction error proven to raise short-form retention",
        re.compile(
            r"prediction\s*error.{0,60}?(?:terbukti|menjamin|pasti|proven|guarantees?).{0,40}?(?:retensi|retention|watch\s*time)",
            re.IGNORECASE,
        ),
    ),
    (
        "SF-MYTH-ZEIGARNIK",
        "Zeigarnik effect as open-loop evidence",
        re.compile(
            r"zeigarnik.{0,60}?(?:open\s*loop|retensi|retention|hook|membuat penonton|keeps? viewers?)",
            re.IGNORECASE,
        ),
    ),
    (
        "SF-MYTH-GUARANTEE",
        "guaranteed virality/retention formula",
        re.compile(
            r"(?:open\s*loop|hook).{0,40}?(?:selalu|pasti|menjamin|garansi|always|guarantees?).{0,30}?(?:viral|retensi|retention|fyp)",
            re.IGNORECASE,
        ),
    ),
    (
        "SF-MYTH-CUT-ON-BEAT",
        "cut-on-beat as a viral/winner requirement",
        re.compile(
            r"(?:cut[\s-]?on[\s-]?beat|beat[\s-]?sync).{0,48}?(?:wajib|harus|selalu|menjamin|pasti|required|must|always|guarantees?).{0,32}?(?:viral|menang|winner|retensi|retention|fyp)?"
            r"|(?:wajib|harus|required|must).{0,24}?(?:cut[\s-]?on[\s-]?beat|beat[\s-]?sync)",
            re.IGNORECASE,
        ),
    ),
    (
        "SF-MYTH-SFX-ENGINE",
        "SFX density as a viral engine",
        re.compile(
            r"(?:sfx|sound\s*effects?).{0,40}?(?:mesin\s+viral|membuat\s+viral|pasti\s+viral|guarantees?\s+viral|makes?\s+it\s+viral)"
            r"|(?:spam|banjir|tumpuk).{0,24}?(?:whoosh|glitch|bass[\s-]?drop|sfx)",
            re.IGNORECASE,
        ),
    ),
    (
        "SF-MYTH-SFX-CLICHE",
        "whoosh/glitch/bass-drop as required edit SFX",
        re.compile(
            r"(?:whoosh|glitch|bass[\s-]?drop).{0,36}?(?:wajib|harus|required|must|selalu|spam|banyak).{0,24}?(?:sfx|viral|edit)?"
            r"|(?:wajib|harus|required|must).{0,24}?(?:whoosh|glitch|bass[\s-]?drop)",
            re.IGNORECASE,
        ),
    ),
)

_STATIC_OPENING_RE = re.compile(
    r"\b(?:static(?:\s+lock[\s-]?off)?|lock[\s-]?off|zero[\s-]?motion|no[\s-]?motion|"
    r"tanpa\s+gerak|nol\s+gerak|diam(?:\s+penuh)?)\b",
    re.IGNORECASE,
)
_OPENING_MOTION_RE = re.compile(
    r"\b(?:zoom|push[\s_-]?in|push_in_subtle|shake|handheld|subtle_handheld|gerak|motion|pan|dolly|orbit)\b",
    re.IGNORECASE,
)
_SFX_CLICHE_RE = re.compile(r"\b(?:whoosh|glitch|bass[\s-]?drop)\b", re.IGNORECASE)
_SFX_NEGATION_RE = re.compile(
    r"\b(?:jangan|hindari|bukan|jarang|avoid|not|never|rare|skip)\b",
    re.IGNORECASE,
)
_JP_KR_RE = re.compile(r"\b(?:JP|KR|JAPAN|KOREA|JEPANG|KOREA)\b", re.IGNORECASE)


def load_shortform_rules(assets_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Load the machine-readable evidence rules cartridge."""
    eff_assets = (
        Path(assets_dir).resolve()
        if assets_dir is not None
        else Path(__file__).resolve().parents[1] / "assets"
    )
    rules_path = eff_assets / "shortform_evidence_rules.json"
    if not rules_path.is_file():
        raise FileNotFoundError(f"Short-form evidence rules not found: {rules_path}")
    data = json.loads(rules_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("claims"), list):
        raise ValueError("Invalid shortform_evidence_rules.json format")
    return data


def _norm_text(text: Any) -> str:
    return " ".join(
        strip_control_and_bidi(unicodedata.normalize("NFKC", str(text or ""))).split()
    ).strip()


def scan_myth_claims(text: str) -> Dict[str, Any]:
    """Scan copy for short-form claims the evidence audit rejects as stated.

    Negated/audit context (bukan, tidak, mitos, gagal, not, myth, ...) downgrades
    a hit to review_negated_context instead of fail.
    """
    clean = _norm_text(text)
    findings: List[Dict[str, Any]] = []
    if clean:
        for rule_id, label, pattern in _MYTH_PATTERNS:
            for match in pattern.finditer(clean):
                before = clean[max(0, match.start() - 64) : match.start()]
                negated = bool(_NEGATION_RE.search(before))
                findings.append(
                    {
                        "rule_id": "QA-SF03",
                        "myth_id": rule_id,
                        "label": label,
                        "matched_text": match.group(0),
                        "status": "review_negated_context" if negated else "fail",
                        "severity": "WARN" if negated else "ERROR",
                        "suggestion": (
                            "Labeli klaim ini sebagian/hipotesis atau hapus; "
                            "lihat assets/shortform_evidence_rules.json."
                        ),
                    }
                )
    if any(f["status"] == "fail" for f in findings):
        overall = "fail"
    elif findings:
        overall = "review_negated_context"
    else:
        overall = "pass"
    return {"overall_status": overall, "findings": findings}


def _finding(rule_id: str, severity: str, message: str, suggestion: str) -> Dict[str, Any]:
    return {
        "rule_id": rule_id,
        "severity": severity,
        "message": message,
        "suggestion": suggestion,
    }


def _num(raw: Any) -> Optional[float]:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def lint_shortform_brief(brief: Dict[str, Any]) -> Dict[str, Any]:
    """QA-SF01..QA-SF08 over an explicit short-form brief dict (see skill schema)."""
    if not isinstance(brief, dict):
        raise ValueError("brief must be a JSON object")
    findings: List[Dict[str, Any]] = []

    status = str(brief.get("evidence_status") or "").strip().lower()
    if status and status not in EVIDENCE_STATUSES:
        findings.append(
            _finding(
                "QA-SF03",
                "ERROR",
                f"evidence_status {status!r} tidak dikenal",
                f"Pakai salah satu: {', '.join(EVIDENCE_STATUSES)}.",
            )
        )

    # QA-SF01: premise readable in the first 3 seconds.
    if not _norm_text(brief.get("premise_0_3s")):
        findings.append(
            _finding(
                "QA-SF01",
                "ERROR",
                "premise_0_3s kosong",
                "Tulis topik + stakes yang terbaca <=3 detik (visual, ucapan, teks selaras).",
            )
        )

    # QA-SF02: calibrated open loop needs salience + importance + second-half payoff.
    opening = str(brief.get("opening_mode") or "").strip().lower()
    if opening not in ("", "payoff_first", "open_loop_calibrated"):
        findings.append(
            _finding(
                "QA-SF02",
                "ERROR",
                f"opening_mode {opening!r} tidak dikenal",
                "Pakai payoff_first atau open_loop_calibrated.",
            )
        )
    elif opening == "open_loop_calibrated":
        missing = [
            k for k in ("salience", "importance") if not _norm_text(brief.get(k))
        ]
        if missing:
            findings.append(
                _finding(
                    "QA-SF02",
                    "ERROR",
                    f"open loop tanpa {', '.join(missing)}",
                    "Information gap hanya bekerja bila salient + important; tanpa itu risiko swipe/information avoidance.",
                )
            )
        payoff = _num(brief.get("payoff_at_sec"))
        duration = _num(brief.get("duration_sec"))
        if payoff is None or payoff <= 0:
            findings.append(
                _finding(
                    "QA-SF02",
                    "ERROR",
                    "open loop tanpa payoff_at_sec",
                    "Jawab tuntas di paruh kedua; catat detik payoff.",
                )
            )
        elif duration and duration > 0 and payoff <= duration / 2.0:
            findings.append(
                _finding(
                    "QA-SF02",
                    "WARN",
                    "payoff open loop tidak di paruh kedua",
                    "Geser payoff ke paruh kedua atau ganti opening_mode=payoff_first.",
                )
            )

    # QA-SF03: myth claims anywhere in brief text.
    corpus = " ".join(
        _norm_text(v) for v in brief.values() if isinstance(v, str)
    )
    for hit in scan_myth_claims(corpus)["findings"]:
        if hit["status"] == "fail":
            findings.append(
                _finding(
                    "QA-SF03",
                    "ERROR",
                    f"Klaim mitos {hit['myth_id']}: {hit['matched_text']!r}",
                    hit["suggestion"],
                )
            )

    # QA-SF04: concrete share/save reason.
    for key in ("share_reason", "save_reason"):
        val = _norm_text(brief.get(key))
        if not val:
            findings.append(
                _finding(
                    "QA-SF04",
                    "WARN",
                    f"{key} kosong",
                    "Tulis siapa mengirim/menyimpan, ke siapa, dan kenapa (utilitas, humor, identitas).",
                )
            )
        elif _GENERIC_SHARE_RE.match(val):
            findings.append(
                _finding(
                    "QA-SF04",
                    "WARN",
                    f"{key} generik: {val!r}",
                    "Ganti ajakan generik dengan alasan kirim/simpan yang konkret.",
                )
            )

    # QA-SF05: on-screen text must not force rewatch through density.
    cps = _num(brief.get("on_screen_text_chars_per_sec"))
    if cps is not None and cps > 20.0:
        findings.append(
            _finding(
                "QA-SF05",
                "WARN",
                f"Teks layar {cps:.1f} karakter/detik terlalu padat",
                "Turunkan kepadatan teks; rewatch karena kebingungan bukan kepuasan.",
            )
        )

    # QA-SF06: duration bucket discipline, no artificial padding/loop.
    bucket = str(brief.get("duration_bucket") or "").strip()
    duration = _num(brief.get("duration_sec"))
    if bucket and bucket not in DURATION_BUCKETS:
        findings.append(
            _finding(
                "QA-SF06",
                "ERROR",
                f"duration_bucket {bucket!r} tidak dikenal",
                f"Pakai salah satu: {', '.join(DURATION_BUCKETS)}.",
            )
        )
    elif bucket and duration is not None:
        lo, hi = DURATION_BUCKETS[bucket]
        if not (lo - 3.0 <= duration <= hi + 3.0):
            findings.append(
                _finding(
                    "QA-SF06",
                    "ERROR",
                    f"duration_sec {duration:g} di luar bucket {bucket} (±3 dtk)",
                    "Samakan bucket pasangan eksperimen; jangan padding/loop artifisial.",
                )
            )
    if brief.get("artificial_loop") is True or brief.get("padding") is True:
        findings.append(
            _finding(
                "QA-SF06",
                "ERROR",
                "artificial_loop/padding terdeteksi",
                "Watch time dinilai dalam bucket durasi setara; loop artifisial tidak dihitung kepuasan.",
            )
        )

    # QA-SF07: one experiment variable per pair, fully identified.
    exp = brief.get("experiment")
    if isinstance(exp, dict) and exp:
        exp_id = str(exp.get("id") or "").strip().upper()
        arm = str(exp.get("arm") or "").strip().upper()
        if exp_id not in EXPERIMENTS or arm not in ("A", "B") or not _norm_text(exp.get("pair_id")):
            findings.append(
                _finding(
                    "QA-SF07",
                    "ERROR",
                    "experiment tidak lengkap (id A/B/C, arm A/B, pair_id wajib)",
                    "Satu variabel per pasangan; kunci bucket, jam unggah, subtopik, platform.",
                )
            )
        # QA-SF08: persona experiment records creator load.
        if exp_id == "C" and _num(brief.get("creator_load")) is None and not _norm_text(
            brief.get("creator_load_plan")
        ):
            findings.append(
                _finding(
                    "QA-SF08",
                    "WARN",
                    "Eksperimen C tanpa catatan beban kreator",
                    "Catat skor kelelahan/cemas 1-10 pasca-syuting sebagai outcome sekunder.",
                )
            )

    # QA-SF09: 0-3s camera — zoom/push-in (classy JP/KR) or shake (AI contest); never static.
    opening_cam = _norm_text(
        brief.get("opening_camera") or brief.get("camera_0_3s") or brief.get("opening_directive")
    )
    market_blob = " ".join(
        _norm_text(v)
        for v in (
            brief.get("market"),
            brief.get("markets"),
            " ".join(str(x) for x in brief["markets"]) if isinstance(brief.get("markets"), list) else "",
        )
        if v
    )
    contest = bool(brief.get("ai_contest")) or bool(
        re.search(r"\b(?:ai[\s-]?contest|aiwinter|lomba\s+ai)\b", _norm_text(brief.get("surface") or ""), re.I)
    )
    if opening_cam:
        static_hit = bool(_STATIC_OPENING_RE.search(opening_cam))
        has_motion = bool(_OPENING_MOTION_RE.search(opening_cam))
        if static_hit:
            findings.append(
                _finding(
                    "QA-SF09",
                    "ERROR",
                    "opening 0-3s tanpa gerak kamera (pola Under)",
                    "Classy JP/KR: zoom/push-in di 3 detik pertama. Lomba AI: handheld shake. Nol gerak = Under.",
                )
            )
        elif contest and not re.search(r"\b(?:shake|handheld|subtle_handheld)\b", opening_cam, re.I):
            findings.append(
                _finding(
                    "QA-SF09",
                    "WARN",
                    "lomba AI tanpa shake/handheld di 3 detik pertama",
                    "X JP AI contest: shake <3s 86% finalis vs 30% non-finalis terbawah (K05).",
                )
            )
        elif _JP_KR_RE.search(market_blob) and not re.search(
            r"\b(?:zoom|push[\s_-]?in|push_in_subtle)\b", opening_cam, re.I
        ) and not has_motion:
            findings.append(
                _finding(
                    "QA-SF09",
                    "WARN",
                    "pasar JP/KR tanpa zoom/push-in di 3 detik pertama",
                    "YT JP Top 84% vs Under 60%; KR Top 92% vs Under 80% zoom/push-in <3s (K04).",
                )
            )

    # QA-SF10: SFX is seasoning; keep sparse and clean (bell_chime), not whoosh/glitch/bass drop.
    sfx_blob = _norm_text(brief.get("sfx_palette") or brief.get("sound_design") or "")
    if sfx_blob:
        cliches = _SFX_CLICHE_RE.findall(sfx_blob)
        if cliches and not _SFX_NEGATION_RE.search(sfx_blob):
            findings.append(
                _finding(
                    "QA-SF10",
                    "WARN",
                    f"SFX klise editor {sorted({c.lower() for c in cliches})} — bumbu, bukan mesin viral",
                    "Hemat SFX; JP Top bell_chime 53% of SFX events. whoosh/glitch/bass drop = 8/7/3 dari 781 (K01-K02).",
                )
            )
    if brief.get("sfx_spam") is True:
        findings.append(
            _finding(
                "QA-SF10",
                "ERROR",
                "sfx_spam terdeteksi",
                "Median SFX/detik = 0 pada 569 video; finalis X JP lebih hemat SFX (32% vs 75%).",
            )
        )

    # QA-SF11: do not force cut-on-beat (pooled lift 1.06x vs random).
    if brief.get("force_cut_on_beat") is True:
        findings.append(
            _finding(
                "QA-SF11",
                "ERROR",
                "force_cut_on_beat tidak memisahkan pemenang",
                "12.309 cut di 489 video: 32,3% vs baseline acak ~30,4% (lift 1,06x); hanya 6% signifikan (K03).",
            )
        )

    errors = sum(1 for f in findings if f["severity"] == "ERROR")
    return {
        "passed": errors == 0,
        "error_count": errors,
        "warn_count": len(findings) - errors,
        "findings": findings,
    }


def _pick(row: Dict[str, Any], aliases: Tuple[str, ...]) -> Optional[float]:
    for key in aliases:
        if key in row and row[key] is not None:
            return _num(row[key])
    return None


def compute_video_metrics(row: Dict[str, Any]) -> Dict[str, Any]:
    """Normalized per-video metrics; missing denominators yield None, never guesses."""
    if not isinstance(row, dict):
        raise ValueError("metrics row must be a JSON object")
    views = _pick(row, ("views", "view_count", "plays"))
    qualified = _pick(
        row, ("qualified_views", "engaged_views", "reach", "unique_viewers", "viewers")
    )
    unique = _pick(row, ("unique_viewers", "reach", "viewers", "qualified_views"))
    complete = _pick(row, ("complete_views", "completed_views"))
    avg_watch = _pick(row, ("avg_watch_time_sec", "average_watch_time_sec"))
    duration = _pick(row, ("duration_sec",))
    shares = _pick(row, ("shares", "sends", "share_send", "shares_sends")) or 0.0
    saves = _pick(row, ("saves", "favorites", "save_favorite", "saves_favorites")) or 0.0
    discovery = _pick(row, ("discovery_views", "feed_search_views"))
    total_views = _pick(row, ("total_views",)) or views
    followers = _pick(row, ("new_followers", "followers_gained")) or 0.0

    def ratio(num: Optional[float], den: Optional[float], scale: float) -> Optional[float]:
        if num is None or den is None or den <= 0:
            return None
        return round(num / den * scale, 4)

    return {
        "views": views,
        "cr_pct": ratio(complete, qualified, 100.0),
        "apv_pct": ratio(avg_watch, duration, 100.0),
        "r3s_pct": _pick(row, ("r3s_pct", "retention_3s_pct")),
        "r25_pct": _pick(row, ("r25_pct",)),
        "r50_pct": _pick(row, ("r50_pct",)),
        "rpayoff_pct": _pick(row, ("rpayoff_pct",)),
        "ssr1000": ratio(shares + saves, qualified, 1000.0),
        "discovery_share_pct": ratio(discovery, total_views, 100.0),
        "fcr1000": ratio(followers, unique, 1000.0),
        "creator_load": _pick(row, ("creator_load",)),
    }


def wilcoxon_signed_rank(diffs: List[float]) -> Dict[str, Any]:
    """Two-sided Wilcoxon signed-rank test; exact sign-flip DP for n<=60."""
    clean = [float(d) for d in diffs if _num(d) is not None and float(d) != 0.0]
    n = len(clean)
    if n == 0:
        return {"n": 0, "w_plus": 0.0, "p_two_sided": 1.0, "method": "exact"}
    order = sorted(range(n), key=lambda i: abs(clean[i]))
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and abs(clean[order[j + 1]]) == abs(clean[order[i]]):
            j += 1
        avg_rank = (i + 1 + j + 1) / 2.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg_rank
        i = j + 1
    w_plus = sum(r for r, d in zip(ranks, clean) if d > 0)
    if n <= 60:
        doubled = [int(round(r * 2)) for r in ranks]
        total = sum(doubled)
        counts = [0] * (total + 1)
        counts[0] = 1
        for step in doubled:
            for s in range(total - step, -1, -1):
                counts[s + step] += counts[s]
        w2 = int(round(w_plus * 2))
        denom = float(2**n)
        p_le = sum(counts[: w2 + 1]) / denom
        p_ge = sum(counts[w2:]) / denom
        p_val = min(1.0, 2.0 * min(p_le, p_ge))
        method = "exact"
    else:
        mean_w = n * (n + 1) / 4.0
        var_w = n * (n + 1) * (2 * n + 1) / 24.0
        # Tie correction.
        abs_vals = sorted(abs(d) for d in clean)
        t = 1
        for a, b in zip(abs_vals, abs_vals[1:] + [None]):
            if b is not None and b == a:
                t += 1
            else:
                var_w -= (t**3 - t) / 48.0
                t = 1
        z = (abs(w_plus - mean_w) - 0.5) / math.sqrt(var_w) if var_w > 0 else 0.0
        p_val = min(1.0, math.erfc(max(0.0, z) / math.sqrt(2.0)))
        method = "normal_approx"
    return {
        "n": n,
        "w_plus": round(w_plus, 4),
        "p_two_sided": round(p_val, 6),
        "method": method,
    }


def _median_or_none(values: List[float]) -> Optional[float]:
    return round(float(statistics.median(values)), 4) if values else None


def evaluate_paired_experiment(
    pairs: List[Dict[str, Any]],
    experiment_id: str = "B",
    *,
    alpha: float = 0.05,
) -> Dict[str, Any]:
    """Decision rules over randomized paired blocks (A control vs B treatment).

    LOLOS: >=1 primary metric (CR per bucket or SSR1000) significant with a real
    effect (median dCR >= +5pp or SSR1000 relative >= +30%) and guardrails intact
    (R3s drop <=5pp, FCR1000 drop <=20%, creator load not significantly worse).
    GAGAL: primary significantly worse, or a guardrail breach.
    INKONKLUSIF: neither after >=15 pairs. BELUM_CUKUP_SAMPEL: <15 pairs.
    """
    exp_id = str(experiment_id or "B").strip().upper()
    if exp_id not in EXPERIMENTS:
        raise ValueError(f"experiment_id must be one of {tuple(EXPERIMENTS)}")
    if not isinstance(pairs, list) or not pairs:
        raise ValueError("pairs must be a non-empty list of {pair_id, a, b} objects")

    rows: List[Dict[str, Any]] = []
    for idx, pair in enumerate(pairs):
        if not isinstance(pair, dict) or not isinstance(pair.get("a"), dict) or not isinstance(pair.get("b"), dict):
            raise ValueError(f"pair #{idx + 1} must contain object fields 'a' and 'b'")
        rows.append(
            {
                "pair_id": str(pair.get("pair_id") or f"P{idx + 1:02d}"),
                "a": compute_video_metrics(pair["a"]),
                "b": compute_video_metrics(pair["b"]),
            }
        )

    def diffs(key: str, log: bool = False) -> List[float]:
        out: List[float] = []
        for r in rows:
            av, bv = r["a"].get(key), r["b"].get(key)
            if av is None or bv is None:
                continue
            if log:
                if av <= 0 or bv <= 0:
                    continue
                out.append(math.log(bv) - math.log(av))
            else:
                out.append(float(bv) - float(av))
        return out

    cr_d = diffs("cr_pct")
    ssr_log_d = diffs("ssr1000", log=True)
    r3s_d = diffs("r3s_pct")
    fcr_log_d = diffs("fcr1000", log=True)
    load_d = diffs("creator_load")
    views_a = [r["a"]["views"] for r in rows if r["a"].get("views") is not None]
    views_b = [r["b"]["views"] for r in rows if r["b"].get("views") is not None]
    log_lifts = [
        math.log((r["b"]["views"] + 1.0) / (r["a"]["views"] + 1.0))
        for r in rows
        if r["a"].get("views") is not None and r["b"].get("views") is not None
    ]

    cr_test = wilcoxon_signed_rank(cr_d)
    ssr_test = wilcoxon_signed_rank(ssr_log_d)
    median_dcr = _median_or_none(cr_d)
    ssr_rel = (
        round((math.exp(float(statistics.median(ssr_log_d))) - 1.0) * 100.0, 2)
        if ssr_log_d
        else None
    )
    median_dr3s = _median_or_none(r3s_d)
    fcr_rel = (
        round((math.exp(float(statistics.median(fcr_log_d))) - 1.0) * 100.0, 2)
        if fcr_log_d
        else None
    )
    load_test = wilcoxon_signed_rank(load_d)
    median_dload = _median_or_none(load_d)

    guardrail_breaches: List[str] = []
    if median_dr3s is not None and median_dr3s < -5.0:
        guardrail_breaches.append(f"R3s turun {median_dr3s:.2f}pp (>5pp)")
    if fcr_rel is not None and fcr_rel < -20.0:
        guardrail_breaches.append(f"FCR1000 turun {fcr_rel:.1f}% (>20%)")
    if ssr_rel is not None and ssr_rel < -25.0:
        guardrail_breaches.append(f"SSR1000 anjlok {ssr_rel:.1f}% (>25%)")
    if (
        exp_id == "C"
        and median_dload is not None
        and median_dload > 0
        and load_test["p_two_sided"] < alpha
    ):
        guardrail_breaches.append("Beban kreator memburuk signifikan (uji C)")

    cr_win = (
        cr_test["p_two_sided"] < alpha
        and median_dcr is not None
        and median_dcr >= 5.0
    )
    ssr_win = (
        ssr_test["p_two_sided"] < alpha
        and ssr_rel is not None
        and ssr_rel >= 30.0
    )
    cr_lose = (
        cr_test["p_two_sided"] < alpha
        and median_dcr is not None
        and median_dcr < 0
    )
    ssr_lose = (
        ssr_test["p_two_sided"] < alpha
        and ssr_rel is not None
        and ssr_rel < 0
    )

    n_pairs = len(rows)
    if n_pairs < MIN_PAIRS:
        decision = "BELUM_CUKUP_SAMPEL"
        action = f"Lanjutkan sampai minimal {MIN_PAIRS} pasang (standar {RECOMMENDED_PAIRS}-25) sebelum memutuskan."
    elif (cr_win or ssr_win) and not guardrail_breaches:
        decision = "LOLOS"
        action = "Jadikan perlakuan B baseline 60-70% jadwal produksi; lanjut siklus variabel berikutnya."
    elif cr_lose or ssr_lose or guardrail_breaches:
        decision = "GAGAL"
        action = "Hentikan varian B; diagnosis titik patah R3s vs R50% dan guardrail yang jebol."
    else:
        decision = "INKONKLUSIF"
        action = "Jangan adopsi sebagai aturan; pertahankan A atau uji ulang pada segmen audiens lain."

    med_a = _median_or_none([float(v) for v in views_a])
    med_b = _median_or_none([float(v) for v in views_b])
    return {
        "experiment_id": exp_id,
        "control": EXPERIMENTS[exp_id]["control"],
        "treatment": EXPERIMENTS[exp_id]["treatment"],
        "n_pairs": n_pairs,
        "decision": decision,
        "action": action,
        "alpha": alpha,
        "primary": {
            "cr": {"median_delta_pp": median_dcr, **cr_test},
            "ssr1000": {"median_relative_pct": ssr_rel, **ssr_test},
        },
        "guardrails": {
            "r3s_median_delta_pp": median_dr3s,
            "fcr1000_median_relative_pct": fcr_rel,
            "creator_load_median_delta": median_dload,
            "breaches": guardrail_breaches,
        },
        "views": {
            "median_a": med_a,
            "median_b": med_b,
            "median_ratio": round(med_b / med_a, 4) if med_a and med_b else None,
            "median_log_lift": _median_or_none(log_lifts),
        },
        "pairs": rows,
        "note": "Views are heavy-tailed: decisions use normalized ratios + median/log-lift, never mean views.",
    }


def render_metrics_template(
    evidence_status: str = "hipotesis", language: str = "id"
) -> str:
    """Publish-pack metrics block: T+24h note, T+7d decision, evidence label."""
    status = str(evidence_status or "hipotesis").strip().lower()
    if status not in EVIDENCE_STATUSES:
        status = "hipotesis"
    if str(language or "id").strip().lower() == "en":
        return (
            "## Short-Form Metrics (evidence-graded)\n"
            f"- evidence_status: {status}\n"
            "- Record T+24h (early) and T+7d/168h (decision); never mix platforms.\n"
            "- CR/APV per duration bucket; R3s, R25%, R50%, Rpayoff.\n"
            "- SSR1000 = (Shares/Sends + Saves/Favorites) / Qualified Views or Reach x 1,000.\n"
            "- Discovery Share and FCR1000 as guardrails; judge views by median/log-lift.\n"
            "- Experiments: randomized A/B pairs, 15 pairs minimum, 20-25 standard.\n"
        )
    return (
        "## Metrik Video Pendek (evidence-graded)\n"
        f"- evidence_status: {status}\n"
        "- Catat T+24 jam (awal) dan T+7 hari/168 jam (keputusan); jangan campur platform.\n"
        "- CR/APV per bucket durasi; R3s, R25%, R50%, Rpayoff.\n"
        "- SSR1000 = (Shares/Sends + Saves/Favorites) / Qualified Views atau Reach x 1.000.\n"
        "- Discovery Share dan FCR1000 sebagai guardrail; views dinilai via median/log-lift.\n"
        "- Eksperimen: pasangan A/B acak, minimal 15 pasang, standar 20-25 pasang.\n"
    )
