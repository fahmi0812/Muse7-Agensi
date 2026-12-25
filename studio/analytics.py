"""Post-publish conversion analytics: separate empty views from follows, replies, leads, and clicks."""
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.db import SCHEMA_VERSION, connect_db, ensure_schema
from core.taint_guard import TaintGuard
from studio.feedback import resolve_db_path
from studio.trend import ensure_trend_tables

VALID_OBJECTIVES: Tuple[str, ...] = (
    "follows",
    "replies",
    "leads",
    "clicks",
    "watch_complete",
    "saves",
)
VALID_FORMATS: Tuple[str, ...] = ("9:16", "16:9", "short", "ugc", "comic")
_MAX_TEXT = 80


def _schema_path() -> Path:
    return Path(__file__).resolve().parent.parent / "memory" / "schema.sql"


def _ensure(db_path: Path) -> None:
    ensure_schema(db_path, _schema_path(), schema_version=SCHEMA_VERSION)
    ensure_trend_tables(db_path=db_path)


def _clean_token(value: Any, field: str, max_chars: int = _MAX_TEXT) -> str:
    guard = TaintGuard()
    cleaned, hits = guard.scrub_untrusted_text(str(value or ""))
    compact = " ".join(cleaned.split()).strip()
    if hits:
        raise ValueError(f"{field} contains untrusted or secret text")
    if len(compact) > max_chars:
        compact = compact[:max_chars]
    return compact


def _nonneg_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or value is None or value == "":
        if value is None or value == "":
            return 0
        raise ValueError(f"{field} must be a non-negative integer")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a non-negative integer") from exc
    if number < 0:
        raise ValueError(f"{field} must be a non-negative integer")
    return number


def conversion_breakdown(
    views: int,
    empty_views: Optional[int],
    follows: int,
    meaningful_replies: int,
    leads: int,
    clicks: int,
) -> Dict[str, Any]:
    """Separate vanity/empty views from real conversion actions."""
    conversions = int(follows) + int(meaningful_replies) + int(leads) + int(clicks)
    if empty_views is None:
        resolved_empty = max(0, int(views) - conversions)
        empty_source = "estimated"
    else:
        resolved_empty = int(empty_views)
        empty_source = "recorded"
    if resolved_empty > int(views):
        raise ValueError("empty_views cannot exceed views")
    engaged_views = max(0, int(views) - resolved_empty)
    conversion_rate = (float(conversions) / float(views)) if views > 0 else 0.0
    empty_view_rate = (float(resolved_empty) / float(views)) if views > 0 else 0.0
    return {
        "views": int(views),
        "empty_views": resolved_empty,
        "empty_views_source": empty_source,
        "engaged_views": engaged_views,
        "follows": int(follows),
        "meaningful_replies": int(meaningful_replies),
        "leads": int(leads),
        "clicks": int(clicks),
        "conversions": conversions,
        "conversion_rate": round(conversion_rate, 6),
        "empty_view_rate": round(empty_view_rate, 6),
    }


def record_publish_metrics(
    hook_id: str,
    format_name: str,
    views: int,
    follows: int = 0,
    meaningful_replies: int = 0,
    leads: int = 0,
    clicks: int = 0,
    empty_views: Optional[int] = None,
    episode_id: str = "",
    platform: str = "",
    objective: str = "",
    formula_id: str = "",
    post_id: Optional[str] = None,
    published_at: Optional[float] = None,
    data_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Insert or replace one published post metric row."""
    clean_hook = _clean_token(hook_id, "hook_id", 16).upper()
    if not clean_hook:
        raise ValueError("hook_id must not be empty")
    clean_format = _clean_token(format_name, "format", 16)
    if not clean_format:
        raise ValueError("format must not be empty")
    clean_episode = _clean_token(episode_id, "episode_id", 48)
    clean_platform = _clean_token(platform, "platform", 32).lower()
    clean_objective = _clean_token(objective, "objective", 32).lower()
    if clean_objective and clean_objective not in VALID_OBJECTIVES:
        raise ValueError(f"Unknown objective {objective!r} (expected {VALID_OBJECTIVES})")
    clean_formula = _clean_token(formula_id, "formula_id", 8).upper()

    n_views = _nonneg_int(views, "views")
    n_follows = _nonneg_int(follows, "follows")
    n_replies = _nonneg_int(meaningful_replies, "meaningful_replies")
    n_leads = _nonneg_int(leads, "leads")
    n_clicks = _nonneg_int(clicks, "clicks")
    n_empty: Optional[int]
    if empty_views is None or empty_views == "":
        n_empty = None
    else:
        n_empty = _nonneg_int(empty_views, "empty_views")

    breakdown = conversion_breakdown(n_views, n_empty, n_follows, n_replies, n_leads, n_clicks)
    resolved_post = _clean_token(post_id or f"post_{uuid.uuid4().hex[:12]}", "post_id", 48)
    now = time.time()
    resolved_db = resolve_db_path(data_dir=data_dir, db_path=db_path)
    _ensure(resolved_db)

    with closing(connect_db(resolved_db)) as conn:
        conn.execute(
            """
            INSERT INTO publish_metrics (
                post_id, episode_id, hook_id, formula_id, format, platform, objective,
                views, empty_views, follows, meaningful_replies, leads, clicks,
                published_at, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(post_id) DO UPDATE SET
                episode_id=excluded.episode_id,
                hook_id=excluded.hook_id,
                formula_id=excluded.formula_id,
                format=excluded.format,
                platform=excluded.platform,
                objective=excluded.objective,
                views=excluded.views,
                empty_views=excluded.empty_views,
                follows=excluded.follows,
                meaningful_replies=excluded.meaningful_replies,
                leads=excluded.leads,
                clicks=excluded.clicks,
                published_at=excluded.published_at,
                recorded_at=excluded.recorded_at;
            """,
            (
                resolved_post,
                clean_episode,
                clean_hook,
                clean_formula,
                clean_format,
                clean_platform,
                clean_objective,
                breakdown["views"],
                breakdown["empty_views"],
                breakdown["follows"],
                breakdown["meaningful_replies"],
                breakdown["leads"],
                breakdown["clicks"],
                float(published_at) if published_at is not None else now,
                now,
            ),
        )
        conn.commit()

    result = dict(breakdown)
    result.update(
        {
            "post_id": resolved_post,
            "episode_id": clean_episode,
            "hook_id": clean_hook,
            "formula_id": clean_formula,
            "format": clean_format,
            "platform": clean_platform,
            "objective": clean_objective,
        }
    )
    return result


def _row_breakdown(row: Any) -> Dict[str, Any]:
    breakdown = conversion_breakdown(
        int(row["views"]),
        int(row["empty_views"]),
        int(row["follows"]),
        int(row["meaningful_replies"]),
        int(row["leads"]),
        int(row["clicks"]),
    )
    breakdown.update(
        {
            "post_id": row["post_id"],
            "episode_id": row["episode_id"],
            "hook_id": row["hook_id"],
            "formula_id": row["formula_id"] if "formula_id" in row.keys() else "",
            "format": row["format"],
            "platform": row["platform"],
            "objective": row["objective"],
            "published_at": row["published_at"],
            "recorded_at": row["recorded_at"],
        }
    )
    return breakdown


def list_publish_metrics(
    hook_id: Optional[str] = None,
    format_name: Optional[str] = None,
    limit: int = 50,
    data_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    resolved_db = resolve_db_path(data_dir=data_dir, db_path=db_path)
    _ensure(resolved_db)
    cap = max(1, min(200, int(limit)))
    clauses: List[str] = []
    params: List[Any] = []
    if hook_id:
        clauses.append("hook_id = ?")
        params.append(str(hook_id).strip().upper())
    if format_name:
        clauses.append("format = ?")
        params.append(str(format_name).strip())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with closing(connect_db(resolved_db)) as conn:
        rows = conn.execute(
            f"""
            SELECT post_id, episode_id, hook_id, formula_id, format, platform, objective,
                   views, empty_views, follows, meaningful_replies, leads, clicks,
                   published_at, recorded_at
            FROM publish_metrics
            {where}
            ORDER BY recorded_at DESC
            LIMIT ?;
            """,
            (*params, cap),
        ).fetchall()
    return [_row_breakdown(row) for row in rows]


def top_converting_hooks(
    limit: int = 5,
    format_name: Optional[str] = None,
    objective: Optional[str] = None,
    min_views: int = 1,
    data_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Rank hooks by real conversion rate, then conversions, then lower empty-view rate."""
    resolved_db = resolve_db_path(data_dir=data_dir, db_path=db_path)
    _ensure(resolved_db)
    cap = max(1, min(21, int(limit)))
    clauses: List[str] = []
    params: List[Any] = []
    if format_name:
        clauses.append("format = ?")
        params.append(str(format_name).strip())
    if objective:
        clean_obj = str(objective).strip().lower()
        if clean_obj not in VALID_OBJECTIVES:
            raise ValueError(f"Unknown objective {objective!r} (expected {VALID_OBJECTIVES})")
        clauses.append("objective = ?")
        params.append(clean_obj)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with closing(connect_db(resolved_db)) as conn:
        rows = conn.execute(
            f"""
            SELECT hook_id, format,
                   SUM(views) AS views,
                   SUM(empty_views) AS empty_views,
                   SUM(follows) AS follows,
                   SUM(meaningful_replies) AS meaningful_replies,
                   SUM(leads) AS leads,
                   SUM(clicks) AS clicks,
                   COUNT(*) AS post_count
            FROM publish_metrics
            {where}
            GROUP BY hook_id, format;
            """,
            tuple(params),
        ).fetchall()

    ranked: List[Dict[str, Any]] = []
    for row in rows:
        views = int(row["views"] or 0)
        if views < int(min_views):
            continue
        breakdown = conversion_breakdown(
            views,
            int(row["empty_views"] or 0),
            int(row["follows"] or 0),
            int(row["meaningful_replies"] or 0),
            int(row["leads"] or 0),
            int(row["clicks"] or 0),
        )
        breakdown.update(
            {
                "hook_id": row["hook_id"],
                "format": row["format"],
                "post_count": int(row["post_count"] or 0),
            }
        )
        ranked.append(breakdown)

    ranked.sort(
        key=lambda item: (
            -float(item["conversion_rate"]),
            -int(item["conversions"]),
            float(item["empty_view_rate"]),
            str(item["hook_id"]),
            str(item["format"]),
        )
    )
    return ranked[:cap]


def conversion_score_map(
    format_name: Optional[str] = None,
    data_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, float]:
    """Map hook_id -> conversion_rate for hook ranking boosts."""
    scores: Dict[str, float] = {}
    for item in top_converting_hooks(
        limit=21,
        format_name=format_name,
        min_views=1,
        data_dir=data_dir,
        db_path=db_path,
    ):
        hid = str(item.get("hook_id") or "").upper()
        rate = float(item.get("conversion_rate") or 0.0)
        if hid:
            scores[hid] = max(scores.get(hid, 0.0), rate)
    return scores
