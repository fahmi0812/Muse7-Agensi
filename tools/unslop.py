"""Numbered unslop scanner for Muse7-Agency copy, docs, and critic findings."""
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Preserve pstack unslop rule IDs. Judgment-only rules stay in skills.
UNSLOP_RULE_IDS: Tuple[int, ...] = (
    3, 5, 7, 8, 9, 10, 12, 13, 15, 16, 17, 18, 19, 20, 22, 23, 24, 25, 26, 28, 30, 31, 33,
)

_AI_VOCAB_EN = (
    "additionally",
    "crucial",
    "delve",
    "enhance",
    "foster",
    "landscape",
    "pivotal",
    "showcase",
    "testament",
    "underscore",
    "vibrant",
)
_AI_VOCAB_ID = (
    "krusial",
    "lanskap",
    "memberdayakan",
    "revolusioner",
    "sinergi",
    "transformatif",
)
_ABSTRACT_NOUNS = (
    "substrate",
    "wedge",
    "vector",
    "nexus",
    "primitive",
    "harness",
    "surface",
    "scaffolding",
    "paradigm",
    "ratchet",
    "north star",
    "flywheel",
)
_FILLER = (
    (re.compile(r"\bin order to\b", re.IGNORECASE), "to"),
    (re.compile(r"\bit is important to note that\b", re.IGNORECASE), "delete the filler"),
    (re.compile(r"\bit(?:'s| is) worth noting(?: that)?\b", re.IGNORECASE), "delete the filler"),
    (re.compile(r"\bperlu dicatat(?: bahwa)?\b", re.IGNORECASE), "hapus pengisi"),
    (re.compile(r"\bdalam rangka\b", re.IGNORECASE), "untuk"),
    (re.compile(r"\bperlu diingat bahwa\b", re.IGNORECASE), "hapus pengisi"),
)
_CHATBOT = (
    re.compile(r"\bi hope this helps\b", re.IGNORECASE),
    re.compile(r"\blet me know if\b", re.IGNORECASE),
    re.compile(r"\bfeel free to\b", re.IGNORECASE),
    re.compile(r"\bsemoga (?:ini )?membantu\b", re.IGNORECASE),
    re.compile(r"\bjangan ragu untuk\b", re.IGNORECASE),
    re.compile(r"\bkabari saya jika\b", re.IGNORECASE),
)
_PRAISE_OPENERS = (
    re.compile(r"^(?:great question|absolutely|of course|certainly|happy to help)[,!.]?", re.IGNORECASE),
    re.compile(r"^(?:pertanyaan bagus|tentu saja|dengan senang hati)[,!.]?", re.IGNORECASE),
)
_GENERIC_CONCLUSIONS = (
    re.compile(r"\bin conclusion\b", re.IGNORECASE),
    re.compile(r"\bin summary\b", re.IGNORECASE),
    re.compile(r"\boverall,\b", re.IGNORECASE),
    re.compile(r"\bkesimpulannya\b", re.IGNORECASE),
    re.compile(r"\bsecara keseluruhan\b", re.IGNORECASE),
    re.compile(r"\bpada akhirnya\b", re.IGNORECASE),
)
_COPULA_SWAPS = (
    re.compile(r"\bserves as\b", re.IGNORECASE),
    re.compile(r"\bstands as\b", re.IGNORECASE),
    re.compile(r"\bboasts\b", re.IGNORECASE),
    re.compile(r"\bfeatures a\b", re.IGNORECASE),
)
_NOT_JUST = (
    re.compile(r"\bnot just\b.{1,80}\bbut\b", re.IGNORECASE),
    re.compile(r"\bnot only\b.{1,80}\bbut also\b", re.IGNORECASE),
    re.compile(r"\bit'?s not just\b.{1,80}\bit'?s\b", re.IGNORECASE),
    re.compile(r"\btidak hanya\b.{1,80}\b(?:tetapi|tapi|melainkan) juga\b", re.IGNORECASE),
    re.compile(r"\bbukan cuma\b.{1,80}\btapi juga\b", re.IGNORECASE),
    re.compile(r"\bbukan hanya\b.{1,80}\bmelainkan\b", re.IGNORECASE),
)
_TRAILING_ING = re.compile(
    r",\s+(?:highlighting|ensuring|underscoring|showcasing|emphasizing|reflecting|demonstrating)\b[^.]{0,80}",
    re.IGNORECASE,
)
_VAGUE_ATTR = re.compile(
    r"\b(?:experts believe|studies show|research suggests|para ahli percaya|banyak yang bilang)\b",
    re.IGNORECASE,
)
_FROM_TO = re.compile(r"\bfrom\s+([A-Za-z][\w-]{1,24})\s+to\s+([A-Za-z][\w-]{1,24})\b", re.IGNORECASE)
_SCALE_WORDS = frozenset(
    {
        "zero", "one", "two", "three", "start", "end", "min", "max", "low", "high",
        "left", "right", "top", "bottom", "jan", "dec", "am", "pm",
    }
)
_EM_EN_DASH = re.compile(r"[—–]")
_SPACED_HYPHEN_DASH = re.compile(r"\s-\s")
_BOLD_SPAN = re.compile(r"\*\*([^*]{1,40})\*\*")
_BOLD_LABEL = re.compile(r"\*\*([^*:\n]{1,40}):\*\*\s*([^\n]{0,80})")
_HEADING = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
_EMOJI = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002700-\U000027BF"
    "\U00002600-\U000026FF"
    "]+"
)
_CURLY_QUOTES = re.compile(r"[“”‘’]")
_HEDGES = re.compile(
    r"\b(?:might|could|perhaps|maybe|possibly|arguably|mungkin|barangkali|bisa jadi)\b",
    re.IGNORECASE,
)
_PLAIN_WORD = re.compile(r"\b(?:utilize[sd]?|leverage[sd]?|memanfaatkan|gunakan secara optimal)\b", re.IGNORECASE)
_ARROW_OR_ABBR = re.compile(r"(?:→|⇒|←|↔|\b(?:e\.g\.|i\.e\.|etc\.|dll\.)\b)", re.IGNORECASE)
_TRIAD_MARKERS = re.compile(
    r"\b(?:firstly|secondly|thirdly|pertama[,:]|kedua[,:]|ketiga[,:])\b",
    re.IGNORECASE,
)
_ADVERB_LY = re.compile(r"\b\w+ly\b", re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_MAX_HITS_PER_RULE = 12


def _finding(
    rule_num: int,
    matched_span: str,
    start: int,
    end: int,
    message: str,
    fix_hint: str,
    severity: str = "ERROR",
) -> Dict[str, Any]:
    return {
        "rule_id": f"UNSLOP-{rule_num:02d}",
        "rule_num": rule_num,
        "severity": severity,
        "matched_span": matched_span,
        "start": start,
        "end": end,
        "message": message,
        "fix_hint": fix_hint,
    }


def _add_regex_hits(
    findings: List[Dict[str, Any]],
    text: str,
    rule_num: int,
    pattern: re.Pattern,
    message: str,
    fix_hint: str,
    severity: str = "ERROR",
) -> None:
    count = 0
    for match in pattern.finditer(text):
        findings.append(
            _finding(
                rule_num,
                match.group(0),
                match.start(),
                match.end(),
                message,
                fix_hint,
                severity,
            )
        )
        count += 1
        if count >= _MAX_HITS_PER_RULE:
            break


def _word_pattern(words: Sequence[str]) -> re.Pattern:
    escaped = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    return re.compile(rf"\b(?:{escaped})\b", re.IGNORECASE)


def scan_unslop(text: str, severity: str = "ERROR") -> List[Dict[str, Any]]:
    """Return evidence-backed unslop findings for text."""
    if not text:
        return []
    findings: List[Dict[str, Any]] = []
    sev = severity if severity in ("ERROR", "WARN") else "ERROR"

    _add_regex_hits(
        findings,
        text,
        3,
        _TRAILING_ING,
        "Trailing -ing phrase adds no fact",
        "Delete the trailing -ing clause or replace it with a concrete result.",
        sev,
    )
    _add_regex_hits(
        findings,
        text,
        5,
        _VAGUE_ATTR,
        "Vague attribution without a named source",
        "Name the source or delete the claim.",
        sev,
    )
    _add_regex_hits(
        findings,
        text,
        7,
        _word_pattern(_AI_VOCAB_EN + _AI_VOCAB_ID),
        "AI vocabulary",
        "Replace the AI word with a plain verb or noun.",
        sev,
    )
    for pat in _COPULA_SWAPS:
        _add_regex_hits(
            findings,
            text,
            8,
            pat,
            "Inflated copula",
            "Use 'is' or 'has'.",
            sev,
        )
    for pat in _NOT_JUST:
        _add_regex_hits(
            findings,
            text,
            9,
            pat,
            "Forced contrast formula",
            "State the point without 'not just X, but Y'.",
            sev,
        )

    triad_hits = list(_TRIAD_MARKERS.finditer(text))
    if len(triad_hits) >= 3:
        first = triad_hits[0]
        findings.append(
            _finding(
                10,
                first.group(0),
                first.start(),
                first.end(),
                "Forced triad markers",
                "Drop the numbered triad and keep the facts that matter.",
                sev,
            )
        )

    for match in _FROM_TO.finditer(text):
        left = match.group(1).lower()
        right = match.group(2).lower()
        if left in _SCALE_WORDS or right in _SCALE_WORDS:
            continue
        if left.isdigit() or right.isdigit():
            continue
        findings.append(
            _finding(
                12,
                match.group(0),
                match.start(),
                match.end(),
                "From-X-to-Y span is not a real scale",
                "Name the actual items or delete the span.",
                sev,
            )
        )
        if sum(1 for item in findings if item["rule_num"] == 12) >= _MAX_HITS_PER_RULE:
            break

    _add_regex_hits(
        findings,
        text,
        13,
        _EM_EN_DASH,
        "Em dash or en dash",
        "Use a period or a comma.",
        sev,
    )
    _add_regex_hits(
        findings,
        text,
        13,
        _SPACED_HYPHEN_DASH,
        "Hyphen used as a dash",
        "Use a period or a comma.",
        sev,
    )

    bold_spans = list(_BOLD_SPAN.finditer(text))
    if len(bold_spans) >= 4:
        first = bold_spans[0]
        findings.append(
            _finding(
                15,
                first.group(0),
                first.start(),
                first.end(),
                "Bold applied to many nouns or labels",
                "Keep bold for one emphasis, not every proper noun.",
                sev,
            )
        )

    for match in _BOLD_LABEL.finditer(text):
        label = match.group(1).strip().lower()
        rest = match.group(2).strip().lower()
        if label and rest.startswith(label.split()[0]):
            findings.append(
                _finding(
                    16,
                    match.group(0),
                    match.start(),
                    match.end(),
                    "Bold label restates the line",
                    "Delete the bold label and keep the sentence.",
                    sev,
                )
            )

    for match in _HEADING.finditer(text):
        title = match.group(2).strip()
        words = [w for w in re.findall(r"[A-Za-z]+", title) if w.lower() not in {"a", "an", "the", "of", "and", "or", "to"}]
        if len(words) >= 3 and all(w[:1].isupper() and w[1:].islower() for w in words):
            findings.append(
                _finding(
                    17,
                    match.group(0),
                    match.start(),
                    match.end(),
                    "Title Case heading",
                    "Rewrite the heading in sentence case.",
                    sev,
                )
            )

    _add_regex_hits(
        findings,
        text,
        18,
        _EMOJI,
        "Decorative emoji",
        "Delete the emoji.",
        sev,
    )
    _add_regex_hits(
        findings,
        text,
        19,
        _CURLY_QUOTES,
        "Curly quote",
        "Use a straight quote.",
        sev,
    )
    for pat in _CHATBOT:
        _add_regex_hits(
            findings,
            text,
            20,
            pat,
            "Chatbot closer",
            "Delete the chatbot phrase and stop.",
            sev,
        )

    stripped = text.lstrip()
    for pat in _PRAISE_OPENERS:
        match = pat.search(stripped)
        if match:
            start = len(text) - len(stripped) + match.start()
            findings.append(
                _finding(
                    22,
                    match.group(0),
                    start,
                    start + len(match.group(0)),
                    "Praise or agreement opener",
                    "Start with the answer.",
                    sev,
                )
            )
            break

    for pat, replacement in _FILLER:
        _add_regex_hits(
            findings,
            text,
            23,
            pat,
            "Filler phrase",
            f"Replace with '{replacement}'." if replacement != "delete the filler" and replacement != "hapus pengisi" else "Delete the filler.",
            sev,
        )

    hedge_hits = list(_HEDGES.finditer(text))
    if len(hedge_hits) >= 2:
        first = hedge_hits[0]
        findings.append(
            _finding(
                24,
                first.group(0),
                first.start(),
                first.end(),
                "Stacked hedges",
                "Keep at most one hedge: 'may'.",
                sev,
            )
        )

    for pat in _GENERIC_CONCLUSIONS:
        _add_regex_hits(
            findings,
            text,
            25,
            pat,
            "Generic conclusion",
            "State the specific plan or fact.",
            sev,
        )

    _add_regex_hits(
        findings,
        text,
        26,
        _word_pattern(_ABSTRACT_NOUNS),
        "Abstract metaphor noun",
        "Use the concrete word for the thing.",
        sev,
    )

    offset = 0
    prose_chunks: List[str] = []
    for line in text.splitlines():
        stripped_line = line.strip()
        if not stripped_line or stripped_line.startswith(("#", "|", "-", "*")):
            continue
        prose_chunks.extend(_SENTENCE_SPLIT.split(stripped_line))
    for sentence in prose_chunks:
        words = re.findall(r"\b\w+\b", sentence)
        start = text.find(sentence, offset)
        if start < 0:
            start = offset
        end = start + len(sentence)
        offset = end
        if len(words) > 40:
            span = sentence.strip()[:80]
            findings.append(
                _finding(
                    28,
                    span,
                    start,
                    end,
                    "Sentence carries more than one idea or is too long to reread cleanly",
                    "Split the sentence.",
                    sev,
                )
            )
        ly_hits = _ADVERB_LY.findall(sentence)
        if len(ly_hits) >= 3:
            findings.append(
                _finding(
                    30,
                    ly_hits[0],
                    start,
                    end,
                    "Stacked adverbs",
                    "Cut the adverbs or use a stronger verb.",
                    sev,
                )
            )

    _add_regex_hits(
        findings,
        text,
        31,
        _PLAIN_WORD,
        "Inflated verb",
        "Use 'use' or 'pakai'.",
        sev,
    )
    _add_regex_hits(
        findings,
        text,
        33,
        _ARROW_OR_ABBR,
        "Arrow or abbreviated form",
        "Spell out the arrow or abbreviation in a whole sentence.",
        sev,
    )
    return findings


def scan_unslop_summary(text: str, severity: str = "ERROR") -> Dict[str, Any]:
    """Return findings plus compact counts for CLI consumers."""
    findings = scan_unslop(text, severity=severity)
    rule_ids = sorted({item["rule_id"] for item in findings})
    return {
        "finding_count": len(findings),
        "rule_ids": rule_ids,
        "findings": findings,
        "passed": len(findings) == 0,
    }


def first_matched_span(findings: Sequence[Dict[str, Any]], rule_id: Optional[str] = None) -> str:
    """Return the first matched span, optionally filtered by rule_id."""
    for item in findings:
        if rule_id is None or item.get("rule_id") == rule_id:
            return str(item.get("matched_span") or "")
    return ""
