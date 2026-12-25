"""Local TrendRadar install probe for doctor. Never imports studio. Never echoes secrets."""
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set, Tuple
from urllib.parse import urlparse

LOCAL_FORMULAS_URL = "http://127.0.0.1:8000/data/formulas.json"
HOSTED_FORMULAS_URL = "https://trend-radar-8cc6.apps.grok.bot/data/formulas.json"
ENV_KEY_NAMES: Tuple[str, ...] = (
    "YOUTUBE_API_KEY",
    "APIFY_TOKEN",
    "KEENABLE_API_KEY",
    "TREND_RADAR_ADMIN_TOKEN",
    "APIFY_ENABLED",
)
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
_USER_AGENT = "Muse7-TrendRadar/1.0"
_PROBE_TIMEOUT_S = 2.0
_PROBE_BYTES = 64
BEDAH_FLAG_NAME = "trend_bedah_ready.json"
BEDAH_TESSERACT_LANGS: Tuple[str, ...] = ("jpn", "kor", "ind")
_VIDEO_SUFFIXES = frozenset({".mp4", ".webm", ".mkv", ".mov"})


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "Redirects are disabled for TrendRadar probe",
            headers,
            fp,
        )


def trendradar_home(radar_home: Optional[Path] = None) -> Path:
    if radar_home is not None:
        return Path(radar_home)
    env = str(os.environ.get("TREND_RADAR_HOME") or "").strip()
    if env:
        return Path(env)
    return Path.home() / "TrendRadar"


def trend_library_root(library_root: Optional[Path] = None) -> Path:
    if library_root is not None:
        return Path(library_root)
    env = str(os.environ.get("TREND_LIBRARY_DIR") or "").strip()
    if env:
        return Path(env)
    return Path.home() / "trend-library"


def bedah_flag_path(data_dir: Optional[Path] = None) -> Path:
    if data_dir is not None:
        return Path(data_dir) / BEDAH_FLAG_NAME
    env = str(os.environ.get("MUSE7_DATA_DIR") or "").strip()
    root = Path(env) if env else Path.home() / ".muse7"
    return root / BEDAH_FLAG_NAME


def _parse_env_presence(env_path: Path) -> Dict[str, bool]:
    present = {name: False for name in ENV_KEY_NAMES}
    if not env_path.is_file():
        return present
    try:
        raw = env_path.read_text(encoding="utf-8")
    except OSError:
        return present
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        if key not in present:
            continue
        val = value.strip().strip("'").strip('"')
        present[key] = bool(val)
    return present


def _tesseract_lang_set(tesseract_bin: str) -> Set[str]:
    try:
        proc = subprocess.run(
            [tesseract_bin, "--list-langs"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return set()
    blob = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    langs: Set[str] = set()
    for line in blob.splitlines():
        token = line.strip()
        if not token or token.lower().startswith("list of"):
            continue
        langs.add(token.split()[0])
    return langs


def probe_bedah_deps(
    radar_home: Optional[Path] = None,
    which: Optional[Callable[[str], Optional[str]]] = None,
    tesseract_langs: Optional[Callable[[str], Set[str]]] = None,
) -> Dict[str, bool]:
    """Boolean-only bedah toolchain presence. Never returns package output."""
    which_fn = which if which is not None else shutil.which
    home = trendradar_home(radar_home)
    ffmpeg = bool(which_fn("ffmpeg"))
    tess_bin = which_fn("tesseract")
    tess = bool(tess_bin)
    langs: Set[str] = set()
    if tess and tess_bin:
        lang_fn = tesseract_langs if tesseract_langs is not None else _tesseract_lang_set
        langs = lang_fn(str(tess_bin))
    deps = {
        "ffmpeg": ffmpeg,
        "tesseract": tess,
        "tesseract_jpn": "jpn" in langs,
        "tesseract_kor": "kor" in langs,
        "tesseract_ind": "ind" in langs,
        "requirements_bedah": (home / "requirements-bedah.txt").is_file(),
    }
    deps["ready"] = all(deps.values())
    return deps


def last_bedah_date(
    data_dir: Optional[Path] = None,
    library_root: Optional[Path] = None,
) -> Optional[str]:
    """YYYY-MM-DD from the Muse flag, else newest library report.json mtime."""
    flag = bedah_flag_path(data_dir)
    if flag.is_file():
        try:
            payload = json.loads(flag.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = None
        if isinstance(payload, dict):
            stamped = str(payload.get("last_bedah_date") or "").strip()
            if len(stamped) >= 10 and stamped[4] == "-" and stamped[7] == "-":
                return stamped[:10]
    root = trend_library_root(library_root)
    newest: Optional[float] = None
    if root.is_dir():
        for report in root.glob("*/bedah/report.json"):
            if report.is_symlink() or not report.is_file():
                continue
            try:
                mtime = report.stat().st_mtime
            except OSError:
                continue
            if newest is None or mtime > newest:
                newest = mtime
    if newest is None:
        return None
    return datetime.fromtimestamp(newest, tz=timezone.utc).strftime("%Y-%m-%d")


def prune_old_library_mp4s(library_root: Path, keep: Path) -> int:
    """Delete video files under library_root except those inside keep. Returns count removed."""
    root = Path(library_root)
    keep_resolved = Path(keep).resolve()
    if not root.is_dir():
        return 0
    removed = 0
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if path.suffix.lower() not in _VIDEO_SUFFIXES:
            continue
        try:
            path.resolve().relative_to(keep_resolved)
            continue
        except ValueError:
            pass
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def write_bedah_flag(
    data_dir: Path,
    library_dir: Path,
    status: str = "READY",
    pruned: int = 0,
) -> Path:
    """Flag Muse that monthly bedah finished. No LLM. No secrets."""
    flag = bedah_flag_path(data_dir)
    flag.parent.mkdir(parents=True, exist_ok=True)
    report = Path(library_dir) / "bedah" / "report.json"
    now = datetime.now(timezone.utc)
    clean_status = "READY" if str(status).strip().upper() == "READY" else "ERROR"
    payload = {
        "status": clean_status,
        "needs_muse": clean_status == "READY",
        "library": str(Path(library_dir)),
        "report": str(report) if report.is_file() else "",
        "pruned_mp4s": int(pruned),
        "finished_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last_bedah_date": now.strftime("%Y-%m-%d"),
    }
    flag.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(flag, 0o600)
    except OSError:
        pass
    return flag


def finish_monthly_bedah(
    library_dir: Path,
    data_dir: Optional[Path] = None,
    library_root: Optional[Path] = None,
    prune: bool = True,
    status: str = "READY",
) -> Dict[str, Any]:
    """Disk-guard old mp4s and write the Muse-ready flag. Called from cron, not an LLM."""
    lib = Path(library_dir)
    root = trend_library_root(library_root if library_root is not None else lib.parent)
    data = Path(data_dir) if data_dir is not None else bedah_flag_path().parent
    pruned = prune_old_library_mp4s(root, lib) if prune and str(status).strip().upper() == "READY" else 0
    flag = write_bedah_flag(data, lib, status=status, pruned=pruned)
    return {"flag": str(flag), "pruned_mp4s": pruned, "library": str(lib)}


def probe_local_formulas(
    url: str = LOCAL_FORMULAS_URL,
    fetcher: Optional[Callable[[str], bytes]] = None,
) -> bool:
    """True when local formulas.json answers without following redirects."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "http" or host not in _LOCAL_HOSTS:
        return False
    if parsed.port not in (None, 80, 8000):
        return False
    try:
        if fetcher is not None:
            raw = fetcher(url)
            return isinstance(raw, (bytes, bytearray)) and len(raw) > 0
        opener = urllib.request.build_opener(_NoRedirectHandler)
        req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        with opener.open(req, timeout=_PROBE_TIMEOUT_S) as resp:
            chunk = resp.read(_PROBE_BYTES)
            return bool(chunk)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return False


def probe_trendradar(
    radar_home: Optional[Path] = None,
    fetcher: Optional[Callable[[str], bytes]] = None,
    data_dir: Optional[Path] = None,
    library_root: Optional[Path] = None,
    which: Optional[Callable[[str], Optional[str]]] = None,
    tesseract_langs: Optional[Callable[[str], Set[str]]] = None,
) -> Dict[str, Any]:
    """Doctor payload: installed/serving booleans and key presence. Never returns secret values."""
    home = trendradar_home(radar_home)
    req_file = home / "requirements.txt"
    git_dir = home / ".git"
    installed = home.is_dir() and (req_file.is_file() or git_dir.exists())
    env_path = home / ".env"
    keys = _parse_env_presence(env_path)
    serving = probe_local_formulas(LOCAL_FORMULAS_URL, fetcher=fetcher)
    bedah_deps = probe_bedah_deps(radar_home=home, which=which, tesseract_langs=tesseract_langs)
    bedah_date = last_bedah_date(data_dir=data_dir, library_root=library_root)
    if not installed:
        status = "SKIP"
    elif serving:
        status = "OK"
    else:
        status = "WARN"
    return {
        "status": status,
        "installed": installed,
        "serving": serving,
        "home": str(home),
        "formulas_url_local": LOCAL_FORMULAS_URL,
        "formulas_url_hosted": HOSTED_FORMULAS_URL,
        "keys": keys,
        "bedah": {
            "ready": bool(bedah_deps.get("ready")),
            "deps": {k: bool(v) for k, v in bedah_deps.items() if k != "ready"},
            "last_bedah_date": bedah_date,
        },
    }
