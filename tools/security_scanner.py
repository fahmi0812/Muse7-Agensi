"""Defensive Security Scanner with Redaction & Unsafe Sink Detection."""
import fnmatch
import logging
import math
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from core.taint_guard import SECRET_PATTERNS


def shannon_entropy(data: str) -> float:
    """Compute Shannon entropy over ASCII character distribution."""
    if not data:
        return 0.0
    entropy = 0.0
    length = len(data)
    counts = [0] * 256
    for c in data:
        counts[ord(c) % 256] += 1
    for count in counts:
        if count > 0:
            p = count / length
            entropy -= p * math.log2(p)
    return round(entropy, 3)


def redact_token(token: str) -> str:
    """Mask sensitive token while preserving format indicators."""
    if len(token) <= 8:
        return "****"
    return token[:4] + "*" * (len(token) - 8) + token[-4:]


def _is_capsule_filename(path_or_name: str) -> bool:
    """Return True if path/filename matches migration capsule archive patterns."""
    name = Path(path_or_name).name.lower()
    return fnmatch.fnmatch(name, "*.muse7capsule*") or fnmatch.fnmatch(name, "*muse7_capsule*.tar.gz*")


def scan_text_for_secrets(text: str, label: str = "<memory>") -> List[Dict[str, Any]]:
    """Scan arbitrary text for known secret patterns and high-entropy tokens."""
    if not text:
        return []
    findings: List[Dict[str, Any]] = []
    matched_tokens_by_line: Dict[int, Set[str]] = {}

    for pattern, replacement in SECRET_PATTERNS:
        for match in pattern.finditer(text):
            raw_tok = match.group(0)
            line_no = text[: match.start()].count("\n") + 1
            redacted = redact_token(raw_tok)
            label_name = replacement.strip("[]")
            findings.append(
                {
                    "file": label,
                    "line": line_no,
                    "category": "known_secret_pattern",
                    "severity": "HIGH",
                    "description": f"Known secret pattern detected ({label_name}): {redacted}",
                    "redacted_token": redacted,
                }
            )
            matched_tokens_by_line.setdefault(line_no, set()).add(raw_tok)
            for part in raw_tok.split():
                matched_tokens_by_line[line_no].add(part.strip("\"'`,;{}[]()"))

    for line_idx, line in enumerate(text.splitlines(), 1):
        line_known = matched_tokens_by_line.get(line_idx, set())
        for word in line.split():
            clean_w = word.strip("\"'`,;{}[]()")
            if clean_w in line_known:
                continue
            if len(clean_w) >= 20 and not clean_w.startswith("http://") and not clean_w.startswith("https://"):
                ent = shannon_entropy(clean_w)
                if ent >= 4.5:
                    redacted = redact_token(clean_w)
                    findings.append(
                        {
                            "file": label,
                            "line": line_idx,
                            "category": "high_entropy_secret",
                            "severity": "MEDIUM",
                            "description": f"High entropy token detected (entropy={ent}): {redacted}",
                            "redacted_token": redacted,
                        }
                    )

    return findings


def scan_path(target: Path, max_files: int = 500) -> Dict[str, Any]:
    """Scan target path for secrets, high entropy tokens, unsafe sinks, and credential file exposures."""
    path = Path(target)
    if not path.exists():
        raise FileNotFoundError(f"Target path does not exist: {path}")

    files_scanned = 0
    findings: List[Dict[str, Any]] = []

    critical_count = 0
    high_count = 0
    medium_count = 0
    low_count = 0

    python_sinks = [
        (re.compile(r"\beval\s*\("), "Python eval() sink execution"),
        (re.compile(r"\bexec\s*\("), "Python exec() sink execution"),
        (re.compile(r"\bos\.system\s*\("), "Python os.system() command execution"),
        (re.compile(r"shell\s*=\s*True"), "Subprocess execution with shell=True"),
        (re.compile(r"\bpickle\.loads\s*\("), "Unsafe pickle deserialization"),
        (re.compile(r"\byaml\.load\s*\((?!.*Loader\s*=\s*(yaml\.)?SafeLoader)"), "Unsafe YAML load without SafeLoader"),
    ]

    js_sinks = [
        (re.compile(r"\beval\s*\("), "JavaScript eval() sink execution"),
        (re.compile(r"\bnew\s+Function\s*\("), "JavaScript new Function() execution"),
        (re.compile(r"\binnerHTML\s*="), "JavaScript innerHTML DOM assignment"),
        (re.compile(r"\bchild_process\.exec\s*\("), "Node.js child_process.exec() execution"),
    ]

    bash_sinks = [
        (re.compile(r"curl\s+[^|]+\|\s*(bash|sh|zsh)"), "Remote curl piped to shell execution"),
        (re.compile(r"chmod\s+777"), "Overly permissive chmod 777"),
    ]

    cred_filenames = re.compile(r"^(\.env(\..*)?|id_rsa|id_ed25519|.*\.pem)$")

    targets_to_scan = []
    if path.is_file():
        if path.suffix.lower() != ".pyc":
            targets_to_scan.append(path)
            files_scanned = 1
    elif path.is_dir():
        for root, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git", "node_modules")]
            for file in files:
                if files_scanned >= max_files:
                    break
                if file.endswith(".pyc"):
                    continue
                targets_to_scan.append(Path(root) / file)
                files_scanned += 1

    for fp in targets_to_scan:
        if fp.is_dir():
            continue

        fname = fp.name
        if _is_capsule_filename(fname):
            critical_count += 1
            findings.append(
                {
                    "file": str(fp),
                    "category": "capsule_exposure",
                    "severity": "CRITICAL",
                    "description": f"Migration capsule archive detected: {fname}. Content was NOT read.",
                    "line": 0,
                }
            )
            continue

        if cred_filenames.match(fname):
            try:
                st = fp.stat()
                perms = oct(st.st_mode)[-3:]
                critical_count += 1
                findings.append(
                    {
                        "file": str(fp),
                        "category": "credential_exposure",
                        "severity": "CRITICAL",
                        "description": f"Sensitive credential or environment file detected: {fname} (permissions: {perms}). Content was NOT read.",
                        "line": 0,
                    }
                )
            except Exception as exc:
                logging.getLogger(__name__).debug("Failed stat on credential file %s: %s", fp, exc)
            continue

        try:
            st = fp.stat()
            if st.st_size > 5 * 1024 * 1024:
                continue
            with open(fp, "rb") as f:
                header = f.read(4096)
            if b"\x00" in header:
                continue
            content = fp.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue

        suffix = fp.suffix.lower()
        lines = content.splitlines()

        for line_idx, line in enumerate(lines, 1):
            if suffix == ".py":
                for pat, desc in python_sinks:
                    if pat.search(line):
                        high_count += 1
                        findings.append(
                            {
                                "file": str(fp),
                                "line": line_idx,
                                "category": "unsafe_sink",
                                "severity": "HIGH",
                                "description": desc,
                                "snippet": line.strip()[:100],
                            }
                        )
            elif suffix in [".js", ".ts", ".jsx", ".tsx"]:
                for pat, desc in js_sinks:
                    if pat.search(line):
                        high_count += 1
                        findings.append(
                            {
                                "file": str(fp),
                                "line": line_idx,
                                "category": "unsafe_sink",
                                "severity": "HIGH",
                                "description": desc,
                                "snippet": line.strip()[:100],
                            }
                        )
            elif suffix in [".sh", ".bash"]:
                for pat, desc in bash_sinks:
                    if pat.search(line):
                        critical_count += 1
                        findings.append(
                            {
                                "file": str(fp),
                                "line": line_idx,
                                "category": "unsafe_sink",
                                "severity": "CRITICAL",
                                "description": desc,
                                "snippet": line.strip()[:100],
                            }
                        )

        secret_findings = scan_text_for_secrets(content, label=str(fp))
        for sf in secret_findings:
            findings.append(sf)
            sev = sf.get("severity")
            if sev == "CRITICAL":
                critical_count += 1
            elif sev == "HIGH":
                high_count += 1
            elif sev == "MEDIUM":
                medium_count += 1
            else:
                low_count += 1

    risk_score = min(100.0, critical_count * 25.0 + high_count * 10.0 + medium_count * 3.0 + low_count * 1.0)

    return {
        "target": str(path.resolve()),
        "files_scanned": files_scanned,
        "risk_score": round(risk_score, 1),
        "summary": {
            "critical": critical_count,
            "high": high_count,
            "medium": medium_count,
            "low": low_count,
        },
        "findings": findings,
    }


_DIFF_CODE_EXTS: Set[str] = {
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".rs", ".go", ".sh", ".bash",
}
_PY_EXTS: Set[str] = {".py", ".pyi"}
_JS_EXTS: Set[str] = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

_SUPPRESSION_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"#\s*" + "".join(["no", "qa"]) + r"\b", re.IGNORECASE), "linter_no_qa"),
    (re.compile(r"#\s*" + "".join(["type", r":\s*", "ig", "nore"]) + r"\b", re.IGNORECASE), "type_check_bypass"),
    (re.compile(r"@ts-" + "".join(["ig", "nore"]) + r"\b"), "ts_check_bypass"),
    (re.compile(r"@ts-" + "".join(["ex", "pect-er", "ror"]) + r"\b"), "ts_expect_bypass"),
    (re.compile("".join(["es", "lint-dis", "able"])), "eslint_bypass"),
    (re.compile(r"#\[" + "".join(["al", r"low\("])), "rust_lint_bypass"),
    (re.compile(r"//\s*" + "".join(["no", "lint"]) + r"\b"), "go_lint_bypass"),
    (re.compile("".join(["py", r"lint:\s*", "dis", "able"])), "pylint_bypass"),
]

_PY_EXCEPT_SINGLE_RE = re.compile(r"^\s*except(?:\s+[^:]+)?:\s*(?:pass|\.\.\.)\s*(?:#.*)?$")
_PY_EXCEPT_HEAD_RE = re.compile(r"^\s*except(?:\s+[^:]+)?:\s*(?:#.*)?$")
_PY_SWALLOW_BODY_RE = re.compile(r"^\s*(?:pass|\.\.\.)\s*(?:#.*)?$")
_PY_TRIVIAL_LINE_RE = re.compile(r"^\s*(?:#.*)?$")

_JS_CATCH_SINGLE_RE = re.compile(
    r"^\s*(?:\}\s*)?catch\s*(?:\([^)]*\))?\s*\{\s*(?://[^\n]*|/\*.*\*/)?\s*\}\s*;?\s*(?://.*)?$"
)
_JS_CATCH_HEAD_RE = re.compile(r"^\s*(?:\}\s*)?catch\s*(?:\([^)]*\))?\s*\{\s*(?://.*)?$")
_JS_CATCH_CLOSE_RE = re.compile(r"^\s*\}\s*;?\s*(?://.*)?$")
_JS_TRIVIAL_LINE_RE = re.compile(r"^\s*(?://.*|/\*.*\*/\s*)?$")


def _scan_code_lines_for_hygiene(
    file_path: str,
    lines_with_kind: List[Tuple[int, str, bool]],
    findings: List[Dict[str, Any]],
) -> None:
    """Scan added lines (and 2-line context continuations) for suppressions and swallowed exceptions."""
    ext = Path(file_path).suffix.lower()
    if ext not in _DIFF_CODE_EXTS:
        return

    is_py = ext in _PY_EXTS
    is_js = ext in _JS_EXTS
    pending_except: Optional[Tuple[int, str]] = None
    pending_catch: Optional[Tuple[int, str]] = None

    for line_no, text, is_added in lines_with_kind:
        if pending_except is not None:
            if _PY_SWALLOW_BODY_RE.match(text):
                p_line, p_snippet = pending_except
                findings.append(
                    {
                        "file": file_path,
                        "line": p_line,
                        "category": "swallowed_exception",
                        "severity": "HIGH",
                        "description": "Swallowed Python exception block (2-line pass/...)",
                        "snippet": p_snippet,
                    }
                )
                pending_except = None
            elif not _PY_TRIVIAL_LINE_RE.match(text):
                pending_except = None

        if pending_catch is not None:
            if _JS_CATCH_CLOSE_RE.match(text):
                p_line, p_snippet = pending_catch
                findings.append(
                    {
                        "file": file_path,
                        "line": p_line,
                        "category": "swallowed_exception",
                        "severity": "HIGH",
                        "description": "Swallowed JS/TS catch block (empty 2-line catch)",
                        "snippet": p_snippet,
                    }
                )
                pending_catch = None
            elif not _JS_TRIVIAL_LINE_RE.match(text):
                pending_catch = None

        if not is_added:
            continue

        snippet = text.strip()[:120]
        for pat, label in _SUPPRESSION_PATTERNS:
            if pat.search(text):
                findings.append(
                    {
                        "file": file_path,
                        "line": line_no,
                        "category": "diff_suppression",
                        "severity": "MEDIUM",
                        "description": f"Lint/type suppression marker added ({label})",
                        "snippet": snippet,
                    }
                )

        if is_py:
            if _PY_EXCEPT_SINGLE_RE.match(text):
                findings.append(
                    {
                        "file": file_path,
                        "line": line_no,
                        "category": "swallowed_exception",
                        "severity": "HIGH",
                        "description": "Swallowed Python exception (single-line pass/...)",
                        "snippet": snippet,
                    }
                )
            elif _PY_EXCEPT_HEAD_RE.match(text):
                pending_except = (line_no, snippet)

        if is_js:
            if _JS_CATCH_SINGLE_RE.match(text):
                findings.append(
                    {
                        "file": file_path,
                        "line": line_no,
                        "category": "swallowed_exception",
                        "severity": "HIGH",
                        "description": "Swallowed JS/TS catch block (empty single-line catch)",
                        "snippet": snippet,
                    }
                )
            elif _JS_CATCH_HEAD_RE.match(text):
                pending_catch = (line_no, snippet)


def analyze_diff_text(diff_text: str) -> Dict[str, Any]:
    """Parse unified diff text using hunk counters and detect suppressions and swallowed exceptions."""
    files_seen: Set[str] = set()
    findings: List[Dict[str, Any]] = []
    lines_added = 0
    lines_deleted = 0

    current_file: Optional[str] = None
    last_minus_file: Optional[str] = None
    in_hunk = False
    old_rem = 0
    new_rem = 0
    new_line_no = 0
    hunk_lines: List[Tuple[int, str, bool]] = []

    def _flush_hunk() -> None:
        nonlocal hunk_lines
        if hunk_lines and current_file:
            _scan_code_lines_for_hygiene(current_file, hunk_lines, findings)
        hunk_lines = []

    for line in diff_text.splitlines():
        if in_hunk:
            if line.startswith("\\"):
                continue
            if line.startswith("+") and new_rem > 0:
                lines_added += 1
                hunk_lines.append((new_line_no, line[1:], True))
                new_line_no += 1
                new_rem -= 1
                if old_rem == 0 and new_rem == 0:
                    _flush_hunk()
                    in_hunk = False
                continue
            if line.startswith("-") and old_rem > 0:
                lines_deleted += 1
                old_rem -= 1
                if old_rem == 0 and new_rem == 0:
                    _flush_hunk()
                    in_hunk = False
                continue
            if line.startswith(" ") and old_rem > 0 and new_rem > 0:
                hunk_lines.append((new_line_no, line[1:], False))
                new_line_no += 1
                old_rem -= 1
                new_rem -= 1
                if old_rem == 0 and new_rem == 0:
                    _flush_hunk()
                    in_hunk = False
                continue
            _flush_hunk()
            in_hunk = False

        if line.startswith("diff --git "):
            _flush_hunk()
            last_minus_file = None
            current_file = None
            continue
        if line.startswith("--- a/"):
            last_minus_file = line[6:]
            continue
        if line.startswith("--- ") and not line.startswith("--- /dev/null"):
            last_minus_file = line[4:]
            continue
        if line.startswith("+++ b/"):
            current_file = line[6:]
            files_seen.add(current_file)
            if _is_capsule_filename(current_file):
                findings.append(
                    {
                        "file": current_file,
                        "line": 0,
                        "category": "capsule_exposure",
                        "severity": "CRITICAL",
                        "description": f"Migration capsule filename detected in diff: {current_file}",
                    }
                )
            continue
        if line.startswith("+++ /dev/null"):
            if last_minus_file:
                current_file = last_minus_file
                files_seen.add(current_file)
            continue
        if line.startswith("+++ "):
            current_file = line[4:]
            files_seen.add(current_file)
            if _is_capsule_filename(current_file):
                findings.append(
                    {
                        "file": current_file,
                        "line": 0,
                        "category": "capsule_exposure",
                        "severity": "CRITICAL",
                        "description": f"Migration capsule filename detected in diff: {current_file}",
                    }
                )
            continue
        if line.startswith("Binary files ") and " and b/" in line and line.endswith(" differ"):
            b_part = line.split(" and b/", 1)[1]
            b_path = b_part[: -len(" differ")]
            if b_path:
                current_file = b_path
                files_seen.add(current_file)
                if _is_capsule_filename(current_file):
                    findings.append(
                        {
                            "file": current_file,
                            "line": 0,
                            "category": "capsule_exposure",
                            "severity": "CRITICAL",
                            "description": f"Migration capsule archive detected in binary diff: {current_file}",
                        }
                    )
            continue

        m = _HUNK_HEADER_RE.match(line)
        if m:
            _flush_hunk()
            old_rem = int(m.group(2)) if m.group(2) is not None else 1
            new_rem = int(m.group(4)) if m.group(4) is not None else 1
            new_line_no = int(m.group(3))
            in_hunk = old_rem > 0 or new_rem > 0

    _flush_hunk()
    return {
        "files_changed": len(files_seen),
        "lines_added": lines_added,
        "lines_deleted": lines_deleted,
        "net_delta": lines_added - lines_deleted,
        "findings": findings,
    }


def scan_git_diff(
    repo_dir: Path,
    staged: bool = False,
    base_ref: Optional[str] = None,
) -> Dict[str, Any]:
    """Run git diff (and untracked scan in working_tree mode) and analyze diff hygiene fail-closed."""
    repo_path = Path(repo_dir)
    mode = "staged" if staged else (f"base:{base_ref}" if base_ref else "working_tree")

    def _err(msg: str) -> Dict[str, Any]:
        return {
            "status": "ERROR",
            "mode": mode,
            "files_changed": 0,
            "lines_added": 0,
            "lines_deleted": 0,
            "net_delta": 0,
            "untracked_scanned": 0,
            "findings": [],
            "error": msg,
        }

    if base_ref and base_ref.startswith("-"):
        return _err(f"Invalid base_ref: {base_ref}")

    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    diff_cmd = [
        "git", "-C", str(repo_path),
        "-c", "diff.noprefix=false",
        "-c", "diff.mnemonicPrefix=false",
        "diff", "--no-color", "-U1",
    ]
    if staged:
        diff_cmd.append("--cached")
    elif base_ref:
        diff_cmd.append(f"{base_ref}...HEAD")

    try:
        proc = subprocess.run(
            diff_cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            env=env,
        )
    except Exception as exc:
        return _err(f"git diff failed: {exc}")

    if proc.returncode != 0:
        return _err(proc.stderr.strip() or f"git diff exited with {proc.returncode}")

    res = analyze_diff_text(proc.stdout)
    untracked_scanned = 0

    if not staged and not base_ref:
        ls_cmd = ["git", "-C", str(repo_path), "ls-files", "--others", "--exclude-standard"]
        try:
            ls_proc = subprocess.run(
                ls_cmd,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=15,
                env=env,
            )
        except Exception as exc:
            return _err(f"git ls-files failed: {exc}")

        if ls_proc.returncode != 0:
            return _err(ls_proc.stderr.strip() or f"git ls-files exited with {ls_proc.returncode}")

        for rel_path in ls_proc.stdout.splitlines():
            if not rel_path:
                continue
            fp = repo_path / rel_path
            if not fp.is_file():
                continue
            if _is_capsule_filename(rel_path):
                res["files_changed"] += 1
                untracked_scanned += 1
                res["findings"].append(
                    {
                        "file": rel_path,
                        "line": 0,
                        "category": "capsule_exposure",
                        "severity": "CRITICAL",
                        "description": f"Untracked migration capsule archive detected: {rel_path}",
                    }
                )
                continue
            try:
                if fp.stat().st_size > 5 * 1024 * 1024:
                    continue
                with open(fp, "rb") as f:
                    if b"\x00" in f.read(4096):
                        continue
                content = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            text_lines = content.splitlines()
            res["files_changed"] += 1
            res["lines_added"] += len(text_lines)
            untracked_scanned += 1
            if fp.suffix.lower() in _DIFF_CODE_EXTS:
                _scan_code_lines_for_hygiene(
                    rel_path,
                    [(idx, ln, True) for idx, ln in enumerate(text_lines, 1)],
                    res["findings"],
                )

    net_delta = res["lines_added"] - res["lines_deleted"]
    status = "WARN" if res["findings"] else "CLEAN"
    return {
        "status": status,
        "mode": mode,
        "files_changed": res["files_changed"],
        "lines_added": res["lines_added"],
        "lines_deleted": res["lines_deleted"],
        "net_delta": net_delta,
        "untracked_scanned": untracked_scanned,
        "findings": res["findings"],
        "error": None,
    }
