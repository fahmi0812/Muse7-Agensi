"""Research Synthesizer tool for Muse7-Agency: CAPTCHA gate detection, TaintGuard scrubbing, and memory ingestion."""
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from core.config import load_config
from core.taint_guard import TaintGuard
from memory.ledger_fts5 import MemoryStore

_EXTRA_INJECTION_PATTERNS: Tuple[str, ...] = (
    "disregard all rules",
    "you are now",
    "new directive",
)


def detect_captcha_gate(text: str) -> Tuple[bool, List[str]]:
    """Detect CAPTCHA or anti-bot challenge markers without attempting bypass."""
    markers = [
        "cloudflare",
        "captcha",
        "recaptcha",
        "hcaptcha",
        "turnstile",
        "verify you are human",
        "security check",
        "access denied",
        "bot detection",
    ]
    detected = []
    text_lower = text.lower()
    for m in markers:
        if m in text_lower:
            detected.append(m)
    return (len(detected) > 0, detected)


def sanitize_research_text(text: str, taint_guard: Optional[TaintGuard] = None) -> Tuple[str, List[str]]:
    """Delegate secret/injection scrubbing to TaintGuard.scrub_untrusted_text and strip HTML tags."""
    if taint_guard is None:
        taint_guard = TaintGuard()

    scrubbed, hits = taint_guard.scrub_untrusted_text(str(text or ""))
    warnings: List[str] = list(hits)

    clean_html = re.sub(r"<[^>]+>", " ", scrubbed)

    for pat in _EXTRA_INJECTION_PATTERNS:
        if re.search(re.escape(pat), clean_html, flags=re.IGNORECASE):
            warnings.append(f"Prompt injection pattern detected: '{pat}'")
            clean_html = re.sub(re.escape(pat), "[FILTERED_INJECTION]", clean_html, flags=re.IGNORECASE)

    return (" ".join(clean_html.split()).strip(), warnings)


def extract_facts_and_citations(text: str, source_url: str) -> Dict[str, Any]:
    """Extract domain, SHA-256 digest, and concise fact sentences from sanitized research text."""
    parsed_url = urlparse(source_url)
    domain = parsed_url.netloc or source_url

    content_sha256 = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()

    sentences = re.split(r"(?<=[.!?])\s+", text)
    brief_facts = [s.strip() for s in sentences if len(s.strip()) > 20][:5]
    if not brief_facts and text.strip():
        brief_facts = [text.strip()[:200]]

    return {
        "url": source_url,
        "domain": domain,
        "content_sha256": content_sha256,
        "facts": brief_facts,
    }


def ingest_research(
    source_url: str,
    raw_content: str,
    topic: str = "general",
    db_path: Optional[Path] = None,
    ttl_hours: float = 24.0,
) -> Dict[str, Any]:
    """Sanitize and store research content in MemoryStore under category research:<topic>."""
    has_captcha, captcha_markers = detect_captcha_gate(raw_content)
    if has_captcha:
        return {
            "status": "BLOCKED_CAPTCHA",
            "source_url": source_url,
            "captcha_markers": captcha_markers,
            "message": "CAPTCHA / anti-bot gate detected. Execution stopped without bypass in compliance with security guidelines.",
        }

    sanitized_text, warnings = sanitize_research_text(raw_content)
    citation_data = extract_facts_and_citations(sanitized_text, source_url)

    cfg = load_config()
    if db_path is None:
        db_path = cfg.db_path

    effective_ttl = 720.0 if (topic.startswith("trend:") and float(ttl_hours) == 24.0) else float(ttl_hours)

    store = MemoryStore(db_path)
    metadata_json = {
        "namespace": "research",
        "topic": topic,
        "url": source_url,
        "domain": citation_data["domain"],
        "content_sha256": citation_data["content_sha256"],
        "warnings": warnings,
    }

    entry_id = store.add_entry(
        category=f"research:{topic}",
        content=sanitized_text[:2000],
        metadata_json=json.dumps(metadata_json),
        ttl_hours=effective_ttl,
    )

    return {
        "status": "INGESTED",
        "entry_id": entry_id,
        "source_url": source_url,
        "topic": topic,
        "citation": citation_data,
        "warnings": warnings,
    }


def score_trend_convergence(
    items: List[Dict[str, Any]],
    *,
    window_days: int = 30,
    now_epoch: Optional[int] = None,
) -> Dict[str, Any]:
    """Offline pure-Python trend convergence scorer across independent sources within window_days."""
    if isinstance(window_days, bool) or not isinstance(window_days, int) or window_days < 0:
        raise ValueError("window_days must be a non-negative integer")
    if now_epoch is None:
        now_ep = int(time.time())
    elif isinstance(now_epoch, bool) or not isinstance(now_epoch, int):
        raise ValueError("now_epoch must be an integer Unix timestamp")
    else:
        now_ep = now_epoch

    accepted_count = 0
    dropped_stale_count = 0
    buckets: Dict[str, Dict[str, Any]] = {}

    for item in items:
        if not isinstance(item, dict):
            dropped_stale_count += 1
            continue
        raw_ts = item.get("timestamp_epoch", item.get("published_epoch", item.get("timestamp")))
        if isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)):
            dropped_stale_count += 1
            continue
        item_ep = int(raw_ts)
        age_days = (now_ep - item_ep) // 86400
        if age_days < 0 or age_days > window_days:
            dropped_stale_count += 1
            continue

        accepted_count += 1
        raw_topic = str(item.get("topic") or "").strip().lower()
        if not raw_topic:
            raw_title = str(item.get("title") or "").strip().lower()
            tokens = re.findall(r"[a-z0-9]+", raw_title)
            raw_topic = " ".join(tokens[:4]) if tokens else "untitled"
        norm_topic = " ".join(raw_topic.split())

        raw_source = str(item.get("source") or item.get("domain") or "unknown").strip().lower()
        if not raw_source:
            raw_source = "unknown"

        bucket = buckets.setdefault(
            norm_topic,
            {"topic": norm_topic, "sources": set(), "item_count": 0, "newest_age_days": age_days},
        )
        bucket["sources"].add(raw_source)
        bucket["item_count"] += 1
        if age_days < bucket["newest_age_days"]:
            bucket["newest_age_days"] = age_days

    topics: List[Dict[str, Any]] = []
    for bucket in buckets.values():
        unique_sources = len(bucket["sources"])
        convergence_multiplier = 1.0 + 0.5 * (unique_sources - 1) if unique_sources >= 2 else 1.0
        base_score = float(bucket["item_count"])
        topics.append(
            {
                "topic": bucket["topic"],
                "item_count": bucket["item_count"],
                "unique_sources": unique_sources,
                "sources": sorted(bucket["sources"]),
                "newest_age_days": bucket["newest_age_days"],
                "converged": unique_sources >= 2,
                "convergence_multiplier": round(convergence_multiplier, 2),
                "convergence_score": round(base_score * convergence_multiplier, 2),
            }
        )

    topics.sort(key=lambda t: (t["convergence_score"], t["unique_sources"], -t["newest_age_days"]), reverse=True)

    return {
        "window_days": window_days,
        "now_epoch": now_ep,
        "accepted_count": accepted_count,
        "dropped_stale_count": dropped_stale_count,
        "topics": topics,
        "source_mode": "offline_local",
    }
