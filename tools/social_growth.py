"""Human-in-the-loop multi-social growth loop.

One coordinator morning brief. Four SQLite tracker views. CSV export.
First-hour reply angles. Milestone stories from real rows only.
Never posts, comments, or replies. Humans write and send every message.
"""
import argparse
import csv
import io
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.db import connect_db
from tools.social_ops import (
    A5_NOTE,
    ALL_PLATFORMS,
    PLATFORM_FORMATS,
    canonical_platform,
    cuan_due,
    ensure_social_tables,
    queue_list,
    _new_id,
    _now,
    _scrub,
)
from contextlib import closing

TRACKER_VIEWS: Dict[str, Sequence[str]] = {
    "posts_log": (
        "post_id", "platform", "url", "format", "hook", "impressions", "likes",
        "comments_replies", "saves_bookmarks", "profile_visits", "new_followers",
        "published_at",
    ),
    "daily_growth": (
        "row_id", "day", "platform", "followers", "net_delta", "manual_replies",
        "rest_day",
    ),
    "peer_benchmarks": (
        "bench_id", "platform", "account", "url", "hook", "impressions",
        "comments_replies", "comment_ratio", "notes",
    ),
    "draft_bank": (
        "draft_id", "platform", "format", "hook", "body", "priority", "status",
    ),
}
HUMAN_RULE = (
    "Manusia menulis dan mengirim setiap posting, komentar, dan balasan. "
    "Tidak ada auto-post atau auto-reply."
)
FIRST_HOUR_KIND: Dict[str, str] = {
    "instagram": "comment",
    "tiktok": "comment",
    "youtube": "comment",
    "linkedin": "comment",
    "facebook": "comment",
    "x": "reply",
    "threads": "reply",
}


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(str(value).replace(",", "").strip() or default))
    except (TypeError, ValueError):
        return default


def _today() -> str:
    return date.today().isoformat()


def posts_add(platform: str, hook: str = "", url: str = "", fmt: str = "",
              metrics: Optional[Dict[str, Any]] = None,
              published_at: Optional[float] = None,
              db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    plat = canonical_platform(platform)
    m = metrics or {}
    post_id = _new_id("post")
    now = _now()
    with closing(connect_db(path)) as conn:
        conn.execute(
            "INSERT INTO posts_log(post_id, platform, url, format, hook, impressions,"
            " likes, comments_replies, saves_bookmarks, profile_visits, new_followers,"
            " published_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (post_id, plat, _scrub(url), _scrub(fmt) or PLATFORM_FORMATS[plat]["format"],
             _scrub(hook), _int(m.get("impressions")), _int(m.get("likes")),
             _int(m.get("comments_replies")), _int(m.get("saves_bookmarks")),
             _int(m.get("profile_visits")), _int(m.get("new_followers")),
             published_at if published_at is not None else now, now),
        )
        conn.commit()
    return {"post_id": post_id, "platform": plat, "status": "logged", "a5": A5_NOTE}


def posts_list(platform: Optional[str] = None,
               db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    sql = "SELECT * FROM posts_log"
    args: List[Any] = []
    if platform:
        sql += " WHERE platform = ?"
        args.append(canonical_platform(platform))
    sql += " ORDER BY COALESCE(published_at, created_at) DESC"
    with closing(connect_db(path)) as conn:
        rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    return {"view": "posts_log", "items": rows, "count": len(rows)}


def growth_add(platform: str, followers: int, net_delta: int = 0,
               manual_replies: int = 0, rest_day: bool = False,
               day: Optional[str] = None,
               db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    plat = canonical_platform(platform)
    day_key = day or _today()
    row_id = _new_id("g")
    with closing(connect_db(path)) as conn:
        conn.execute(
            "INSERT INTO daily_growth(row_id, day, platform, followers, net_delta,"
            " manual_replies, rest_day, created_at) VALUES (?,?,?,?,?,?,?,?)"
            " ON CONFLICT(day, platform) DO UPDATE SET followers=excluded.followers,"
            " net_delta=excluded.net_delta, manual_replies=excluded.manual_replies,"
            " rest_day=excluded.rest_day",
            (row_id, day_key, plat, int(followers), int(net_delta),
             int(manual_replies), 1 if rest_day else 0, _now()),
        )
        conn.commit()
        stored = dict(conn.execute(
            "SELECT * FROM daily_growth WHERE day = ? AND platform = ?",
            (day_key, plat),
        ).fetchone())
    return {"row": stored, "rest_day": bool(stored["rest_day"]), "a5": A5_NOTE}


def growth_list(day: Optional[str] = None,
                db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    sql = "SELECT * FROM daily_growth"
    args: List[Any] = []
    if day:
        sql += " WHERE day = ?"
        args.append(day)
    sql += " ORDER BY day DESC, platform ASC"
    with closing(connect_db(path)) as conn:
        rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    return {"view": "daily_growth", "items": rows, "count": len(rows)}


def peer_add(platform: str, account: str, hook: str = "", url: str = "",
             impressions: int = 0, comments_replies: int = 0, notes: str = "",
             db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    plat = canonical_platform(platform)
    imps = max(0, int(impressions))
    comments = max(0, int(comments_replies))
    ratio = round(comments / imps, 4) if imps else 0.0
    bench_id = _new_id("peer")
    with closing(connect_db(path)) as conn:
        conn.execute(
            "INSERT INTO peer_benchmarks(bench_id, platform, account, url, hook,"
            " impressions, comments_replies, comment_ratio, notes, recorded_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (bench_id, plat, _scrub(account), _scrub(url), _scrub(hook),
             imps, comments, ratio, _scrub(notes), _now()),
        )
        conn.commit()
    return {"bench_id": bench_id, "platform": plat, "comment_ratio": ratio}


def peer_list(platform: Optional[str] = None,
              db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    sql = "SELECT * FROM peer_benchmarks"
    args: List[Any] = []
    if platform:
        sql += " WHERE platform = ?"
        args.append(canonical_platform(platform))
    sql += " ORDER BY comment_ratio DESC, recorded_at DESC"
    with closing(connect_db(path)) as conn:
        rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    return {"view": "peer_benchmarks", "items": rows, "count": len(rows)}


def draft_add(platform: str, body: str, hook: str = "", fmt: str = "",
              priority: int = 50, db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    plat = canonical_platform(platform)
    draft_id = _new_id("dbk")
    now = _now()
    with closing(connect_db(path)) as conn:
        conn.execute(
            "INSERT INTO draft_bank(draft_id, platform, format, hook, body, priority,"
            " status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (draft_id, plat, _scrub(fmt) or PLATFORM_FORMATS[plat]["format"],
             _scrub(hook), _scrub(body), int(priority), "draft", now, now),
        )
        conn.commit()
    return {"draft_id": draft_id, "platform": plat, "status": "draft", "a5": A5_NOTE}


def draft_list(db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    with closing(connect_db(path)) as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM draft_bank WHERE status = 'draft'"
            " ORDER BY priority DESC, created_at ASC").fetchall()]
    return {"view": "draft_bank", "items": rows, "count": len(rows), "a5": A5_NOTE}


def export_csv(view: str, db_path: Optional[Path] = None,
               out_path: Optional[Path] = None) -> Dict[str, Any]:
    if view not in TRACKER_VIEWS:
        raise ValueError("view must be posts_log, daily_growth, peer_benchmarks, or draft_bank")
    path = ensure_social_tables(db_path)
    cols = list(TRACKER_VIEWS[view])
    with closing(connect_db(path)) as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM %s" % view).fetchall()]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k, "") for k in cols})
    text = buf.getvalue()
    written = None
    if out_path is not None:
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        written = str(dest)
    return {"view": view, "rows": len(rows), "csv": text, "path": written,
            "sheets_hint": "Impor CSV ini ke Google Sheets. Jangan posting dari sini."}


def first_hour_ritual(hook: str, platforms: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    core = _scrub(hook)
    if not core:
        raise ValueError("hook is empty")
    chosen = [canonical_platform(p) for p in (platforms or ALL_PLATFORMS)]
    angles: List[Dict[str, Any]] = []
    for plat in chosen:
        kind = FIRST_HOUR_KIND[plat]
        prompts = [
            "Balas pertanyaan konkret di %s soal: %s" % (kind, core[:80]),
            "Tambah 1 bukti atau langkah, tanpa klaim baru.",
            "Ajak 1 orang jelaskan pengalamannya; jangan minta follow.",
        ]
        angles.append({
            "platform": plat,
            "kind": kind,
            "window_minutes": 60,
            "prompts": prompts,
            "human_writes": True,
            "human_sends": True,
        })
    return {
        "window_minutes": 60,
        "hook": core,
        "angles": angles,
        "human_rule": HUMAN_RULE,
        "auto_reply": False,
        "a5": A5_NOTE,
        "prompt_template": (
            "Jam pertama setelah terbit. Untuk tiap platform, manusia menulis "
            "%s sendiri. Pakai 1 sudut, 1 bukti, 0 CTA spam."
            % "/".join(sorted({FIRST_HOUR_KIND[p] for p in chosen}))
        ),
    }


def _metric_or_blank(value: Optional[int]) -> str:
    if value is None:
        return "{{angka}}"
    return str(int(value))


def milestone_story(db_path: Optional[Path] = None,
                    label: str = "milestone") -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    with closing(connect_db(path)) as conn:
        posts = [dict(r) for r in conn.execute("SELECT * FROM posts_log").fetchall()]
        growth = [dict(r) for r in conn.execute(
            "SELECT * FROM daily_growth ORDER BY day DESC").fetchall()]
    impressions = sum(int(p["impressions"] or 0) for p in posts) if posts else None
    comments = sum(int(p["comments_replies"] or 0) for p in posts) if posts else None
    new_follows = sum(int(p["new_followers"] or 0) for p in posts) if posts else None
    latest_by_plat: Dict[str, Dict[str, Any]] = {}
    for row in growth:
        latest_by_plat.setdefault(row["platform"], row)
    follower_bits = []
    for plat in ALL_PLATFORMS:
        row = latest_by_plat.get(plat)
        if row:
            follower_bits.append("%s=%s (delta %s%s)" % (
                plat, row["followers"], row["net_delta"],
                ", rest" if int(row["rest_day"]) else ""))
        else:
            follower_bits.append("%s={{angka}}" % plat)
    facts = (
        "posts=%s impressions=%s comments=%s new_followers=%s"
        % (len(posts) if posts else "{{angka}}",
           _metric_or_blank(impressions),
           _metric_or_blank(comments),
           _metric_or_blank(new_follows))
    )
    growth_line = "; ".join(follower_bits)
    title = _scrub(label) or "milestone"
    ig = [
        "Slide 1: %s" % title,
        "Slide 2: %s" % facts,
        "Slide 3: %s" % growth_line,
        "Slide 4: Yang dikerjakan manual minggu ini.",
        "Slide 5: Langkah berikutnya, tanpa angka baru.",
    ]
    short_script = (
        "Hook: %s. Bukti: %s. Pertumbuhan: %s. Tutup: angka ini dari log sendiri."
        % (title, facts, growth_line)
    )
    x_thread = [
        "1/ %s" % title,
        "2/ %s" % facts,
        "3/ %s" % growth_line,
        "4/ Semua angka dari posts_log + daily_growth. Kosong = {{angka}}.",
    ]
    linkedin = "Catatan %s. %s. Per platform: %s. Sumber: log internal, bukan perkiraan." % (
        title, facts, growth_line)
    threads_fb = "%s. %s. %s" % (title, facts, growth_line)
    missing = []
    if not posts:
        missing.append("posts_log")
    if not growth:
        missing.append("daily_growth")
    return {
        "label": title,
        "facts": facts,
        "growth": growth_line,
        "missing_sources": missing,
        "formats": {
            "instagram_carousel": ig,
            "tiktok_45_60s": short_script,
            "youtube_shorts_45_60s": short_script,
            "x_thread": x_thread,
            "linkedin_post": linkedin,
            "threads_post": threads_fb,
            "facebook_post": threads_fb,
        },
        "invented_metrics": False,
        "a5": A5_NOTE,
        "note": "Hanya angka dari SQLite. Slot kosong tetap {{angka}}.",
    }


def morning_brief(db_path: Optional[Path] = None,
                  day: Optional[str] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    day_key = day or _today()
    growth = growth_list(day=day_key, db_path=path)["items"]
    posts = posts_list(db_path=path)["items"][:7]
    peers = peer_list(db_path=path)["items"][:5]
    drafts = draft_list(db_path=path)["items"][:5]
    queued = queue_list(due_only=True, db_path=path)
    leads = cuan_due(db_path=path)
    by_plat = {row["platform"]: row for row in growth}
    lines: List[str] = []
    rest_platforms: List[str] = []
    for plat in ALL_PLATFORMS:
        row = by_plat.get(plat)
        if not row:
            lines.append("%s: belum ada log hari ini" % plat)
            continue
        if int(row["rest_day"]):
            rest_platforms.append(plat)
            lines.append("%s: rest day, followers %s" % (plat, row["followers"]))
        else:
            lines.append("%s: followers %s delta %s replies %s" % (
                plat, row["followers"], row["net_delta"], row["manual_replies"]))
    brief = {
        "coordinator": 1,
        "specialists_rolled_up": [
            "posts_log", "daily_growth", "peer_benchmarks", "draft_bank",
            "queue", "cuan",
        ],
        "day": day_key,
        "platforms": list(ALL_PLATFORMS),
        "growth_lines": lines,
        "rest_days": rest_platforms,
        "recent_posts": [
            {"platform": p["platform"], "hook": p["hook"],
             "impressions": p["impressions"], "comments_replies": p["comments_replies"]}
            for p in posts
        ],
        "peer_patterns": [
            {"platform": p["platform"], "account": p["account"],
             "comment_ratio": p["comment_ratio"], "hook": p["hook"]}
            for p in peers
        ],
        "drafts_ready": [
            {"platform": d["platform"], "hook": d["hook"], "priority": d["priority"]}
            for d in drafts
        ],
        "queue_due": queued["count"],
        "cuan_due": leads["due_count"],
        "cuan_unclosed": leads["unclosed_count"],
        "human_rule": HUMAN_RULE,
        "a5": A5_NOTE,
        "note": "Satu brief pagi. Modul spesialis tidak mengirim brief terpisah.",
    }
    brief["text"] = "Brief %s | %s | draft %d | cuan due %d" % (
        day_key, "; ".join(lines), len(drafts), leads["due_count"])
    return brief


def dispatch(cmd: str, args: Any, db_path: Optional[Path] = None) -> Any:
    metrics = json.loads(args.metrics) if getattr(args, "metrics", "") else {}
    if metrics and not isinstance(metrics, dict):
        raise ValueError("--metrics must be a JSON object")
    if cmd == "brief":
        return morning_brief(db_path=db_path, day=getattr(args, "day", "") or None)
    if cmd == "ritual":
        plats = [p.strip() for p in (getattr(args, "platforms", "") or "").split(",") if p.strip()] or None
        raw = getattr(args, "text", None) or ""
        return first_hour_ritual(raw, platforms=plats)
    if cmd == "milestone":
        return milestone_story(db_path=db_path, label=getattr(args, "title", "") or "milestone")
    if cmd == "export":
        view = getattr(args, "view", "") or "posts_log"
        out = Path(args.out) if getattr(args, "out", None) else None
        return export_csv(view, db_path=db_path, out_path=out)
    if cmd != "track":
        raise ValueError("unknown growth cmd: %s" % cmd)
    op = getattr(args, "op", "") or getattr(args, "action", "") or "list"
    view = getattr(args, "view", "") or "posts_log"
    if op == "posts-add":
        return posts_add(args.platform, hook=args.hook or args.text or "",
                         url=args.url, fmt=getattr(args, "format", "") or "",
                         metrics=metrics, db_path=db_path)
    if op == "growth-add":
        return growth_add(
            args.platform, followers=_int(metrics.get("followers"), _int(getattr(args, "followers", 0))),
            net_delta=_int(metrics.get("net_delta"), _int(getattr(args, "delta", 0))),
            manual_replies=_int(metrics.get("manual_replies"), _int(getattr(args, "replies", 0))),
            rest_day=bool(getattr(args, "rest_day", False) or metrics.get("rest_day")),
            day=getattr(args, "day", "") or None, db_path=db_path)
    if op == "peer-add":
        return peer_add(
            args.platform, account=args.name or args.account or "",
            hook=args.hook or args.text or "", url=args.url,
            impressions=_int(metrics.get("impressions")),
            comments_replies=_int(metrics.get("comments_replies")),
            notes=args.text or "", db_path=db_path)
    if op == "draft-add":
        return draft_add(args.platform, body=args.text or "", hook=args.hook or "",
                         fmt=getattr(args, "format", "") or "",
                         priority=_int(getattr(args, "priority", 50), 50),
                         db_path=db_path)
    if view == "daily_growth" or op == "growth-list":
        return growth_list(day=getattr(args, "day", "") or None, db_path=db_path)
    if view == "peer_benchmarks" or op == "peer-list":
        return peer_list(platform=args.platform or None, db_path=db_path)
    if view == "draft_bank" or op == "draft-list":
        return draft_list(db_path=db_path)
    return posts_list(platform=args.platform or None, db_path=db_path)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="social_growth")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("brief", "track", "ritual", "milestone", "export"):
        p = sub.add_parser(name)
        p.add_argument("--json", action="store_true")
        p.add_argument("--db")
        p.add_argument("--text", default="")
        p.add_argument("--platform", default="")
        p.add_argument("--platforms", default="")
        p.add_argument("--op", default="list")
        p.add_argument("--view", default="posts_log")
        p.add_argument("--url", default="")
        p.add_argument("--hook", default="")
        p.add_argument("--format", default="")
        p.add_argument("--metrics", default="")
        p.add_argument("--day", default="")
        p.add_argument("--title", default="")
        p.add_argument("--name", default="")
        p.add_argument("--account", default="")
        p.add_argument("--priority", type=int, default=50)
        p.add_argument("--followers", type=int, default=0)
        p.add_argument("--delta", type=int, default=0)
        p.add_argument("--replies", type=int, default=0)
        p.add_argument("--rest-day", action="store_true")
        p.add_argument("--out")
    args = ap.parse_args(argv)
    db = Path(args.db) if args.db else None
    try:
        result = dispatch(args.cmd, args, db_path=db)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
