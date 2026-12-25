"""Local TrendRadar install probe for doctor. Never imports studio. Never echoes secrets."""
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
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
) -> Dict[str, Any]:
    """Doctor payload: installed/serving booleans and key presence. Never returns secret values."""
    home = trendradar_home(radar_home)
    req_file = home / "requirements.txt"
    git_dir = home / ".git"
    installed = home.is_dir() and (req_file.is_file() or git_dir.exists())
    env_path = home / ".env"
    keys = _parse_env_presence(env_path)
    serving = probe_local_formulas(LOCAL_FORMULAS_URL, fetcher=fetcher)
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
    }
