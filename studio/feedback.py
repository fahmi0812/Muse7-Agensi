"""Failure-to-skill feedback loop: persist QA/critic/hook misses as reusable learned rules."""
import hashlib
import re
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.config import Muse7Config
from core.db import SCHEMA_VERSION, connect_db, ensure_schema
from core.taint_guard import TaintGuard
from studio.episodes import atomic_write_text

VALID_SOURCE_KINDS: Tuple[str, ...] = ("hook_fail", "qa_miss", "critic_reject")
VALID_SEVERITIES: Tuple[str, ...] = ("WARN", "ERROR")
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}", re.IGNORECASE)
_MAX_RULE_CHARS = 400
_MAX_PATTERN_CHARS = 160
_MAX_TAGS_CHARS = 160
_SKILL_SLUG = "learned-failures"
_SKILL_MAX_BYTES = 6144


def _schema_path() -> Path:
    return Path(__file__).resolve().parent.parent / "memory" / "schema.sql"


def resolve_db_path(data_dir: Optional[Path] = None, db_path: Optional[Path] = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    if data_dir is not None:
        return Path(data_dir) / "muse7.db"
    return Muse7Config().db_path


def _ensure(db_path: Path) -> None:
    ensure_schema(db_path, _schema_path(), schema_version=SCHEMA_VERSION)


def _scrub(text: Any, max_chars: int) -> str:
    guard = TaintGuard()
    cleaned, _ = guard.scrub_untrusted_text(str(text or ""))
    compact = " ".join(cleaned.split()).strip()
    if len(compact) > max_chars:
        compact = compact[: max_chars - 3].rstrip() + "..."
    return compact


def _normalize_key(source_kind: str, rule_text: str, pattern: str) -> str:
    blob = f"{source_kind}|{rule_text.lower()}|{pattern.lower()}"
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _tokens(text: str) -> set:
    return {tok.lower() for tok in _TOKEN_RE.findall(str(text or ""))}


def record_learned_rule(
    source_kind: str,
    rule_text: str,
    pattern: str = "",
    topic_tags: str = "",
    severity: str = "WARN",
    data_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    materialize_skill: bool = True,
) -> Dict[str, Any]:
    """Insert or bump a structured learned rule and optionally rewrite the user skill file."""
    kind = str(source_kind or "").strip().lower()
    if kind not in VALID_SOURCE_KINDS:
        raise ValueError(f"Unknown source_kind {source_kind!r} (expected {VALID_SOURCE_KINDS})")
    sev = str(severity or "WARN").strip().upper()
    if sev not in VALID_SEVERITIES:
        raise ValueError(f"Unknown severity {severity!r} (expected WARN or ERROR)")

    clean_rule = _scrub(rule_text, _MAX_RULE_CHARS)
    if not clean_rule:
        raise ValueError("rule_text must not be empty after sanitization")
    clean_pattern = _scrub(pattern, _MAX_PATTERN_CHARS)
    clean_tags = _scrub(topic_tags, _MAX_TAGS_CHARS)
    rule_id = f"lr_{_normalize_key(kind, clean_rule, clean_pattern)}"
    now = time.time()
    resolved_db = resolve_db_path(data_dir=data_dir, db_path=db_path)
    _ensure(resolved_db)

    created = False
    with closing(connect_db(resolved_db)) as conn:
        existing = conn.execute(
            "SELECT rule_id, hit_count FROM learned_rules WHERE rule_id = ?;",
            (rule_id,),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE learned_rules
                SET hit_count = hit_count + 1,
                    last_seen_at = ?,
                    topic_tags = CASE WHEN ? != '' THEN ? ELSE topic_tags END,
                    severity = ?,
                    status = 'active'
                WHERE rule_id = ?;
                """,
                (now, clean_tags, clean_tags, sev, rule_id),
            )
            hit_count = int(existing["hit_count"]) + 1
        else:
            conn.execute(
                """
                INSERT INTO learned_rules (
                    rule_id, source_kind, rule_text, pattern, topic_tags,
                    severity, hit_count, status, created_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, 'active', ?, ?);
                """,
                (rule_id, kind, clean_rule, clean_pattern, clean_tags, sev, now, now),
            )
            hit_count = 1
            created = True
        conn.commit()

    skill_path = None
    if materialize_skill:
        skill_path = str(materialize_learned_skill(data_dir=data_dir, db_path=resolved_db))

    return {
        "rule_id": rule_id,
        "source_kind": kind,
        "rule_text": clean_rule,
        "pattern": clean_pattern,
        "topic_tags": clean_tags,
        "severity": sev,
        "hit_count": hit_count,
        "created": created,
        "skill_path": skill_path,
    }


def list_learned_rules(
    topic: str = "",
    source_kind: Optional[str] = None,
    limit: int = 20,
    data_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Return active learned rules, optionally ranked by topic overlap."""
    if source_kind is not None and source_kind not in VALID_SOURCE_KINDS:
        raise ValueError(f"Unknown source_kind {source_kind!r} (expected {VALID_SOURCE_KINDS})")
    resolved_db = resolve_db_path(data_dir=data_dir, db_path=db_path)
    _ensure(resolved_db)
    cap = max(1, min(100, int(limit)))
    with closing(connect_db(resolved_db)) as conn:
        if source_kind:
            rows = conn.execute(
                """
                SELECT rule_id, source_kind, rule_text, pattern, topic_tags,
                       severity, hit_count, status, created_at, last_seen_at
                FROM learned_rules
                WHERE status = 'active' AND source_kind = ?
                ORDER BY hit_count DESC, last_seen_at DESC;
                """,
                (source_kind,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT rule_id, source_kind, rule_text, pattern, topic_tags,
                       severity, hit_count, status, created_at, last_seen_at
                FROM learned_rules
                WHERE status = 'active'
                ORDER BY hit_count DESC, last_seen_at DESC;
                """
            ).fetchall()

    topic_tokens = _tokens(topic)
    scored: List[Tuple[int, int, float, Dict[str, Any]]] = []
    for row in rows:
        item = {k: row[k] for k in row.keys()}
        overlap = 0
        if topic_tokens:
            blob = f"{item.get('rule_text', '')} {item.get('pattern', '')} {item.get('topic_tags', '')}"
            overlap = len(topic_tokens & _tokens(blob))
            if overlap == 0 and topic_tokens:
                # Keep unmatched rules available for unfiltered listing, but rank them last.
                overlap = 0
        scored.append((overlap, int(item.get("hit_count") or 0), float(item.get("last_seen_at") or 0.0), item))

    if topic_tokens:
        scored.sort(key=lambda tup: (-tup[0], -tup[1], -tup[2], str(tup[3].get("rule_id"))))
        return [tup[3] for tup in scored if tup[0] > 0][:cap]
    return [tup[3] for tup in scored[:cap]]


def relevant_rules_for_topic(
    topic: str,
    limit: int = 5,
    data_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Surface learned rules that overlap the current brief/review topic."""
    return list_learned_rules(topic=topic, limit=limit, data_dir=data_dir, db_path=db_path)


def record_qa_findings(
    findings: Sequence[Dict[str, Any]],
    topic: str = "",
    source_kind: str = "qa_miss",
    data_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Turn ERROR (and critic) findings into learned rules."""
    recorded: List[Dict[str, Any]] = []
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        severity = str(finding.get("severity") or "WARN").upper()
        if source_kind == "qa_miss" and severity != "ERROR":
            continue
        rule_id = str(finding.get("rule_id") or "QA")
        message = str(finding.get("message") or "").strip()
        hint = str(finding.get("fix_hint") or "").strip()
        if not message:
            continue
        rule_text = f"{rule_id}: {message}"
        if hint:
            rule_text = f"{rule_text} Fix: {hint}"
        recorded.append(
            record_learned_rule(
                source_kind=source_kind,
                rule_text=rule_text,
                pattern=rule_id,
                topic_tags=topic,
                severity="ERROR" if severity == "ERROR" else "WARN",
                data_dir=data_dir,
                db_path=db_path,
                materialize_skill=False,
            )
        )
    if recorded:
        materialize_learned_skill(data_dir=data_dir, db_path=db_path)
    return recorded


def match_learned_rules(
    text: str,
    rules: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Return learned rules whose pattern or distinctive tokens appear in text."""
    haystack = str(text or "").lower()
    hits: List[Dict[str, Any]] = []
    for rule in rules:
        pattern = str(rule.get("pattern") or "").strip()
        rule_text = str(rule.get("rule_text") or "").strip()
        matched = False
        if pattern and len(pattern) >= 4 and pattern.lower() in haystack:
            matched = True
        elif rule_text:
            distinctive = [tok for tok in _tokens(rule_text) if len(tok) >= 5]
            if distinctive and sum(1 for tok in distinctive if tok in haystack) >= min(3, len(distinctive)):
                matched = True
        if matched:
            hits.append(dict(rule))
    return hits


def materialize_learned_skill(
    data_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    user_skills_dir: Optional[Path] = None,
) -> Path:
    """Write a compact reusable SKILL.md of active learned rules under the user skills dir."""
    resolved_db = resolve_db_path(data_dir=data_dir, db_path=db_path)
    rules = list_learned_rules(limit=40, data_dir=data_dir, db_path=resolved_db)
    if user_skills_dir is not None:
        skills_root = Path(user_skills_dir)
    elif data_dir is not None:
        skills_root = Path(data_dir) / "skills"
    else:
        skills_root = Muse7Config().user_skills_dir
    skill_dir = skills_root / _SKILL_SLUG
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_path = skill_dir / "SKILL.md"

    lines = [
        "---",
        "name: learned-failures",
        "domain: creator_studio",
        "description: Reusable rules distilled from failed hooks, QA misses, and critic rejections.",
        "---",
        "",
        "# Learned Failures",
        "",
        "Apply these rules before writing or reviewing the next brief. Do not repeat recorded misses.",
        "",
    ]
    if not rules:
        lines.append("- No learned rules recorded yet.")
    else:
        for rule in rules:
            kind = rule.get("source_kind")
            hits = rule.get("hit_count")
            text = rule.get("rule_text")
            lines.append(f"- [{kind} x{hits}] {text}")
    body = "\n".join(lines).rstrip() + "\n"
    encoded = body.encode("utf-8")
    if len(encoded) > _SKILL_MAX_BYTES:
        trimmed: List[str] = lines[:8]
        for rule in rules:
            candidate = trimmed + [f"- [{rule.get('source_kind')} x{rule.get('hit_count')}] {rule.get('rule_text')}"]
            blob = ("\n".join(candidate).rstrip() + "\n").encode("utf-8")
            if len(blob) > _SKILL_MAX_BYTES - 40:
                break
            trimmed = candidate
        trimmed.append("- Additional older rules remain in SQLite learned_rules.")
        body = "\n".join(trimmed).rstrip() + "\n"
    atomic_write_text(skill_path, body)
    return skill_path
