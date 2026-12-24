"""Muse7 Social Agent: offline multi-platform social drafting checks.

Clean-room adaptation inspired by Jakeschincariol/instagram-agent-skill
(MIT, Copyright (c) 2026 Jake Schincariol): hook scoring, beat timing,
caption linting, humanizer heuristics, and per-account outlier ranking,
generalized from Instagram-only to all social platforms. No upstream
sample copy is included. Stdlib only, no network, read-only input,
stdout-only output. Scores are heuristics, never a virality guarantee.
Platform limits below are advisory defaults that go stale: verify the
current platform/connector rules before publishing.
"""
import argparse
import csv
import io
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

MAX_INPUT_BYTES = 1_000_000

# Advisory defaults only (volatile). preview = chars visible before cut.
PLATFORMS: Dict[str, Dict[str, Any]] = {
    "instagram": {"label": "Instagram", "limit": 2200, "preview": 125, "hashtags": 5},
    "tiktok": {"label": "TikTok", "limit": 2200, "preview": 100, "hashtags": 5},
    "youtube": {"label": "YouTube", "limit": 5000, "preview": 100, "hashtags": 15},
    "x": {"label": "X", "limit": 280, "preview": 280, "hashtags": 2},
    "threads": {"label": "Threads", "limit": 500, "preview": 500, "hashtags": 1},
    "linkedin": {"label": "LinkedIn", "limit": 3000, "preview": 140, "hashtags": 5},
    "facebook": {"label": "Facebook", "limit": 5000, "preview": 250, "hashtags": 5},
}
ALIASES = {
    "ig": "instagram", "yt": "youtube", "twitter": "x", "fb": "facebook",
    "li": "linkedin", "shorts": "youtube", "youtube_shorts": "youtube",
    "ytshorts": "youtube",
}

WORD_RE = re.compile(r"[A-Za-z0-9À-ÿ$%'’\-]+")
NUMBER_RE = re.compile(r"\d[\d.,]*")
SPOKEN_NUMBERS = {
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
    "nine", "ten", "hundred", "thousand", "million", "nol", "satu", "dua",
    "tiga", "empat", "lima", "enam", "tujuh", "delapan", "sembilan",
    "sepuluh", "seratus", "seribu", "sejuta", "ratus", "ribu", "juta",
}
STAKES = {
    "stop", "never", "mistake", "wrong", "lose", "lost", "fail", "secret",
    "before", "until", "cost", "risk", "jangan", "berhenti", "salah",
    "gagal", "hilang", "rugi", "rahasia", "sebelum", "sampai", "risiko",
    "bahaya", "menyesal", "terlambat", "percuma", "buang",
}
ADDRESS = {"you", "your", "kamu", "anda", "kalian", "kau", "mu"}
WEAK_OPENERS = (
    "hey guys", "hi guys", "hello everyone", "welcome back", "in this video",
    "today i", "halo guys", "hai guys", "halo semuanya", "di video ini",
    "hari ini aku", "hari ini saya", "selamat datang",
)
DEALBREAKERS = (
    "stop scrolling", "jangan scroll", "jangan di-skip", "follow for more",
    "follow buat", "like and subscribe", "jangan lupa subscribe",
)
FILLER_TAGS = {"#viral", "#fyp", "#foryou", "#foryoupage", "#explore",
               "#explorepage", "#trending", "#xyzbca"}
ASKS = (
    "comment", "komentar", "save", "simpan", "share", "bagikan", "follow",
    "ikuti", "subscribe", "klik", "click", "link di bio", "link in bio",
    "dm ", "kirim", "send", "jawab", "reply", "balas",
)
INVISIBLE = dict.fromkeys(
    [0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x00AD, 0x180E], None)
SLOP = {
    "delve into": "bahas", "in today's fast-paced world": "sekarang",
    "game-changer": "perubahan besar", "game changer": "perubahan besar",
    "seamless": "mulus", "robust": "kuat", "leverage": "pakai",
    "utilize": "pakai", "furthermore": "selain itu", "moreover": "selain itu",
    "di era digital ini": "sekarang", "tidak dapat dipungkiri": "memang",
    "perlu diingat bahwa": "ingat", "pada dasarnya": "",
    "sangat penting untuk": "penting untuk", "dalam rangka": "untuk",
    "melakukan pembelian": "membeli", "memberikan dampak": "berdampak",
    "it's important to note": "", "it is important to note": "",
    "i hope this helps": "", "let me know if": "",
    "semoga membantu": "", "jangan ragu untuk": "",
    "in conclusion": "", "kesimpulannya": "",
    "delve": "bahas", "landscape": "bidang", "robust solution": "solusi kuat",
}
URL_RE = re.compile(r"https?://\S+|www\.\S+|\S+@\S+\.\S+")


def words(text: str) -> List[str]:
    return WORD_RE.findall(text.lower())


def clamp(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 1)


def concrete_count(text: str) -> int:
    toks = words(text)
    count = len(NUMBER_RE.findall(text))
    count += sum(1 for t in toks if t in SPOKEN_NUMBERS)
    count += len(re.findall(r"(?<!^)\b[A-Z][a-z]{2,}\b", text))
    return count


def hookscore_one(text: str) -> Dict[str, Any]:
    toks = words(text)
    lower = " " + text.lower().strip() + " "
    n = len(toks)
    length = 100.0 if 5 <= n <= 14 else 70.0 if 3 <= n <= 18 else 35.0
    spec = clamp(30 + 35 * concrete_count(text)) if concrete_count(text) else 15.0
    stakes = clamp(35 + 30 * sum(1 for t in toks if t in STAKES))
    first = " ".join(toks[:5])
    front = 90.0 if concrete_count(first) or any(t in STAKES for t in toks[:5]) else 45.0
    address = 90.0 if any(t in ADDRESS for t in toks) else 40.0
    flags: List[str] = []
    if any(lower.strip().startswith(o) for o in WEAK_OPENERS):
        flags.append("weak_opener")
        front = min(front, 20.0)
    if any(d in lower for d in DEALBREAKERS):
        flags.append("dealbreaker_ask")
        stakes = min(stakes, 30.0)
    checks = {"length": length, "specificity": spec, "stakes": stakes,
              "frontload": front, "address": address}
    score = clamp(sum(checks.values()) / len(checks))
    verdict = "STRONG" if score >= 75 else "OK" if score >= 55 else "WEAK"
    weakest = min(checks, key=lambda k: checks[k])
    return {"hook": text, "score": score, "verdict": verdict,
            "checks": checks, "weakest": weakest, "flags": flags,
            "note": "Heuristik penyaring hook lemah, bukan jaminan viral."}


def hookscore(texts: List[str]) -> List[Dict[str, Any]]:
    return sorted((hookscore_one(t) for t in texts if t.strip()),
                  key=lambda r: r["score"], reverse=True)


def beats(script: str, wpm: float = 150.0,
          target: Optional[float] = None) -> Dict[str, Any]:
    if wpm <= 0:
        raise ValueError("wpm must be positive")
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+", script) if p.strip()]
    rows: List[Dict[str, Any]] = []
    clock = 0.0
    abstract_run = 0
    flags: List[str] = []
    for i, part in enumerate(parts):
        dur = len(words(part)) / wpm * 60.0
        rows.append({"index": i + 1, "start": round(clock, 1),
                     "seconds": round(dur, 1), "text": part})
        clock += dur
        if i == 0 and dur > 3.0:
            flags.append("hook_over_3s")
        if dur > 4.0:
            flags.append("beat_over_4s:%d" % (i + 1))
        abstract_run = abstract_run + 1 if concrete_count(part) == 0 else 0
        if abstract_run >= 3:
            flags.append("abstract_run_3plus")
    if len(parts) >= 2:
        stop = {"yang", "dan", "the", "a", "ini", "itu", "aku", "kamu"}
        first = set(words(parts[0])) - stop
        last = set(words(parts[-1])) - stop
        if not (first & last):
            flags.append("no_loop_back")
    if target and clock > target:
        flags.append("over_target")
    return {"beats": rows, "total_seconds": round(clock, 1), "wpm": wpm,
            "target": target, "flags": sorted(set(flags))}


def caption_lint(text: str, platform: str = "instagram",
                 keywords: Optional[List[str]] = None) -> Dict[str, Any]:
    key = ALIASES.get(platform.lower(), platform.lower())
    if key not in PLATFORMS:
        raise ValueError("unknown platform: %s" % platform)
    cfg = PLATFORMS[key]
    tags = re.findall(r"(?:^|\s)(#[\w]+)", text)
    lower = text.lower()
    checks: List[Dict[str, str]] = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"check": name, "status": status, "detail": detail})

    add("length", "PASS" if len(text) <= cfg["limit"] else "FAIL",
        "%d/%d karakter (advisory, cek aturan terkini)" % (len(text), cfg["limit"]))
    preview = text[:cfg["preview"]]
    add("preview", "PASS" if len(text) <= cfg["preview"] or concrete_count(preview)
        else "WARN", "terlihat sebelum potong: %r" % preview)
    add("hashtags", "PASS" if len(tags) <= cfg["hashtags"] else "WARN",
        "%d tagar, soft cap advisory %d" % (len(tags), cfg["hashtags"]))
    filler = [t for t in tags if t.lower() in FILLER_TAGS]
    if filler:
        add("filler_tags", "WARN", "tagar generik: %s" % " ".join(filler))
    asks = [a for a in ASKS if a in lower]
    add("single_ask", "PASS" if len(asks) <= 1 else "WARN",
        "ajakan terdeteksi: %s" % (", ".join(sorted(set(asks))) or "-"))
    for kw in keywords or []:
        add("keyword:%s" % kw, "PASS" if kw.lower() in lower else "WARN",
            "kata kunci pencarian %s" % ("ada" if kw.lower() in lower else "belum ada"))
    return {"platform": key, "label": cfg["label"], "checks": checks,
            "preview": preview,
            "note": "Batas platform berubah; verifikasi aturan/connector terkini."}


def humanize(text: str) -> Dict[str, Any]:
    found: List[str] = []
    notes: List[str] = []

    def protect(m: "re.Match[str]") -> str:
        found.append(m.group(0))
        return "\x00%d\x00" % (len(found) - 1)

    facts_before = NUMBER_RE.findall(text)
    out = URL_RE.sub(protect, text)
    before = out
    out = out.translate(INVISIBLE)
    invisible = len(before) - len(out)
    if invisible:
        notes.append("hapus %d karakter tak terlihat" % invisible)
    typo = {"—": ", ", "–": "-", "“": '"', "”": '"', "‘": "'", "’": "'",
            "…": "...", "\u00a0": " "}
    typo_count = sum(out.count(k) for k in typo)
    for k, v in typo.items():
        out = out.replace(k, v)
    if typo_count:
        notes.append("rapikan %d tanda tipografi" % typo_count)
    replaced: List[str] = []
    for phrase, repl in SLOP.items():
        pattern = re.compile(re.escape(phrase), re.IGNORECASE)
        if pattern.search(out):
            replaced.append(phrase)
            out = pattern.sub(repl, out)
            notes.append("ganti %r -> %r" % (phrase, repl or "(hapus)"))
    flagged: List[str] = []
    for label, pattern in (
        ("not_just", re.compile(
            r"\b(?:not just|not only|tidak hanya|bukan cuma|bukan hanya)\b",
            re.IGNORECASE)),
        ("vague_attr", re.compile(
            r"\b(?:experts believe|studies show|para ahli percaya)\b",
            re.IGNORECASE)),
    ):
        if pattern.search(out):
            flagged.append(label)
            notes.append("tandai %s; tulis ulang manual tanpa mengubah fakta" % label)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r" ,", ",", out)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    for i, url in enumerate(found):
        out = out.replace("\x00%d\x00" % i, url)
    facts_after = NUMBER_RE.findall(out)
    if facts_before != facts_after:
        missing = [n for n in facts_before if n not in facts_after]
        if missing:
            notes.append("angka sumber hilang dicegah: %s" % ", ".join(missing[:6]))
            out = text.translate(INVISIBLE)
            notes.append("kembali ke teks sumber setelah gagal jaga angka")
    unslop_ids: List[str] = []
    try:
        from tools.unslop import scan_unslop_summary
        summary = scan_unslop_summary(out, severity="WARN")
        unslop_ids = list(summary.get("rule_ids") or [])
        if unslop_ids:
            notes.append("unslop sisa: %s" % ", ".join(unslop_ids[:8]))
    except Exception:
        unslop_ids = []
    return {"text": out, "invisible_removed": invisible,
            "typographic_fixed": typo_count, "phrases_replaced": replaced,
            "flagged": flagged, "change_notes": notes[:12],
            "unslop_rule_ids": unslop_ids,
            "facts_preserved": facts_before == NUMBER_RE.findall(out)}


def detect(text: str) -> Dict[str, Any]:
    sents = [s for s in re.split(r"[.!?\n]+", text) if s.strip()]
    lens = [len(words(s)) for s in sents] or [0]
    burst = clamp(statistics.pstdev(lens) * 14) if len(lens) > 1 else 30.0
    spec = clamp(25 + 18 * concrete_count(text))
    lower = text.lower()
    slop_hits = sum(lower.count(p) for p in SLOP)
    slop = clamp(100 - 22 * slop_hits)
    finger_hits = sum(text.count(chr(c)) for c in INVISIBLE)
    finger_hits += sum(text.count(c) for c in "—–“”‘’…")
    fingerprint = clamp(100 - 18 * finger_hits)
    toks = words(text)
    voice = clamp(45 + 12 * sum(1 for t in toks if t in ADDRESS)
                  + (15 if re.search(r"\b\w+'(?:s|t|re|ve|ll|d|m)\b", lower) else 0))
    unslop_hits = 0
    try:
        from tools.unslop import scan_unslop
        unslop_hits = len(scan_unslop(text, severity="WARN"))
    except Exception:
        unslop_hits = 0
    unslop = clamp(100 - 12 * unslop_hits)
    checks = {"burstiness": burst, "specificity": spec, "slop": slop,
              "fingerprint": fingerprint, "voice": voice, "unslop": unslop}
    score = clamp(sum(checks.values()) / len(checks))
    return {"score": score, "checks": checks, "unslop_hits": unslop_hits,
            "verdict": "PASS" if score >= 65 else "FLAGGED",
            "note": "Heuristik lokal ID+EN, bukan detektor AI resmi."}


def swipe(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_account: Dict[str, List[float]] = {}
    clean: List[Dict[str, Any]] = []
    for row in rows:
        try:
            views = float(str(row.get("views", "")).replace(",", ""))
        except ValueError:
            continue
        account = str(row.get("account", "?")).strip() or "?"
        item = {"account": account, "views": views,
                "platform": str(row.get("platform", "")).strip(),
                "hook": str(row.get("hook") or row.get("title") or "").strip()}
        clean.append(item)
        by_account.setdefault(account, []).append(views)
    medians = {a: statistics.median(v) for a, v in by_account.items()}
    for item in clean:
        med = medians[item["account"]]
        item["median"] = med
        item["ratio"] = round(item["views"] / med, 2) if med else 0.0
        item["samples"] = len(by_account[item["account"]])
    ranked = sorted(clean, key=lambda r: r["ratio"], reverse=True)
    third = max(1, len(ranked) // 3) if ranked else 0

    def profile(group: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not group:
            return {}
        return {
            "avg_hook_words": round(statistics.mean(
                len(words(g["hook"])) for g in group), 1),
            "concrete_pct": round(100 * sum(
                1 for g in group if concrete_count(g["hook"])) / len(group)),
            "question_pct": round(100 * sum(
                1 for g in group if "?" in g["hook"]) / len(group)),
        }

    return {"ranked": ranked, "top_third": profile(ranked[:third]),
            "bottom_third": profile(ranked[-third:]) if ranked else {},
            "note": "Rasio terhadap median akun sendiri; sampel kecil = lemah."}


def read_input(path: Optional[str], text: Optional[str]) -> str:
    if text is not None:
        data = text
    elif path and path != "-":
        raw = Path(path).read_bytes()
        if len(raw) > MAX_INPUT_BYTES:
            raise ValueError("input exceeds 1 MiB")
        data = raw.decode("utf-8", errors="replace")
    else:
        data = sys.stdin.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise ValueError("input exceeds 1 MiB")
    return data


def parse_rows(raw: str) -> List[Dict[str, Any]]:
    sample = raw[:2048]
    delim = "\t" if "\t" in sample.splitlines()[0] else ","
    return list(csv.DictReader(io.StringIO(raw), delimiter=delim))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="social_agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("hookscore", "beats", "caption", "humanize", "detect", "swipe"):
        p = sub.add_parser(name)
        p.add_argument("input", nargs="?", default="-")
        p.add_argument("--text")
        p.add_argument("--json", action="store_true")
        if name == "beats":
            p.add_argument("--wpm", type=float, default=150.0)
            p.add_argument("--target", type=float)
        if name == "caption":
            p.add_argument("--platform", default="instagram",
                           choices=sorted(PLATFORMS) + sorted(ALIASES))
            p.add_argument("--keywords", default="")
    args = ap.parse_args(argv)
    try:
        raw = read_input(args.input, args.text)
        if args.cmd == "hookscore":
            result: Any = hookscore(raw.splitlines())
        elif args.cmd == "beats":
            result = beats(raw, wpm=args.wpm, target=args.target)
        elif args.cmd == "caption":
            kws = [k.strip() for k in args.keywords.split(",") if k.strip()]
            result = caption_lint(raw.strip(), args.platform, kws)
        elif args.cmd == "humanize":
            result = humanize(raw)
        elif args.cmd == "detect":
            result = detect(raw)
        else:
            result = swipe(parse_rows(raw))
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if args.json or args.cmd != "humanize":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(result["text"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
