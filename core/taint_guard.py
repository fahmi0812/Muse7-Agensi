"""TaintGuard for Muse7-Agency: secret/injection scrubber, command/path policy guard, and hardened bwrap sandbox."""
import os
import re
import shlex
import shutil
import unicodedata
from pathlib import Path
from typing import List, Optional, Tuple

_BIDI_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_ASCII_CTRL_NO_NL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CRLF_RE = re.compile(r"\r\n?|[\u0085\u2028\u2029]")
_WS_CTRL_RE = re.compile(r"[\r\n\t\u0085\u2028\u2029]+")


def strip_control_and_bidi(text: str, *, allow_newlines: bool = False) -> str:
    """Normalize NFKC and strip zero-width, bidi override, and ASCII control characters."""
    normalized = unicodedata.normalize("NFKC", str(text or ""))
    normalized = _BIDI_ZERO_WIDTH_RE.sub("", normalized)
    normalized = _ASCII_CTRL_NO_NL_RE.sub("", normalized)
    if allow_newlines:
        return _CRLF_RE.sub("\n", normalized)
    return _WS_CTRL_RE.sub(" ", normalized)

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
]


class TaintGuard:
    """Command, path, untrusted text, and bwrap sandbox policy guard."""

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
