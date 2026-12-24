"""Multi-social ops: radar, distro queue, desk pack, cuan sequencer, proof drafts.

Stdlib + SQLite only. Draft-first: never posts, comments, DMs, or emails.
Stay quiet when radar signals miss the bar. Missing metrics stay {{angka}}.
"""
import argparse
import json
import os
import sqlite3
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.db import connect_db, ensure_schema
from core.taint_guard import TaintGuard
from tools.social_agent import (
    ALIASES,
    PLATFORMS,
    beats,
    caption_lint,
    detect,
    hookscore_one,
    humanize,
    parse_rows,
)

ALL_PLATFORMS: Tuple[str, ...] = (
    "instagram", "tiktok", "youtube", "x", "threads", "linkedin", "facebook",
)
PLATFORM_FORMATS: Dict[str, Dict[str, str]] = {
    "instagram": {"format": "reels_carousel", "aspect": "9:16", "alt_aspect": "1:1"},
    "tiktok": {"format": "short_video", "aspect": "9:16", "alt_aspect": "1:1"},
    "youtube": {"format": "shorts", "aspect": "9:16", "alt_aspect": "16:9"},
    "x": {"format": "post_thread", "aspect": "16:9", "alt_aspect": "1:1"},
    "threads": {"format": "conversation", "aspect": "1:1", "alt_aspect": "9:16"},
    "linkedin": {"format": "professional_post", "aspect": "1:1", "alt_aspect": "16:9"},
    "facebook": {"format": "reels_page", "aspect": "9:16", "alt_aspect": "1:1"},
}
ENGAGE_ANGLES: Dict[str, Tuple[str, ...]] = {
    "instagram": ("comment", "remix"),
    "tiktok": ("duet", "stitch"),
    "youtube": ("reply", "short"),
    "x": ("reply", "quote"),
    "threads": ("reply", "quote"),
    "linkedin": ("comment", "repost_note"),
    "facebook": ("comment", "share_note"),
}
DESK_ASPECTS: Dict[str, Dict[str, Any]] = {
    "9:16": {"width": 1080, "height": 1920, "safe": "tengah 80% vertikal"},
    "1:1": {"width": 1080, "height": 1080, "safe": "tengah kotak, teks jauh dari tepi"},
    "16:9": {"width": 1920, "height": 1080, "safe": "judul kiri, thumbnail kanan"},
}
CUAN_CHANNELS: Tuple[str, ...] = ("email", "x", "instagram", "linkedin", "threads")
CADENCE_DAYS: Tuple[int, ...] = (0, 3, 7)
RADAR_BAR = 55.0
A5_NOTE = "Draft saja. Posting/komentar/DM/email hanya setelah persetujuan eksplisit (A5)."
MAX_ROWS = 500
SOCIAL_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS social_queue (
    item_id TEXT PRIMARY KEY,
    idea TEXT NOT NULL,
    platform TEXT NOT NULL,
    format TEXT NOT NULL DEFAULT '',
    draft TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    due_at REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS social_leads (
    lead_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    channel TEXT NOT NULL,
    intent TEXT NOT NULL DEFAULT 'unknown',
    status TEXT NOT NULL DEFAULT 'open',
    notes TEXT NOT NULL DEFAULT '',
    last_touch_at REAL,
    next_due_at REAL,
    cadence_step INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS social_touches (
    touch_id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL,
    day_offset INTEGER NOT NULL,
    channel TEXT NOT NULL,
    draft TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at REAL NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES social_leads(lead_id)
);
CREATE TABLE IF NOT EXISTS posts_log (
    post_id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    format TEXT NOT NULL DEFAULT '',
    hook TEXT NOT NULL DEFAULT '',
    impressions INTEGER NOT NULL DEFAULT 0,
    likes INTEGER NOT NULL DEFAULT 0,
    comments_replies INTEGER NOT NULL DEFAULT 0,
    saves_bookmarks INTEGER NOT NULL DEFAULT 0,
    profile_visits INTEGER NOT NULL DEFAULT 0,
    new_followers INTEGER NOT NULL DEFAULT 0,
    published_at REAL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS daily_growth (
    row_id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    platform TEXT NOT NULL,
    followers INTEGER NOT NULL DEFAULT 0,
    net_delta INTEGER NOT NULL DEFAULT 0,
    manual_replies INTEGER NOT NULL DEFAULT 0,
    rest_day INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    UNIQUE(day, platform)
);
CREATE TABLE IF NOT EXISTS peer_benchmarks (
    bench_id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    account TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    hook TEXT NOT NULL DEFAULT '',
    impressions INTEGER NOT NULL DEFAULT 0,
    comments_replies INTEGER NOT NULL DEFAULT 0,
    comment_ratio REAL NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    recorded_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS draft_bank (
    draft_id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    format TEXT NOT NULL DEFAULT '',
    hook TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 50,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
"""
QUEUE_STATUSES = ("draft", "approved", "scheduled", "posted_manual", "skipped")
LEAD_STATUSES = ("open", "waiting", "won", "lost", "closed")
_GUARD = TaintGuard()


def canonical_platform(name: str) -> str:
    key = ALIASES.get(name.lower().strip(), name.lower().strip())
    if key not in PLATFORMS:
        raise ValueError("unknown platform: %s" % name)
    return key


def resolve_db_path(db_path: Optional[Path] = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    data = Path(os.environ.get("MUSE7_DATA_DIR", str(Path.home() / ".muse7")))
    return data / "muse7.db"


def ensure_social_tables(db_path: Optional[Path] = None) -> Path:
    path = resolve_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ensure_schema(path)
    with closing(connect_db(path)) as conn:
        conn.executescript(SOCIAL_TABLES_SQL)
        conn.commit()
    return path


def _scrub(text: str) -> str:
    cleaned, _hits = _GUARD.scrub_untrusted_text(text or "")
    return cleaned.strip()


def _now() -> float:
    return time.time()


def _new_id(prefix: str) -> str:
    return "%s_%s" % (prefix, uuid.uuid4().hex[:12])


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).replace(",", "").strip() or default)
    except (TypeError, ValueError):
        return default


def parse_signal_rows(raw: str) -> List[Dict[str, Any]]:
    text = raw.strip()
    if not text:
        return []
    if text[0] in "[{":
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("signals") or data.get("rows") or [data]
        if not isinstance(data, list):
            raise ValueError("JSON radar input must be a list")
        rows = [r for r in data if isinstance(r, dict)]
    else:
        rows = parse_rows(text)
    if len(rows) > MAX_ROWS:
        raise ValueError("radar input exceeds %d rows" % MAX_ROWS)
    return rows


def radar(rows: Sequence[Dict[str, Any]], bar: float = RADAR_BAR,
          keywords: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    keys = [k.lower() for k in (keywords or []) if str(k).strip()]
    scored: List[Dict[str, Any]] = []
    for row in rows:
        platform_raw = str(row.get("platform") or "x").strip() or "x"
        try:
            platform = canonical_platform(platform_raw)
        except ValueError:
            continue
        body = _scrub(str(row.get("text") or row.get("hook") or row.get("title") or ""))
        if not body:
            continue
        mentions = _as_float(row.get("mentions"), 0.0)
        engagement = _as_float(row.get("engagement") or row.get("views"), 0.0)
        age_hours = _as_float(row.get("age_hours"), 24.0)
        recency = 100.0 if age_hours <= 24 else 70.0 if age_hours <= 72 else 40.0 if age_hours <= 168 else 15.0
        heat = min(100.0, mentions * 8.0 + min(engagement, 5000.0) / 50.0)
        hook = hookscore_one(body[:180])
        key_hit = 20.0 if keys and any(k in body.lower() for k in keys) else 0.0
        score = round(min(100.0, 0.35 * recency + 0.30 * heat + 0.25 * hook["score"] + key_hit), 1)
        angles = ENGAGE_ANGLES[platform]
        scored.append({
            "platform": platform,
            "source": _scrub(str(row.get("source") or row.get("account") or "")),
            "text": body[:400],
            "score": score,
            "hook_verdict": hook["verdict"],
            "angles": list(angles),
            "age_hours": age_hours,
        })
    scored.sort(key=lambda r: r["score"], reverse=True)
    cleared = [r for r in scored if r["score"] >= bar]
    if not cleared:
        return {
            "status": "QUIET",
            "bar": bar,
            "scanned": len(scored),
            "cleared": 0,
            "briefs": [],
            "note": "Tidak ada sinyal yang lolos ambang. Tetap diam.",
            "a5": A5_NOTE,
        }
    briefs: List[Dict[str, Any]] = []
    for item in cleared[:8]:
        angle = item["angles"][0]
        draft = humanize(
            "Soal: %s. Sudut %s di %s. Satu klaim, satu tanya."
            % (item["text"][:140], angle, PLATFORMS[item["platform"]]["label"])
        )["text"]
        briefs.append({
            "platform": item["platform"],
            "angle": angle,
            "alt_angle": item["angles"][1] if len(item["angles"]) > 1 else angle,
            "source": item["source"],
            "score": item["score"],
            "draft": draft,
            "why": "Skor %.1f >= %.1f; hook %s" % (item["score"], bar, item["hook_verdict"]),
        })
    return {
        "status": "ACTION",
        "bar": bar,
        "scanned": len(scored),
        "cleared": len(cleared),
        "briefs": briefs,
        "a5": A5_NOTE,
        "note": "Brief engagement draft. Bukan perintah posting.",
    }


def distro(idea: str, platforms: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    core = _scrub(idea)
    if not core:
        raise ValueError("idea is empty")
    chosen = [canonical_platform(p) for p in (platforms or ALL_PLATFORMS)]
    drafts: List[Dict[str, Any]] = []
    for platform in chosen:
        meta = PLATFORM_FORMATS[platform]
        label = PLATFORMS[platform]["label"]
        if platform == "x":
            body = "%s. Satu klaim." % core[:240]
        elif platform == "linkedin":
            body = "Catatan kerja: %s. Konteks, bukti, satu ajakan diskusi." % core
        elif platform == "threads":
            body = "%s — menurutmu bagian mana yang paling kepakai?" % core
        elif platform == "youtube":
            body = "%s. Tonton sampai payoff, lalu cek deskripsi." % core
        elif platform == "tiktok":
            body = "%s. Hook 3 detik, teks layar, satu ajakan." % core
        elif platform == "instagram":
            body = "%s. Simpan jika langkahnya kepakai." % core
        else:
            body = "%s. Konteks komunitas, caption lebih panjang." % core
        cleaned = humanize(body)["text"]
        lint = caption_lint(cleaned, platform=platform)
        drafts.append({
            "platform": platform,
            "label": label,
            "format": meta["format"],
            "aspect": meta["aspect"],
            "alt_aspect": meta["alt_aspect"],
            "draft": cleaned,
            "lint": lint,
            "status": "draft",
        })
    return {
        "idea": core,
        "platforms": chosen,
        "drafts": drafts,
        "count": len(drafts),
        "a5": A5_NOTE,
        "note": "Tulis ulang per platform; jangan tempel identik.",
    }


def queue_add(idea: str, platform: str, draft: str = "",
              due_at: Optional[float] = None,
              db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    plat = canonical_platform(platform)
    now = _now()
    item_id = _new_id("q")
    body = _scrub(draft or idea)
    with closing(connect_db(path)) as conn:
        conn.execute(
            "INSERT INTO social_queue(item_id, idea, platform, format, draft, status,"
            " due_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (item_id, _scrub(idea), plat, PLATFORM_FORMATS[plat]["format"], body,
             "draft", due_at, now, now),
        )
        conn.commit()
    return {"item_id": item_id, "platform": plat, "status": "draft", "a5": A5_NOTE}


def queue_list(status: Optional[str] = None, due_only: bool = False,
               db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    now = _now()
    sql = "SELECT * FROM social_queue"
    args: List[Any] = []
    clauses: List[str] = []
    if status:
        if status not in QUEUE_STATUSES:
            raise ValueError("unknown queue status: %s" % status)
        clauses.append("status = ?")
        args.append(status)
    if due_only:
        clauses.append("due_at IS NOT NULL AND due_at <= ? AND status IN ('draft','approved','scheduled')")
        args.append(now)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY COALESCE(due_at, created_at) ASC"
    with closing(connect_db(path)) as conn:
        rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    return {"items": rows, "count": len(rows), "a5": A5_NOTE}


def queue_set_status(item_id: str, status: str,
                     db_path: Optional[Path] = None) -> Dict[str, Any]:
    if status not in QUEUE_STATUSES:
        raise ValueError("unknown queue status: %s" % status)
    if status == "posted_manual":
        # Manual mark only; this tool never publishes.
        pass
    path = ensure_social_tables(db_path)
    with closing(connect_db(path)) as conn:
        cur = conn.execute(
            "UPDATE social_queue SET status = ?, updated_at = ? WHERE item_id = ?",
            (status, _now(), item_id),
        )
        conn.commit()
        if cur.rowcount != 1:
            raise ValueError("queue item not found: %s" % item_id)
    return {"item_id": item_id, "status": status, "a5": A5_NOTE}


def desk_pack(script: str, aspect: str = "9:16",
              caption: str = "", alt_text: str = "",
              title: str = "") -> Dict[str, Any]:
    if aspect not in DESK_ASPECTS:
        raise ValueError("aspect must be 9:16, 1:1, or 16:9")
    spec = DESK_ASPECTS[aspect]
    timed = beats(_scrub(script), wpm=150.0)
    cap = _scrub(caption or title or script.split(".")[0])
    alt = _scrub(alt_text or ("Cuplikan: %s" % (title or cap[:80])))
    stamps = [
        {"index": b["index"], "start": b["start"], "seconds": b["seconds"],
         "caption": b["text"][:80]}
        for b in timed["beats"][:12]
    ]
    return {
        "aspect": aspect,
        "width": spec["width"],
        "height": spec["height"],
        "safe_zone": spec["safe"],
        "title": _scrub(title),
        "caption": cap,
        "alt_text": alt,
        "timestamps": stamps,
        "total_seconds": timed["total_seconds"],
        "beat_flags": timed["flags"],
        "thumbnail": {
            "aspect": aspect,
            "text": (_scrub(title) or cap)[:42],
            "note": "Thumbnail teks pendek, kontras tinggi, tanpa klaim baru.",
        },
        "platforms": {
            p: {
                "primary": PLATFORM_FORMATS[p]["aspect"] == aspect,
                "format": PLATFORM_FORMATS[p]["format"],
            }
            for p in ALL_PLATFORMS
        },
        "a5": A5_NOTE,
        "note": "Paket stills/clips/thumbnail. Render tetap lewat studio clip/render.",
    }


def cuan_add(name: str, channel: str, intent: str = "unknown",
             notes: str = "", db_path: Optional[Path] = None) -> Dict[str, Any]:
    ch = channel.lower().strip()
    aliases = {"ig": "instagram", "li": "linkedin", "twitter": "x"}
    ch = aliases.get(ch, ch)
    if ch not in CUAN_CHANNELS:
        raise ValueError("channel must be email, x, instagram, linkedin, or threads")
    path = ensure_social_tables(db_path)
    now = _now()
    lead_id = _new_id("lead")
    next_due = now  # Day 0
    with closing(connect_db(path)) as conn:
        conn.execute(
            "INSERT INTO social_leads(lead_id, name, channel, intent, status, notes,"
            " last_touch_at, next_due_at, cadence_step, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (lead_id, _scrub(name), ch, _scrub(intent) or "unknown", "open",
             _scrub(notes), None, next_due, 0, now, now),
        )
        conn.commit()
    draft = cuan_draft(lead_id, db_path=path)
    return {"lead_id": lead_id, "channel": ch, "status": "open",
            "next_due_at": next_due, "day0_draft": draft, "a5": A5_NOTE}


def _lead_row(conn: sqlite3.Connection, lead_id: str) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM social_leads WHERE lead_id = ?", (lead_id,)).fetchone()
    if row is None:
        raise ValueError("lead not found: %s" % lead_id)
    return dict(row)


def cuan_draft(lead_id: str, db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    with closing(connect_db(path)) as conn:
        lead = _lead_row(conn, lead_id)
        step = int(lead["cadence_step"] or 0)
        day = CADENCE_DAYS[min(step, len(CADENCE_DAYS) - 1)]
        name = lead["name"]
        channel = lead["channel"]
        intent = lead["intent"]
        if day == 0:
            body = "Halo %s, saya follow-up soal %s. Kalau masih relevan, kabari slot 10 menit." % (
                name, intent)
        elif day == 3:
            body = "Halo %s, follow-up hari ke-3. Masih terbuka untuk bahas %s?" % (name, intent)
        else:
            body = "Halo %s, penutup loop hari ke-7 soal %s. Jika tidak, saya tutup follow-up." % (
                name, intent)
        cleaned = humanize(body)["text"]
        touch_id = _new_id("touch")
        conn.execute(
            "INSERT INTO social_touches(touch_id, lead_id, day_offset, channel, draft, status, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (touch_id, lead_id, day, channel, cleaned, "draft", _now()),
        )
        conn.commit()
    return {
        "touch_id": touch_id,
        "lead_id": lead_id,
        "channel": channel,
        "day_offset": day,
        "draft": cleaned,
        "status": "draft",
        "a5": A5_NOTE,
        "note": "Jangan kirim otomatis.",
    }


def cuan_advance(lead_id: str, db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    now = _now()
    with closing(connect_db(path)) as conn:
        lead = _lead_row(conn, lead_id)
        step = int(lead["cadence_step"] or 0) + 1
        if step >= len(CADENCE_DAYS):
            conn.execute(
                "UPDATE social_leads SET status = ?, cadence_step = ?, last_touch_at = ?,"
                " next_due_at = NULL, updated_at = ? WHERE lead_id = ?",
                ("waiting", step, now, now, lead_id),
            )
            conn.commit()
            return {"lead_id": lead_id, "status": "waiting", "cadence_step": step,
                    "note": "Cadence Day 0/3/7 selesai. Cek loop closer.", "a5": A5_NOTE}
        created = float(lead["created_at"])
        next_due = created + CADENCE_DAYS[step] * 86400.0
        conn.execute(
            "UPDATE social_leads SET cadence_step = ?, last_touch_at = ?, next_due_at = ?,"
            " status = ?, updated_at = ? WHERE lead_id = ?",
            (step, now, next_due, "open", now, lead_id),
        )
        conn.commit()
    return {"lead_id": lead_id, "cadence_step": step, "next_due_at": next_due,
            "status": "open", "a5": A5_NOTE}


def cuan_close(lead_id: str, status: str = "closed",
               db_path: Optional[Path] = None) -> Dict[str, Any]:
    if status not in LEAD_STATUSES:
        raise ValueError("unknown lead status: %s" % status)
    path = ensure_social_tables(db_path)
    with closing(connect_db(path)) as conn:
        _lead_row(conn, lead_id)
        conn.execute(
            "UPDATE social_leads SET status = ?, next_due_at = NULL, updated_at = ?"
            " WHERE lead_id = ?",
            (status, _now(), lead_id),
        )
        conn.commit()
    return {"lead_id": lead_id, "status": status, "a5": A5_NOTE}


def cuan_list(db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    with closing(connect_db(path)) as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM social_leads ORDER BY created_at DESC").fetchall()]
    return {"leads": rows, "count": len(rows), "a5": A5_NOTE}


def cuan_due(db_path: Optional[Path] = None) -> Dict[str, Any]:
    path = ensure_social_tables(db_path)
    now = _now()
    with closing(connect_db(path)) as conn:
        due = [dict(r) for r in conn.execute(
            "SELECT * FROM social_leads WHERE status IN ('open','waiting')"
            " AND next_due_at IS NOT NULL AND next_due_at <= ?"
            " ORDER BY next_due_at ASC",
            (now,),
        ).fetchall()]
        unclosed = [dict(r) for r in conn.execute(
            "SELECT * FROM social_leads WHERE status IN ('open','waiting')"
            " AND cadence_step >= 3 AND (next_due_at IS NULL OR next_due_at <= ?)",
            (now,),
        ).fetchall()]
    return {
        "due": due,
        "unclosed_loops": unclosed,
        "due_count": len(due),
        "unclosed_count": len(unclosed),
        "a5": A5_NOTE,
        "note": "Loop closer: follow-up jatuh tempo atau cadence habis tanpa status closed/won/lost.",
    }


def proof_draft(notes: str, metrics: Optional[Dict[str, Any]] = None,
                client: str = "") -> Dict[str, Any]:
    body = _scrub(notes)
    if not body:
        raise ValueError("notes are empty")
    metrics = metrics or {}
    verified: Dict[str, Any] = {}
    missing: List[str] = []
    for key in ("views", "follows", "leads", "clicks", "revenue"):
        if key in metrics and str(metrics[key]).strip() not in ("", "{{angka}}"):
            verified[key] = metrics[key]
        else:
            missing.append(key)
    metric_line = ", ".join(
        "%s=%s" % (k, verified[k]) for k in verified
    ) or "metrik terverifikasi belum ada"
    placeholders = ", ".join("%s={{angka}}" % k for k in missing)
    who = _scrub(client) or "{{klien}}"
    case = humanize(
        "Studi kasus %s. Fakta proyek: %s. Metrik: %s. %s"
        % (who, body[:500], metric_line, placeholders)
    )["text"]
    detect_row = detect(case)
    hooks = [
        {"hypothesis": "Hook bukti: sebut 1 angka terverifikasi di 3 detik pertama.",
         "label": "hipotesis"},
        {"hypothesis": "Hook proses: tunjukkan sebelum/sesudah dari catatan proyek.",
         "label": "hipotesis"},
        {"hypothesis": "Hook keberatan: jawab 1 keraguan yang tertulis di catatan.",
         "label": "hipotesis"},
    ]
    if verified:
        first_key = next(iter(verified))
        hooks[0]["hypothesis"] = (
            "Hook bukti: %s %s dari catatan terverifikasi." % (first_key, verified[first_key])
        )
        hooks[0]["label"] = "sebagian" if missing else "terverifikasi"
    return {
        "client": who,
        "case_study": case,
        "verified_metrics": verified,
        "missing_metrics": missing,
        "hook_hypotheses": hooks,
        "detect": {"score": detect_row["score"], "verdict": detect_row["verdict"]},
        "a5": A5_NOTE,
        "note": "Jangan isi {{angka}} tanpa sumber. Label: terverifikasi/sebagian/hipotesis.",
    }


def distro_enqueue(idea: str, db_path: Optional[Path] = None,
                   platforms: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    packed = distro(idea, platforms=platforms)
    items = []
    for row in packed["drafts"]:
        items.append(queue_add(idea, row["platform"], draft=row["draft"], db_path=db_path))
    packed["queued"] = items
    return packed


def _read_cli_input(path: Optional[str], text: Optional[str]) -> str:
    if text is not None:
        return text
    if path and path != "-":
        raw = Path(path).read_bytes()
        if len(raw) > 1_000_000:
            raise ValueError("input exceeds 1 MiB")
        return raw.decode("utf-8", errors="replace")
    data = sys.stdin.read(1_000_001)
    if len(data) > 1_000_000:
        raise ValueError("input exceeds 1 MiB")
    return data


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="social_ops")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("radar", "distro", "queue", "desk", "cuan", "proof"):
        p = sub.add_parser(name)
        p.add_argument("input", nargs="?", default="-")
        p.add_argument("--text")
        p.add_argument("--json", action="store_true")
        p.add_argument("--db")
        p.add_argument("--platform", default="")
        p.add_argument("--platforms", default="")
        p.add_argument("--keywords", default="")
        p.add_argument("--bar", type=float, default=RADAR_BAR)
        p.add_argument("--aspect", default="9:16", choices=("9:16", "1:1", "16:9"))
        p.add_argument("--caption", default="")
        p.add_argument("--alt-text", default="")
        p.add_argument("--title", default="")
        p.add_argument("--enqueue", action="store_true")
        p.add_argument("--action", default="list")
        p.add_argument("--id", default="")
        p.add_argument("--status", default="")
        p.add_argument("--channel", default="email")
        p.add_argument("--intent", default="unknown")
        p.add_argument("--name", default="")
        p.add_argument("--client", default="")
        p.add_argument("--metrics", default="")
    args = ap.parse_args(argv)
    db = Path(args.db) if args.db else None
    try:
        raw = ""
        if args.cmd in ("radar", "distro", "desk", "proof") or (
                args.cmd == "queue" and args.action == "add") or (
                args.cmd == "cuan" and args.action == "add"):
            raw = _read_cli_input(args.input, args.text)
        if args.cmd == "radar":
            kws = [k.strip() for k in args.keywords.split(",") if k.strip()]
            result: Any = radar(parse_signal_rows(raw), bar=args.bar, keywords=kws)
        elif args.cmd == "distro":
            plats = [p.strip() for p in args.platforms.split(",") if p.strip()] or None
            result = (distro_enqueue(raw, db_path=db, platforms=plats) if args.enqueue
                      else distro(raw, platforms=plats))
        elif args.cmd == "queue":
            if args.action == "add":
                if not args.platform:
                    raise ValueError("--platform required for queue add")
                result = queue_add(raw, args.platform, db_path=db)
            elif args.action == "due":
                result = queue_list(due_only=True, db_path=db)
            elif args.action == "set":
                result = queue_set_status(args.id, args.status, db_path=db)
            else:
                result = queue_list(status=args.status or None, db_path=db)
        elif args.cmd == "desk":
            result = desk_pack(raw, aspect=args.aspect, caption=args.caption,
                               alt_text=args.alt_text, title=args.title)
        elif args.cmd == "cuan":
            if args.action == "add":
                result = cuan_add(args.name or raw, args.channel, intent=args.intent,
                                  notes=raw, db_path=db)
            elif args.action == "draft":
                result = cuan_draft(args.id, db_path=db)
            elif args.action == "advance":
                result = cuan_advance(args.id, db_path=db)
            elif args.action == "close":
                result = cuan_close(args.id, status=args.status or "closed", db_path=db)
            elif args.action == "due":
                result = cuan_due(db_path=db)
            else:
                result = cuan_list(db_path=db)
        else:
            metrics = json.loads(args.metrics) if args.metrics else {}
            if metrics and not isinstance(metrics, dict):
                raise ValueError("--metrics must be a JSON object")
            result = proof_draft(raw, metrics=metrics, client=args.client)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
