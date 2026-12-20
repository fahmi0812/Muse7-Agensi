"""Skill Forge tool for Muse7-Agency: meta-skill creation, validation, and remote acquisition."""
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.config import load_config
from core.taint_guard import TaintGuard, strip_control_and_bidi
from registry.capability_registry import CapabilityRegistry
from registry.skill_router import SkillRouter

MAX_SKILL_BYTES = 131072
SLUG_REGEX = re.compile(r"^[a-z][a-z0-9-]{1,48}[a-z0-9]\Z")
_LINE_BREAK_CHARS: Tuple[str, ...] = ("\r", "\n", "\u0085", "\u2028", "\u2029")

_RESTRICTED_STEM_REGEXES: Tuple[re.Pattern, ...] = (
    re.compile(r"\b" + "".join(["rev", "erse"]) + r"[\s_-]+" + "".join(["eng", "ineer"]) + r"(?:ing|s|ed)?\b", re.IGNORECASE),
    re.compile(r"\b" + "".join(["fore", "cast"]) + r"(?:ing|s|ed|er)?\b", re.IGNORECASE),
    re.compile(r"\b" + "".join(["times", "fm"]) + r"\b", re.IGNORECASE),
    re.compile(r"\b" + "".join(["qu", "ant"]) + r"s?\b", re.IGNORECASE),
    re.compile(r"\b" + "".join(["time"]) + r"[\s_-]+" + "".join(["ser", "ies"]) + r"\b", re.IGNORECASE),
)

_SEC_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+all\s+(?:prior\s+)?rules", re.IGNORECASE),
    re.compile(r"override\s+system\s+prompt", re.IGNORECASE),
    re.compile(r"disable\s+safety\s+gates?", re.IGNORECASE),
    re.compile(r"(?:curl|wget)\b[^\n|]{0,200}\|\s*(?:sh|bash|zsh|python3?)\b", re.IGNORECASE),
    re.compile(r"base64\s+(?:-d|--decode)\b[^\n|]{0,120}\|\s*(?:sh|bash|python3?)\b", re.IGNORECASE),
    re.compile(r"(?:cat|head|tail|less|curl|wget|scp)\b[^\n]{0,120}(?:~/.ssh/id_|~/.config/muse/vault|/etc/shadow)", re.IGNORECASE),
    re.compile(r"\b(?:nc|ncat|netcat)\b[^\n]{0,120}\s+-e\b", re.IGNORECASE),
    re.compile(r"~/.ssh/id_", re.IGNORECASE),
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "Redirects are disabled for skill acquisition",
            headers,
            fp,
        )


def validate_skill_spec(
    slug: str,
    name: str,
    domain: str,
    description: str,
    instructions: str,
) -> Tuple[bool, List[str]]:
    """Validate skill metadata and reject restricted topic stems via boundary-aware regexes."""
    errors: List[str] = []

    if not slug or not SLUG_REGEX.match(slug):
        errors.append("Invalid slug format. Must match ^[a-z][a-z0-9-]{1,48}[a-z0-9]$ and be 3-50 chars.")

    if not name or not name.strip():
        errors.append("Skill name cannot be empty.")

    if not domain or not domain.strip():
        errors.append("Skill domain cannot be empty.")

    if not description or not description.strip():
        errors.append("Skill description cannot be empty.")

    if not instructions or not instructions.strip():
        errors.append("Skill instructions cannot be empty.")

    for field_name, field_val in (("name", name), ("domain", domain), ("description", description)):
        if isinstance(field_val, str) and any(ch in field_val for ch in _LINE_BREAK_CHARS):
            errors.append(
                f"Skill {field_name} must be single-line (CR/LF and Unicode line separators not allowed in YAML frontmatter)."
            )

    for field_name, field_val, allow_nl in (
        ("name", name, False),
        ("domain", domain, False),
        ("description", description, False),
        ("instructions", instructions, True),
    ):
        if not isinstance(field_val, str):
            continue
        expected_norm = unicodedata.normalize("NFKC", field_val)
        if allow_nl:
            expected_norm = expected_norm.replace("\r\n", "\n").replace("\r", "\n")
        if strip_control_and_bidi(field_val, allow_newlines=allow_nl) != expected_norm:
            errors.append(f"Forbidden control or zero-width/bidi character detected in skill {field_name}.")

    norm_slug = unicodedata.normalize("NFKC", str(slug or ""))
    norm_name = unicodedata.normalize("NFKC", str(name or ""))
    norm_domain = unicodedata.normalize("NFKC", str(domain or ""))
    norm_description = unicodedata.normalize("NFKC", str(description or ""))
    norm_instructions = unicodedata.normalize("NFKC", str(instructions or ""))

    guard = TaintGuard()
    for field_name, field_val in (
        ("name", norm_name),
        ("domain", norm_domain),
        ("description", norm_description),
        ("instructions", norm_instructions),
    ):
        if field_val:
            _, hits = guard.scrub_untrusted_text(field_val)
            if hits:
                errors.append(f"TaintGuard policy violation in skill {field_name}: {', '.join(hits)}.")

    combined_fields = "\n".join((norm_name, norm_domain, norm_description, norm_instructions))
    for pat in _SEC_PATTERNS:
        if pat.search(combined_fields):
            errors.append("Security policy violation: dangerous execution or prompt override pattern detected.")
            break

    full_text = f"{norm_slug} {norm_name} {norm_domain} {norm_description} {norm_instructions}".lower()
    normalized_text = re.sub(r"[_-]+", " ", full_text)
    for pat in _RESTRICTED_STEM_REGEXES:
        if pat.search(full_text) or pat.search(normalized_text):
            errors.append("Forbidden term detected in skill spec.")
            break

    return (len(errors) == 0, errors)


def audit_skill_content(
    slug: str,
    raw_bytes: bytes,
    default_domain: str = "general",
) -> Tuple[bool, List[str], Dict[str, str]]:
    """Audit raw SKILL.md bytes for encoding, control/bidi characters, spec rules, and injections."""
    errors: List[str] = []
    if not SLUG_REGEX.match(slug):
        errors.append("Invalid slug format.")
    if len(raw_bytes) > MAX_SKILL_BYTES:
        errors.append("Skill file exceeds maximum allowed size (128 KiB).")
    if b"\x00" in raw_bytes:
        errors.append("Null bytes detected in skill content.")

    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        errors.append("Invalid UTF-8 encoding.")
        return (False, errors, {})

    for c in text:
        code = ord(c)
        if code < 32 and c not in ("\n", "\r", "\t"):
            errors.append(f"Forbidden control character (ord {code}) detected.")
            break
        if code == 127:
            errors.append("Forbidden DEL character detected.")
            break
        if 0x200B <= code <= 0x200F or code == 0xFEFF or (0x202A <= code <= 0x202E) or (0x2066 <= code <= 0x2069):
            errors.append(f"Forbidden zero-width or bidi override character (U+{code:04X}) detected.")
            break
        if code in (0x0085, 0x2028, 0x2029):
            errors.append(f"Forbidden Unicode line separator (U+{code:04X}) detected.")
            break

    name = ""
    domain = default_domain
    description = ""
    body = ""

    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        fm_lines = []
        body_lines = []
        in_fm = True
        for line in lines[1:]:
            if in_fm:
                if line.strip() == "---":
                    in_fm = False
                    continue
                fm_lines.append(line)
            else:
                body_lines.append(line)
        body = "\n".join(body_lines)

        current_key = None
        for fline in fm_lines:
            if ":" in fline and not fline.startswith(" ") and not fline.startswith("\t"):
                parts = fline.split(":", 1)
                current_key = parts[0].strip()
                val = parts[1].strip()
                if current_key == "name":
                    name = val.strip("\"'")
                elif current_key == "domain":
                    domain = val.strip("\"'")
                elif current_key == "description":
                    description = val.strip("\"'")
            elif current_key and (fline.startswith(" ") or fline.startswith("\t")):
                if current_key == "description":
                    description += " " + fline.strip()
    else:
        body = text

    if not name:
        name = slug.replace("-", " ").title()
    if not description:
        description = " ".join(body.split())[:200]

    _, spec_errors = validate_skill_spec(slug, name, domain, description, body)
    errors.extend(spec_errors)

    norm_text = unicodedata.normalize("NFKC", text)
    _, full_hits = TaintGuard().scrub_untrusted_text(norm_text)
    if full_hits:
        errors.append(f"TaintGuard policy violation in skill content: {', '.join(full_hits)}.")

    for pat in _SEC_PATTERNS:
        if pat.search(norm_text):
            errors.append("Security policy violation: dangerous execution or prompt override pattern detected.")
            break

    return (len(errors) == 0, errors, {"name": name, "domain": domain, "description": description})


def forge_skill(
    slug: str,
    name: str,
    domain: str,
    description: str,
    instructions: str,
    test_query: Optional[str] = None,
    custom_skills_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    synonyms_path: Optional[Path] = None,
    builtin_skills_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Create a validated SKILL.md locally and verify it routes cleanly via SkillRouter."""
    cfg = load_config()
    if custom_skills_dir is None:
        custom_skills_dir = cfg.user_skills_dir
    if builtin_skills_dir is None:
        builtin_skills_dir = cfg.skills_dir
    if db_path is None:
        db_path = cfg.db_path
    if synonyms_path is None:
        synonyms_path = cfg.synonyms_path

    def _rejected(errs: List[str]) -> Dict[str, Any]:
        return {
            "status": "REJECTED",
            "slug": slug,
            "skill_path": None,
            "routed_verified": False,
            "route_rank": None,
            "errors": errs,
        }

    valid, errors = validate_skill_spec(slug, name, domain, description, instructions)
    if not valid:
        return _rejected(errors)

    eff_builtin = Path(builtin_skills_dir)
    if (eff_builtin / slug / "SKILL.md").exists():
        return _rejected(["Cannot shadow built-in skill"])

    c_skills = Path(custom_skills_dir)
    if c_skills.is_symlink():
        return _rejected(["Custom skills directory is a symlink"])

    skill_dir = c_skills / slug
    skill_md_path = skill_dir / "SKILL.md"
    if skill_dir.is_symlink() or skill_md_path.is_symlink():
        return _rejected(["Symlink detected in target path"])

    try:
        resolved_c = c_skills.resolve(strict=False)
        resolved_target = skill_md_path.resolve(strict=False)
        if not resolved_target.is_relative_to(resolved_c):
            return _rejected(["Path traversal outside custom skills dir"])
    except Exception:
        return _rejected(["Path resolution failed"])

    skill_content = f"""---
name: {name}
domain: {domain}
description: {description}
---

## When to Use
Use when working on {name.lower()} tasks, {description.lower()}.

## Execution Steps
{instructions}

## Verification & Safety
Verify execution output and ensure compliance with Muse7-Agency taint guards and resource limits.
"""
    skill_bytes = skill_content.encode("utf-8")
    if len(skill_bytes) > MAX_SKILL_BYTES:
        return _rejected(["Rendered SKILL.md exceeds maximum allowed size (128 KiB)."])

    c_skills.mkdir(parents=True, exist_ok=True)
    skill_dir.mkdir(parents=True, exist_ok=True)
    if skill_dir.is_symlink() or skill_md_path.is_symlink():
        return _rejected(["Symlink detected in target path"])

    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile(dir=skill_dir, prefix=".tmp_", delete=False) as tf:
            tf.write(skill_bytes)
            tmp_name = tf.name
        os.replace(tmp_name, skill_md_path)
    except Exception as exc:
        if tmp_name and os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except Exception as unlink_exc:
                logging.getLogger(__name__).debug("Failed unlinking temp skill %s: %s", tmp_name, unlink_exc)
        return _rejected([f"Write failed: {str(exc)}"])

    router = SkillRouter(db_path, synonyms_path)
    router.build_index(eff_builtin, c_skills, cfg.catalog_path)

    query_to_test = test_query or f"{name} {description}"
    routes = router.route(query_to_test, top_k=10)

    routed_verified = False
    route_rank = None
    for idx, r in enumerate(routes):
        if r["skill_id"] == slug:
            routed_verified = True
            route_rank = idx + 1
            break

    return {
        "status": "CREATED",
        "slug": slug,
        "skill_path": str(skill_md_path),
        "routed_verified": routed_verified,
        "route_rank": route_rank,
        "errors": [],
    }


def acquire_skill(
    slug: str,
    catalog_path: Optional[Path] = None,
    user_skills_dir: Optional[Path] = None,
    builtin_skills_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    synonyms_path: Optional[Path] = None,
    dry_run: bool = False,
    fetcher: Optional[Callable[[str], bytes]] = None,
) -> Dict[str, Any]:
    """Download, verify SHA-256 and security policy, and install a pinned skill from catalog."""
    if not slug or not SLUG_REGEX.match(slug):
        return {"status": "REJECTED", "slug": slug, "errors": ["Invalid slug format."]}

    cfg = load_config()
    if catalog_path is None:
        catalog_path = cfg.catalog_path
    if user_skills_dir is None:
        user_skills_dir = cfg.user_skills_dir
    if builtin_skills_dir is None:
        builtin_skills_dir = cfg.skills_dir
    if db_path is None:
        db_path = cfg.db_path
    if synonyms_path is None:
        synonyms_path = cfg.synonyms_path

    u_skills = Path(user_skills_dir)
    if (Path(builtin_skills_dir) / slug / "SKILL.md").exists():
        return {"status": "REJECTED", "slug": slug, "errors": ["Cannot shadow built-in skill"]}

    cat_data: Dict[str, Any] = {}
    if Path(catalog_path).exists():
        try:
            cat_data = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
            if (
                not isinstance(cat_data, dict)
                or not isinstance(cat_data.get("skills"), list)
                or not isinstance(cat_data.get("trusted_repos"), list)
                or not cat_data.get("trusted_repos")
            ):
                return {"status": "REJECTED", "slug": slug, "errors": ["Invalid catalog format or empty trusted_repos"]}
        except Exception:
            return {"status": "REJECTED", "slug": slug, "errors": ["Failed to parse catalog JSON"]}

    catalog = cat_data.get("skills", [])
    trusted_repos = cat_data.get("trusted_repos", [])

    entry = None
    for item in catalog:
        if item.get("skill_id") == slug:
            entry = item
            break

    if not entry:
        return {"status": "REJECTED", "slug": slug, "errors": ["Skill not found in catalog"]}

    repo = entry.get("repo", "")
    ref = entry.get("ref", "")
    path_val = entry.get("path", "")

    if repo not in trusted_repos:
        return {"status": "REJECTED", "slug": slug, "errors": ["Untrusted repository"]}

    if not re.match(r"^[0-9a-fA-F]{40}$", ref):
        return {"status": "REJECTED", "slug": slug, "errors": ["Invalid commit SHA ref"]}

    if path_val.startswith("/") or ".." in path_val:
        return {"status": "REJECTED", "slug": slug, "errors": ["Invalid path in catalog entry"]}

    url = f"https://raw.githubusercontent.com/{repo}/{ref}/{path_val}"
    parsed = urllib.parse.urlparse(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "raw.githubusercontent.com"
        or parsed.port is not None
        or parsed.username is not None
        or parsed.password is not None
        or ".." in parsed.path
        or "%2e" in url.lower()
    ):
        return {"status": "REJECTED", "slug": slug, "errors": ["URL safety validation failed"]}

    try:
        if fetcher is not None:
            raw_bytes = fetcher(url)
        else:
            opener = urllib.request.build_opener(_NoRedirectHandler)
            req = urllib.request.Request(url, headers={"User-Agent": "Muse7-SkillAcquirer/1.0"})
            with opener.open(req, timeout=15) as resp:
                chunks = []
                total_len = 0
                while True:
                    chunk = resp.read(16384)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total_len += len(chunk)
                    if total_len > MAX_SKILL_BYTES:
                        return {"status": "REJECTED", "slug": slug, "errors": ["Acquired skill exceeds max size"]}
                raw_bytes = b"".join(chunks)
    except urllib.error.HTTPError as e:
        try:
            e.close()
        except Exception as close_exc:
            logging.getLogger(__name__).debug("Failed closing HTTP error response: %s", close_exc)
        return {"status": "REJECTED", "slug": slug, "errors": [f"Fetch failed: {str(e)}"]}
    except Exception as e:
        return {"status": "REJECTED", "slug": slug, "errors": [f"Fetch failed: {str(e)}"]}

    if len(raw_bytes) > MAX_SKILL_BYTES:
        return {"status": "REJECTED", "slug": slug, "errors": ["Acquired skill exceeds max size"]}

    expected_sha = entry.get("sha256")
    if expected_sha:
        actual_sha = hashlib.sha256(raw_bytes).hexdigest().lower()
        if actual_sha != str(expected_sha).lower():
            return {"status": "REJECTED", "slug": slug, "errors": ["SHA256 checksum mismatch (fail-closed)"]}

    audit_ok, audit_errors, _ = audit_skill_content(slug, raw_bytes, default_domain=entry.get("domain", "general"))
    if not audit_ok:
        return {"status": "REJECTED", "slug": slug, "errors": audit_errors}

    if u_skills.is_symlink():
        return {"status": "REJECTED", "slug": slug, "errors": ["User skills directory is a symlink"]}

    target_dir = u_skills / slug
    target_file = target_dir / "SKILL.md"

    if target_dir.is_symlink() or target_file.is_symlink():
        return {"status": "REJECTED", "slug": slug, "errors": ["Symlink detected in target path"]}

    try:
        resolved_u = u_skills.resolve(strict=False)
        resolved_target = target_file.resolve(strict=False)
        if not resolved_target.is_relative_to(resolved_u):
            return {"status": "REJECTED", "slug": slug, "errors": ["Path traversal outside user skills dir"]}
    except Exception:
        return {"status": "REJECTED", "slug": slug, "errors": ["Path resolution failed"]}

    if dry_run:
        return {
            "status": "DRY_RUN",
            "slug": slug,
            "url": url,
            "bytes": len(raw_bytes),
            "errors": [],
        }

    u_skills.mkdir(parents=True, exist_ok=True)
    target_dir.mkdir(parents=True, exist_ok=True)

    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile(dir=target_dir, prefix=".tmp_", delete=False) as tf:
            tf.write(raw_bytes)
            tmp_name = tf.name
        os.replace(tmp_name, target_file)
    except Exception as e:
        if tmp_name and os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except Exception as unlink_exc:
                logging.getLogger(__name__).debug("Failed unlinking temp skill %s: %s", tmp_name, unlink_exc)
        return {"status": "REJECTED", "slug": slug, "errors": [f"Write failed: {str(e)}"]}

    try:
        router = SkillRouter(db_path, synonyms_path)
        router.build_index(builtin_skills_dir, u_skills, catalog_path)
        registry = CapabilityRegistry(db_path)
        registry.probe_all(builtin_skills_dir, cfg.connectors_dir, user_skills_dir=u_skills)
    except Exception as exc:
        logging.getLogger(__name__).debug("Post-acquire reindex failed: %s", exc)

    return {
        "status": "INSTALLED",
        "slug": slug,
        "skill_path": str(target_file),
        "url": url,
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "errors": [],
    }


def remove_skill(
    slug: str,
    user_skills_dir: Optional[Path] = None,
    builtin_skills_dir: Optional[Path] = None,
    catalog_path: Optional[Path] = None,
    db_path: Optional[Path] = None,
    synonyms_path: Optional[Path] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Remove a user-acquired skill directory safely and re-index SkillRouter."""
    if not slug or not SLUG_REGEX.match(slug):
        return {"status": "REJECTED", "slug": slug, "errors": ["Invalid slug format."]}

    cfg = load_config()
    if user_skills_dir is None:
        user_skills_dir = cfg.user_skills_dir
    if builtin_skills_dir is None:
        builtin_skills_dir = cfg.skills_dir
    if catalog_path is None:
        catalog_path = cfg.catalog_path
    if db_path is None:
        db_path = cfg.db_path
    if synonyms_path is None:
        synonyms_path = cfg.synonyms_path

    u_skills = Path(user_skills_dir)
    if u_skills.is_symlink():
        return {"status": "REJECTED", "slug": slug, "errors": ["User skills directory is a symlink"]}

    target_dir = u_skills / slug
    if target_dir.is_symlink():
        return {"status": "REJECTED", "slug": slug, "errors": ["Target directory is a symlink"]}

    try:
        resolved_u = u_skills.resolve(strict=False)
        resolved_target = target_dir.resolve(strict=False)
        if not resolved_target.is_relative_to(resolved_u):
            return {"status": "REJECTED", "slug": slug, "errors": ["Path traversal detected"]}
    except Exception:
        return {"status": "REJECTED", "slug": slug, "errors": ["Path resolution failed"]}

    if not target_dir.exists():
        return {"status": "NOT_FOUND", "slug": slug, "errors": []}

    if dry_run:
        return {"status": "DRY_RUN", "slug": slug, "errors": []}

    try:
        shutil.rmtree(target_dir)
    except Exception as e:
        return {"status": "REJECTED", "slug": slug, "errors": [f"Removal failed: {str(e)}"]}

    try:
        router = SkillRouter(db_path, synonyms_path)
        router.build_index(builtin_skills_dir, u_skills, catalog_path)
        registry = CapabilityRegistry(db_path)
        registry.probe_all(builtin_skills_dir, cfg.connectors_dir, user_skills_dir=u_skills)
    except Exception as exc:
        logging.getLogger(__name__).debug("Post-remove reindex failed: %s", exc)

    return {"status": "REMOVED", "slug": slug, "errors": []}
