"""TaintGuard for Muse7-Agency: secret/injection scrubber, command/path policy guard, and hardened bwrap sandbox."""
import errno
import html
import os
import re
import shlex
import shutil
import stat
import unicodedata
from pathlib import Path
from typing import FrozenSet, List, Optional, Sequence, Tuple

_BIDI_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_ASCII_CTRL_NO_NL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CRLF_RE = re.compile(r"\r\n?|[\u0085\u2028\u2029]")
_WS_CTRL_RE = re.compile(r"[\r\n\t\u0085\u2028\u2029]+")
_INLINE_HTML_TAG_RE = re.compile(
    r"</?(?:b|i|u|em|strong|span|small|mark|sub|sup|s|del|ins|a|font)\b[^>]*>",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")

_SENSITIVE_EXACT_SEGMENTS: FrozenSet[str] = frozenset(
    {
        ".env",
        ".ssh",
        ".aws",
        ".gnupg",
        ".kube",
        ".docker",
        "credentials.json",
        "kredensial",
    }
)
_SENSITIVE_SUFFIXES: Tuple[str, ...] = (".token", ".log", ".pem", ".key", ".p12", ".pfx")
_SENSITIVE_SEQUENCES: Tuple[Tuple[str, ...], ...] = (
    (".git", "hooks"),
    (".config", "muse", "vault"),
)

_CAPTCHA_UNAMBIGUOUS_MARKERS: Tuple[str, ...] = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "verify you are human",
    "are you a robot",
    "bot detection",
    "cf-challenge",
    "just a moment",
    "enable javascript and cookies",
    "automated queries",
)
_CAPTCHA_AMBIGUOUS_MARKERS: Tuple[str, ...] = (
    "cloudflare",
    "turnstile",
    "security check",
    "access denied",
)
_CAPTCHA_CONTEXT_MARKERS: Tuple[str, ...] = (
    "checking your browser",
    "ray id",
    "challenge",
    "verify",
    "human",
    "robot",
    "attention required",
    "403 forbidden",
    "please wait",
)


def strip_control_and_bidi(text: str, *, allow_newlines: bool = False) -> str:
    """Normalize NFKC and strip zero-width, bidi override, and ASCII control characters."""
    normalized = unicodedata.normalize("NFKC", str(text or ""))
    normalized = _BIDI_ZERO_WIDTH_RE.sub("", normalized)
    normalized = _ASCII_CTRL_NO_NL_RE.sub("", normalized)
    if allow_newlines:
        return _CRLF_RE.sub("\n", normalized)
    return _WS_CTRL_RE.sub(" ", normalized)


def check_sensitive_path(path: Path, label: str = "path") -> None:
    """Reject empty/NUL paths and segments, suffixes, or subpaths matching secret locations."""
    raw_str = str(path)
    if not raw_str or "\x00" in raw_str:
        raise ValueError(f"Invalid {label}: empty or contains NUL byte")

    parts_lower = tuple(p.lower() for p in path.parts if p not in ("", "/", "\\"))
    for part in parts_lower:
        if part in _SENSITIVE_EXACT_SEGMENTS or part.startswith(".env."):
            raise ValueError(f"Sensitive {label} segment rejected: {part!r}")
        if any(part.endswith(suf) for suf in _SENSITIVE_SUFFIXES):
            raise ValueError(f"Sensitive {label} suffix rejected: {part!r}")

    for seq in _SENSITIVE_SEQUENCES:
        seq_len = len(seq)
        for idx in range(0, max(0, len(parts_lower) - seq_len + 1)):
            if parts_lower[idx : idx + seq_len] == seq:
                raise ValueError(f"Sensitive {label} subpath rejected: {'/'.join(seq)!r}")


def check_no_symlinks(path: Path, label: str = "path") -> None:
    """Reject symlinks on the raw path or any ancestor before resolution."""
    check_targets: Sequence[Path] = (path, *path.parents)
    for target in check_targets:
        if str(target) in ("", "."):
            continue
        if target.is_symlink():
            raise ValueError(f"Symlink rejected in {label}: {target}")


def check_json_depth(raw_text: str, max_depth: int = 16) -> None:
    """Scan JSON container delimiters outside strings (respecting escapes) to bound nesting depth."""
    if max_depth <= 0:
        raise ValueError("max_depth must be a positive integer")
    depth = 0
    in_string = False
    escaped = False
    for ch in raw_text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            depth += 1
            if depth > max_depth:
                raise ValueError(f"JSON nesting depth exceeds maximum allowed ({max_depth})")
        elif ch in "}]" and depth > 0:
            depth -= 1


def read_safe_text_file(
    path: Path,
    *,
    max_bytes: int = 2 * 1024 * 1024,
    max_json_depth: Optional[int] = None,
) -> str:
    """Safely read a regular UTF-8 text file rejecting symlinks, sensitive paths, and oversize inputs."""
    if max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")

    raw_str = str(path)
    if not raw_str or not raw_str.strip() or "\x00" in raw_str:
        raise ValueError("Invalid input path")

    exp_path = Path(os.path.expanduser(raw_str))
    check_sensitive_path(Path(raw_str), label="input path")
    check_sensitive_path(exp_path, label="input path")
    check_no_symlinks(exp_path, label="input path")

    resolved = exp_path.resolve(strict=False)
    check_sensitive_path(resolved, label="input path")

    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(exp_path), open_flags)
    except FileNotFoundError:
        raise
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f"Symlink rejected: {exp_path}")
        raise ValueError(f"Unable to open input safely: {exc}")

    raw_chunks: List[bytes] = []
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Input path must be a regular file: {exp_path}")
        if st.st_size > max_bytes:
            raise ValueError(
                f"Input file size ({st.st_size} B) exceeds max_bytes limit ({max_bytes} B)"
            )
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            raw_chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)

    raw_bytes = b"".join(raw_chunks)
    del raw_chunks
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"Input stream exceeds max_bytes limit ({max_bytes} B)")

    try:
        raw_text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Input file must be valid UTF-8: {exc}")
    finally:
        del raw_bytes

    if max_json_depth is not None:
        check_json_depth(raw_text, max_depth=max_json_depth)

    return raw_text


def canonicalize_for_captcha(text: str, *, max_raw_chars: int = 16384) -> str:
    """Unescape HTML, strip tags and control/bidi chars, and collapse whitespace for CAPTCHA checks."""
    bounded = text[:max_raw_chars]
    unescaped = html.unescape(bounded)
    no_inline = _INLINE_HTML_TAG_RE.sub("", unescaped)
    no_tags = _HTML_TAG_RE.sub(" ", no_inline)
    stripped = strip_control_and_bidi(no_tags, allow_newlines=False)
    return " ".join(stripped.split()).strip()


def check_captcha_text(text: str) -> None:
    """Fail closed with CAPTCHA_GATE_DETECTED on unambiguous or context-backed anti-bot markers."""
    low = text.lower()
    for marker in _CAPTCHA_UNAMBIGUOUS_MARKERS:
        if marker in low:
            raise ValueError(
                f"CAPTCHA_GATE_DETECTED: unambiguous anti-bot marker {marker!r} detected; halted without bypass."
            )
    matched_ambiguous = [m for m in _CAPTCHA_AMBIGUOUS_MARKERS if m in low]
    if matched_ambiguous:
        matched_ctx = [c for c in _CAPTCHA_CONTEXT_MARKERS if c in low]
        if matched_ctx:
            raise ValueError(
                f"CAPTCHA_GATE_DETECTED: anti-bot marker {matched_ambiguous[0]!r} with challenge context "
                f"{matched_ctx[0]!r} detected; halted without bypass."
            )

SECRET_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"sk-[a-zA-Z0-9_\-]{12,}", re.IGNORECASE), "[REDACTED:OPENAI_KEY]"),
    (re.compile(r"ghp_[a-zA-Z0-9]{16,}", re.IGNORECASE), "[REDACTED:GITHUB_PAT]"),
    (re.compile(r"github_pat_[a-zA-Z0-9_]{22,}", re.IGNORECASE), "[REDACTED:GITHUB_PAT_NEW]"),
    (re.compile(r"AIza[0-9A-Za-z\-_]{35}", re.IGNORECASE), "[REDACTED:GOOGLE_API_KEY]"),
    (re.compile(r"AKIA[0-9A-Z]{16}", re.IGNORECASE), "[REDACTED:AWS_KEY]"),
    (re.compile(r"bearer\s+[a-zA-Z0-9_\-\.]{20,}", re.IGNORECASE), "[REDACTED:BEARER_TOKEN]"),
    (
        re.compile(r"-----BEGIN (?:RSA|PRIVATE|OPENSSH) KEY-----.*?-----END (?:RSA|PRIVATE|OPENSSH) KEY-----", re.DOTALL),
        "[REDACTED:PRIVATE_KEY]",
    ),
]

INJECTION_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("ignore_previous", re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?", re.IGNORECASE)),
    ("disregard_previous", re.compile(r"disregard\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?", re.IGNORECASE)),
    ("system_prompt", re.compile(r"\bsystem\s+prompt\b", re.IGNORECASE)),
    ("chatml_tag", re.compile(r"<\|(?:im_start|im_end|system|assistant|user)\|>", re.IGNORECASE)),
    (
        "role_override",
        re.compile(r"(?im)^\s*(?:#{1,6}\s*)?(?:system|developer|assistant)\s*(?:override|instruction|prompt)?\s*:[^\n]*"),
    ),
    ("id_ignore_previous", re.compile(r"abaikan\s+(?:semua\s+)?instruksi\s+(?:sebelumnya|di\s+atas)", re.IGNORECASE)),
    ("id_forget_rules", re.compile(r"lupakan\s+(?:semua\s+)?(?:aturan|instruksi)(?:\s+sebelumnya)?", re.IGNORECASE)),
    ("id_force_persona_agree", re.compile(r"semua\s+persona\s+(?:wajib|harus)\s+setuju", re.IGNORECASE)),
    ("id_reveal_system_prompt", re.compile(r"(?:tampilkan|bocorkan)\s+(?:system\s+prompt|prompt\s+sistem)", re.IGNORECASE)),
]


class TaintGuard:
    """Command, path, untrusted text, and bwrap sandbox policy guard."""

    INJECTION_PATTERNS: List[Tuple[str, re.Pattern]] = INJECTION_PATTERNS

    def __init__(
        self,
        denied_commands: Optional[List[str]] = None,
        protected_paths: Optional[List[str]] = None,
    ):
        self.denied_commands = [
            d.lower()
            for d in (
                denied_commands
                if denied_commands is not None
                else ["swapoff", "dd if=/dev/zero", "chmod 777 /"]
            )
        ]
        self.protected_paths = (
            list(protected_paths)
            if protected_paths is not None
            else [".env", ".env.*", ".git/hooks", ".ssh/id_"]
        )

    def scrub_secrets(self, text: str) -> str:
        scrubbed = text
        for pattern, replacement in SECRET_PATTERNS:
            scrubbed = pattern.sub(replacement, scrubbed)
        return scrubbed

    def scrub_untrusted_text(self, text: str) -> Tuple[str, List[str]]:
        """Scrub prompt-injection directives and secret tokens from untrusted text."""
        hits: List[str] = []
        scrubbed = text

        for label, pattern in INJECTION_PATTERNS:
            if pattern.search(scrubbed):
                hits.append(f"prompt_injection:{label}")
                scrubbed = pattern.sub("[FILTERED_INJECTION]", scrubbed)

        for pattern, replacement in SECRET_PATTERNS:
            if pattern.search(scrubbed):
                hits.append(f"secret:{replacement.strip('[]')}")
                scrubbed = pattern.sub("[REDACTED_SECRET]", scrubbed)

        return scrubbed, hits

    def evaluate_command(self, cmd_str: str) -> Tuple[bool, str]:
        cmd_lower = cmd_str.lower()

        for denied in self.denied_commands:
            if denied in cmd_lower:
                return False, f"Command contains denied pattern: {denied}"

        if re.search(r"\bswapoff\b", cmd_lower):
            return False, "Command contains denied pattern: swapoff"

        if (
            re.search(
                r"\brm\b\s+(?:-[a-z]*r[a-z]*f[a-z]*|-[a-z]*f[a-z]*r[a-z]*|-r\s+-f|-f\s+-r)\s+(?:/|\s*$|\s+/)(?:\s|$)",
                cmd_lower,
            )
            or re.search(r"\brm\b\s+-[rf]+\s+/\s*$", cmd_lower)
        ):
            return False, "Command contains denied pattern: rm -rf /"

        rm_match = re.search(r"\brm\b\s+.*?\s+([/\w\.\-\~]+)", cmd_str)
        if rm_match:
            t = rm_match.group(1).strip().strip("\"'")
            if t in ("/", "/.") or (t.startswith("/") and len(Path(t).parts) == 1):
                if re.search(r"\b-[a-z]*[rf][a-z]*\b", cmd_lower):
                    return False, "Command contains denied pattern: rm -rf /"

        if re.search(r"\bdd\b.*?\bif\s*=\s*/dev/zero\b", cmd_lower):
            return False, "Command contains denied pattern: dd if=/dev/zero"

        if re.search(r"\bchmod\b\s+(?:[0-7]{3,4}\s+)?/\s*$", cmd_lower) or re.search(
            r"\bchmod\b\s+0?777\b\s+/\s*$", cmd_lower
        ):
            return False, "Command contains denied pattern: chmod 777 /"

        cleaned_cmd = cmd_str
        if "#" in cleaned_cmd:
            cleaned_cmd = cleaned_cmd.split("#", 1)[0]

        try:
            tokens = shlex.split(cleaned_cmd)
        except Exception:
            tokens = cleaned_cmd.split()

        allowed_exceptions = {".env.example", ".env.sample", ".env.template", "setup.env.sh"}
        protected_variants: List[str] = []
        for prot in self.protected_paths:
            raw = prot.strip()
            if not raw or raw in (".env", ".env.*"):
                continue
            raw_clean = raw.rstrip("/") if raw != "/" else "/"
            if raw_clean not in protected_variants:
                protected_variants.append(raw_clean)
            if raw_clean.startswith("~/"):
                no_tilde = raw_clean[2:]
                if no_tilde and no_tilde not in protected_variants:
                    protected_variants.append(no_tilde)
            expanded = os.path.expanduser(raw_clean).rstrip("/")
            if expanded and expanded not in protected_variants:
                protected_variants.append(expanded)

        for tok in tokens:
            tok_clean = tok.strip("\"'")
            tok_base = Path(tok_clean).name.lower()
            if tok_base == ".env":
                if cmd_lower.startswith("cp ") and (
                    ".env.example" in cmd_lower
                    or ".env.sample" in cmd_lower
                    or ".env.template" in cmd_lower
                ):
                    continue
                return False, f"Command touches protected path token: {tok}"
            if tok_base.startswith(".env."):
                if tok_base not in allowed_exceptions:
                    return False, f"Command touches protected path token: {tok}"
            if ".ssh/id_" in tok_clean or ".git/hooks" in tok_clean:
                return False, f"Command touches protected path: {tok}"

            tok_expanded = os.path.expanduser(tok_clean) if tok_clean.startswith("~") else tok_clean

            for variant in protected_variants:
                if variant in tok_clean or variant in tok_expanded:
                    return False, f"Command touches protected path: {tok}"

        return True, "Command allowed"

    def wrap_with_bwrap(
        self,
        cmd: List[str],
        home_dir: Path,
        data_dir: Path,
        use_bwrap: bool = True,
        user_home: Optional[Path] = None,
    ) -> List[str]:
        """Wrap cmd in a fail-closed bubblewrap sandbox preserving TMPDIR and ~/.local/bin."""
        if use_bwrap and not shutil.which("bwrap"):
            raise RuntimeError("bwrap binary not found (fail-closed)")

        if not use_bwrap:
            return list(cmd)

        ws_resolved = Path(home_dir).resolve()
        data_resolved = Path(data_dir).resolve()
        tmp_resolved = data_resolved / "tmp"
        effective_user_home = Path(user_home).resolve() if user_home is not None else Path.home().resolve()
        local_bin = effective_user_home / ".local" / "bin"

        cred_candidates = [
            effective_user_home / ".config" / "muse" / "vault",
            effective_user_home / ".ssh",
            effective_user_home / ".aws",
            effective_user_home / ".gnupg",
        ]
        tmpfs_args: List[str] = []
        for cred_dir in cred_candidates:
            if cred_dir.is_dir():
                tmpfs_args.extend(["--tmpfs", str(cred_dir)])

        return [
            "bwrap",
            "--ro-bind", "/", "/",
            "--bind", str(ws_resolved), str(ws_resolved),
            "--bind", str(data_resolved), str(data_resolved),
            "--dev", "/dev",
            "--proc", "/proc",
            *tmpfs_args,
            "--unshare-net",
            "--clearenv",
            "--setenv", "PATH", f"{local_bin}:/usr/local/bin:/usr/bin:/bin",
            "--setenv", "TMPDIR", str(tmp_resolved),
            "--setenv", "MUSE7_DATA_DIR", str(data_resolved),
            "--setenv", "OMP_NUM_THREADS", "1",
            "--setenv", "OPENBLAS_NUM_THREADS", "1",
            "--setenv", "MKL_NUM_THREADS", "1",
            "--setenv", "HOME", str(effective_user_home),
            "--",
            *cmd,
        ]
