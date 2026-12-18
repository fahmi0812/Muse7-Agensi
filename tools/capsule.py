"""Portable, tamper-evident account-migration capsule export, inspect, and import (Layer 2)."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import tarfile
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from core.config import Muse7Config, load_config
from core.db import SCHEMA_VERSION, connect_db, ensure_schema
from core.taint_guard import SECRET_PATTERNS
from registry.capability_registry import CapabilityRegistry
from registry.skill_router import SkillRouter
from tools.home_wiring import TARGET_FILES, extract_outside_marker_sections, strip_managed_blocks, wire_home_files
from tools.security_scanner import scan_text_for_secrets

_LOGGER = logging.getLogger(__name__)

CAPSULE_SCHEMA_VERSION = 1
ENC_MAGIC = "M7CAP1"
MAX_TAR_MEMBERS = 500
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
PBKDF2_ITERATIONS = 100_000

_SAFE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SKIP_EXTS = {".mp4", ".m4a", ".tmp", ".pyc"}
_SKIP_DIRS = {"__pycache__", ".git", "node_modules", "tmp", "backups"}
_CHUNK_SIZE = 65536


def _safe_child(base: Path, rel_path: str) -> Path:
    candidate = Path(rel_path)
    if candidate.is_absolute():
        raise ValueError(f"Expected relative path under {base}, got {rel_path!r}")
    resolved_base = base.resolve()
    resolved_target = (resolved_base / candidate).resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise ValueError(f"Path traversal rejected: {rel_path!r}")
    return resolved_target


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as rf:
        while True:
            chunk = rf.read(_CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_bytes(target: Path, data: bytes, mode: int = 0o600) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f".tmp.{target.name}.{os.getpid()}.{secrets.token_hex(4)}"
    try:
        with open(tmp_path, "wb") as wf:
            wf.write(data)
            wf.flush()
            os.fsync(wf.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _atomic_copy_file(src: Path, dst: Path, mode: int = 0o600) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst.parent / f".tmp.{dst.name}.{os.getpid()}.{secrets.token_hex(4)}"
    try:
        with open(src, "rb") as rf, open(tmp_path, "wb") as wf:
            while True:
                chunk = rf.read(_CHUNK_SIZE)
                if not chunk:
                    break
                wf.write(chunk)
            wf.flush()
            os.fsync(wf.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, dst)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _sqlite_backup(src_db: Path, dst_db: Path) -> None:
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(src_db))) as src_conn:
        with closing(sqlite3.connect(str(dst_db))) as dst_conn:
            src_conn.backup(dst_conn)


def _remove_sqlite_sidecars(db_path: Path) -> None:
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{db_path}{suffix}")
        if sidecar.exists():
            sidecar.unlink()


def probe_openssl_pbkdf2() -> Dict[str, Any]:
    """Probe openssl binary availability and -aes-256-cbc -pbkdf2 support without shell interpolation."""
    openssl_bin = shutil.which("openssl")
    if not openssl_bin:
        return {
            "available": False,
            "pbkdf2_supported": False,
            "version": "",
            "reason": "openssl binary not found in PATH",
        }

    version_str = ""
    try:
        ver_res = subprocess.run(
            [openssl_bin, "version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if ver_res.returncode == 0:
            version_str = (ver_res.stdout or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "available": False,
            "pbkdf2_supported": False,
            "version": "",
            "reason": f"openssl version probe failed: {exc}",
        }

    try:
        pbkdf2_res = subprocess.run(
            [openssl_bin, "enc", "-aes-256-cbc", "-pbkdf2", "-help"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
        supported = pbkdf2_res.returncode == 0
        reason = "ok" if supported else ((pbkdf2_res.stderr or pbkdf2_res.stdout or "pbkdf2 unsupported").strip())
        return {
            "available": True,
            "pbkdf2_supported": supported,
            "version": version_str,
            "reason": reason,
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "available": True,
            "pbkdf2_supported": False,
            "version": version_str,
            "reason": f"openssl pbkdf2 probe failed: {exc}",
        }


def _validate_passphrase(passphrase: Optional[str]) -> str:
    if not passphrase or not isinstance(passphrase, str):
        raise ValueError("Passphrase is required for encrypted capsule operations")
    if "\n" in passphrase or "\r" in passphrase or "\x00" in passphrase:
        raise ValueError("Passphrase must not contain newline or null characters")
    return passphrase


def _run_openssl_fd_pass(cmd: List[str], passphrase: str) -> None:
    r_fd, w_fd = os.pipe()
    try:
        os.write(w_fd, passphrase.encode("utf-8") + b"\n")
        os.close(w_fd)
        w_fd = -1
        proc = subprocess.run(
            cmd + ["-pass", f"fd:{r_fd}"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            pass_fds=(r_fd,),
            timeout=60,
        )
    finally:
        if w_fd != -1:
            try:
                os.close(w_fd)
            except OSError as exc:
                _LOGGER.debug("Failed closing pipe write fd: %s", exc)
        try:
            os.close(r_fd)
        except OSError as exc:
            _LOGGER.debug("Failed closing pipe read fd: %s", exc)

    if proc.returncode != 0:
        err_msg = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"openssl failed (rc={proc.returncode}): {err_msg or 'unknown error'}")


def _canonical_header_bytes(header_no_mac: Dict[str, Any]) -> bytes:
    return json.dumps(header_no_mac, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _encrypt_bytes_openssl(plain_path: Path, out_path: Path, passphrase: str) -> None:
    clean_pass = _validate_passphrase(passphrase)
    probe = probe_openssl_pbkdf2()
    if not probe.get("available") or not probe.get("pbkdf2_supported"):
        raise RuntimeError(f"Encrypted capsule requires openssl with -pbkdf2: {probe.get('reason')}")

    openssl_bin = shutil.which("openssl") or "openssl"
    ct_path = out_path.parent / f".ct.{out_path.name}.{os.getpid()}.{secrets.token_hex(4)}"
    tmp_out = out_path.parent / f".enc.{out_path.name}.{os.getpid()}.{secrets.token_hex(4)}"
    try:
        _run_openssl_fd_pass(
            [
                openssl_bin,
                "enc",
                "-aes-256-cbc",
                "-pbkdf2",
                "-iter",
                str(PBKDF2_ITERATIONS),
                "-salt",
                "-in",
                str(plain_path),
                "-out",
                str(ct_path),
            ],
            clean_pass,
        )

        salt = os.urandom(16)
        header_no_mac: Dict[str, Any] = {
            "magic": ENC_MAGIC,
            "kdf": "pbkdf2-sha256",
            "iter": PBKDF2_ITERATIONS,
            "salt_hex": salt.hex(),
        }
        header_no_mac_bytes = _canonical_header_bytes(header_no_mac)
        mac_key = hashlib.pbkdf2_hmac(
            "sha256",
            clean_pass.encode("utf-8"),
            b"M7CAP1-MAC:" + salt,
            PBKDF2_ITERATIONS,
            dklen=32,
        )
        mac_obj = hmac.new(mac_key, header_no_mac_bytes, hashlib.sha256)
        with open(ct_path, "rb") as ctf:
            while True:
                chunk = ctf.read(_CHUNK_SIZE)
                if not chunk:
                    break
                mac_obj.update(chunk)

        full_header = dict(header_no_mac)
        full_header["mac_hex"] = mac_obj.hexdigest()
        header_line = _canonical_header_bytes(full_header) + b"\n"

        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_out, "wb") as wf, open(ct_path, "rb") as ctf:
            wf.write(header_line)
            while True:
                chunk = ctf.read(_CHUNK_SIZE)
                if not chunk:
                    break
                wf.write(chunk)
            wf.flush()
            os.fsync(wf.fileno())
        os.chmod(tmp_out, 0o600)
        os.replace(tmp_out, out_path)
    except Exception:
        if tmp_out.exists():
            tmp_out.unlink(missing_ok=True)
        raise
    finally:
        if ct_path.exists():
            ct_path.unlink(missing_ok=True)


def _is_encrypted_capsule_file(capsule_path: Path) -> bool:
    with open(capsule_path, "rb") as rf:
        first_line = rf.readline(4096)
    if not first_line.startswith(b"{"):
        return False
    try:
        parsed = json.loads(first_line.decode("utf-8"))
        return isinstance(parsed, dict) and parsed.get("magic") == ENC_MAGIC
    except (UnicodeDecodeError, ValueError):
        return False


def _decrypt_file_openssl(enc_path: Path, plain_out_path: Path, passphrase: Optional[str]) -> None:
    clean_pass = _validate_passphrase(passphrase)
    ct_tmp = plain_out_path.parent / f".ct_dec.{plain_out_path.name}.{os.getpid()}.{secrets.token_hex(4)}"
    try:
        with open(enc_path, "rb") as rf:
            header_line = rf.readline(65536)
            if not header_line or not header_line.endswith(b"\n"):
                raise ValueError("Invalid encrypted capsule header")
            try:
                header = json.loads(header_line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise ValueError(f"Corrupt encrypted capsule header: {exc}") from exc

            if not isinstance(header, dict) or header.get("magic") != ENC_MAGIC:
                raise ValueError("Unsupported encrypted capsule magic")
            if header.get("kdf") != "pbkdf2-sha256":
                raise ValueError(f"Unsupported capsule KDF: {header.get('kdf')!r}")

            iters = header.get("iter")
            salt_hex = str(header.get("salt_hex") or "")
            mac_hex = str(header.get("mac_hex") or "")
            if isinstance(iters, bool) or not isinstance(iters, int) or iters < 10_000 or not salt_hex or not mac_hex:
                raise ValueError("Malformed encrypted capsule metadata")
            try:
                salt = bytes.fromhex(salt_hex)
            except ValueError as exc:
                raise ValueError("Invalid capsule salt encoding") from exc

            header_no_mac = dict(header)
            header_no_mac.pop("mac_hex", None)
            mac_key = hashlib.pbkdf2_hmac(
                "sha256",
                clean_pass.encode("utf-8"),
                b"M7CAP1-MAC:" + salt,
                iters,
                dklen=32,
            )
            mac_obj = hmac.new(mac_key, _canonical_header_bytes(header_no_mac), hashlib.sha256)

            with open(ct_tmp, "wb") as wf:
                while True:
                    chunk = rf.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    mac_obj.update(chunk)
                    wf.write(chunk)
                wf.flush()

        if not hmac.compare_digest(mac_obj.hexdigest(), mac_hex):
            raise ValueError("Capsule authentication failed (wrong passphrase or corrupted archive)")

        probe = probe_openssl_pbkdf2()
        if not probe.get("available") or not probe.get("pbkdf2_supported"):
            raise RuntimeError(f"Encrypted capsule requires openssl with -pbkdf2: {probe.get('reason')}")

        openssl_bin = shutil.which("openssl") or "openssl"
        _run_openssl_fd_pass(
            [
                openssl_bin,
                "enc",
                "-d",
                "-aes-256-cbc",
                "-pbkdf2",
                "-iter",
                str(iters),
                "-in",
                str(ct_tmp),
                "-out",
                str(plain_out_path),
            ],
            clean_pass,
        )
    finally:
        if ct_tmp.exists():
            ct_tmp.unlink(missing_ok=True)


def _redact_secret_tokens(text: str) -> Tuple[str, int]:
    if not text:
        return text, 0
    redacted_count = 0
    out = text
    for pattern, _ in SECRET_PATTERNS:
        out, n = pattern.subn("[REDACTED]", out)
        redacted_count += n
    return out, redacted_count


def _copy_filtered_tree(
    src_root: Path,
    dst_root: Path,
    redact_md: bool = False,
) -> Tuple[int, int]:
    """Copy allowlisted non-media files from src_root to dst_root, returning (file_count, redacted_count)."""
    if not src_root.is_dir():
        return 0, 0
    copied = 0
    redacted = 0
    for root, dirs, files in os.walk(src_root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not Path(root, d).is_symlink())
        for fname in sorted(files):
            src_fp = Path(root) / fname
            if src_fp.is_symlink() or not src_fp.is_file():
                continue
            if src_fp.suffix.lower() in _SKIP_EXTS:
                continue
            rel = src_fp.relative_to(src_root)
            dst_fp = _safe_child(dst_root, rel.as_posix())
            if redact_md and src_fp.suffix.lower() == ".md":
                raw = src_fp.read_text(encoding="utf-8", errors="replace")
                clean, n_red = _redact_secret_tokens(raw)
                redacted += n_red
                dst_fp.parent.mkdir(parents=True, exist_ok=True)
                dst_fp.write_text(clean, encoding="utf-8")
            else:
                _atomic_copy_file(src_fp, dst_fp, mode=0o600)
            copied += 1
    return copied, redacted


def export_capsule(
    config: Muse7Config,
    home_dir: Optional[Path] = None,
    output_path: Optional[Path] = None,
    encrypt: bool = False,
    passphrase: Optional[str] = None,
    redact_secrets: bool = False,
) -> Dict[str, Any]:
    """Export an allowlisted, SHA-256 verified (and optionally encrypted) account migration capsule."""
    if encrypt:
        _validate_passphrase(passphrase)

    config.ensure_runtime_dirs()
    eff_home = Path(home_dir).resolve() if home_dir is not None else Path.home().resolve()
    staging_dir = config.tmp_dir / f"capsule_export_{os.getpid()}_{secrets.token_hex(4)}"
    staging_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(staging_dir, 0o700)

    try:
        payload_dir = staging_dir / "payload"
        payload_dir.mkdir(parents=True, exist_ok=True)

        outside_sections = extract_outside_marker_sections(eff_home) if eff_home.is_dir() else {}
        staged_db = payload_dir / "db" / "muse7.db"
        has_db = config.db_path.is_file() and config.db_path.stat().st_size > 0
        if has_db:
            _sqlite_backup(config.db_path, staged_db)

        findings: List[Dict[str, Any]] = []
        for fname, text in outside_sections.items():
            if text.strip():
                findings.extend(scan_text_for_secrets(text, label=f"home/{fname}"))

        if has_db:
            with closing(sqlite3.connect(str(staged_db))) as db_conn:
                db_conn.row_factory = sqlite3.Row
                tables = {
                    r["name"]
                    for r in db_conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
                }
                if "memory_entries" in tables:
                    for row in db_conn.execute("SELECT entry_id, content FROM memory_entries;").fetchall():
                        findings.extend(
                            scan_text_for_secrets(
                                str(row["content"] or ""),
                                label=f"db/memory_entries:{row['entry_id']}",
                            )
                        )

        if config.user_skills_dir.is_dir():
            for root, dirs, files in os.walk(config.user_skills_dir):
                dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not Path(root, d).is_symlink())
                for fname in sorted(files):
                    fp = Path(root) / fname
                    if fp.is_symlink() or not fp.is_file() or fp.suffix.lower() != ".md":
                        continue
                    rel = fp.relative_to(config.user_skills_dir).as_posix()
                    findings.extend(
                        scan_text_for_secrets(
                            fp.read_text(encoding="utf-8", errors="replace"),
                            label=f"data/skills/{rel}",
                        )
                    )

        high_findings = [f for f in findings if f.get("severity") in ("HIGH", "CRITICAL")]
        if high_findings and not redact_secrets:
            summary = "; ".join(f"{f['file']}:{f['line']} ({f['description']})" for f in high_findings[:5])
            raise ValueError(
                f"Export blocked: detected {len(high_findings)} HIGH/CRITICAL secret finding(s): {summary}"
            )

        redacted_count = 0
        for fname, text in outside_sections.items():
            if not text.strip():
                continue
            final_text = text
            if redact_secrets:
                final_text, n_red = _redact_secret_tokens(final_text)
                redacted_count += n_red
            md_dst = payload_dir / "home" / fname
            md_dst.parent.mkdir(parents=True, exist_ok=True)
            md_dst.write_text(final_text, encoding="utf-8")

        if has_db and redact_secrets:
            with closing(sqlite3.connect(str(staged_db))) as db_conn:
                db_conn.row_factory = sqlite3.Row
                tables = {
                    r["name"]
                    for r in db_conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
                }
                if "memory_entries" in tables:
                    rows = db_conn.execute("SELECT entry_id, content FROM memory_entries;").fetchall()
                    for row in rows:
                        orig = str(row["content"] or "")
                        clean, n_red = _redact_secret_tokens(orig)
                        if n_red > 0:
                            redacted_count += n_red
                            db_conn.execute(
                                "UPDATE memory_entries SET content = ? WHERE entry_id = ?;",
                                (clean, row["entry_id"]),
                            )
                    db_conn.commit()

        if config.onboarding_state_path.is_file():
            _atomic_copy_file(config.onboarding_state_path, payload_dir / "data" / "onboarding.json", mode=0o600)
        if config.custom_catalog_path.is_file():
            _atomic_copy_file(config.custom_catalog_path, payload_dir / "data" / "custom_catalog.json", mode=0o600)

        if config.characters_dir.is_dir():
            for char_dir in sorted(config.characters_dir.iterdir()):
                if not char_dir.is_dir() or char_dir.is_symlink() or not _SAFE_SLUG_RE.match(char_dir.name):
                    continue
                _copy_filtered_tree(char_dir, payload_dir / "data" / "characters" / char_dir.name, redact_md=False)

        if config.user_skills_dir.is_dir():
            _, skill_redacted = _copy_filtered_tree(
                config.user_skills_dir,
                payload_dir / "data" / "skills",
                redact_md=bool(redact_secrets),
            )
            redacted_count += skill_redacted

        db_user_version = SCHEMA_VERSION
        if has_db:
            with closing(sqlite3.connect(str(staged_db))) as db_conn:
                row = db_conn.execute("PRAGMA user_version;").fetchone()
                if row and row[0]:
                    db_user_version = int(row[0])

        files_manifest: Dict[str, Dict[str, Any]] = {}
        total_uncompressed = 0
        for root, dirs, files in os.walk(payload_dir):
            dirs.sort()
            for fname in sorted(files):
                fp = Path(root) / fname
                arcname = fp.relative_to(payload_dir).as_posix()
                fsize = fp.stat().st_size
                total_uncompressed += fsize
                files_manifest[arcname] = {
                    "sha256": _sha256_file(fp),
                    "bytes": fsize,
                }

        if len(files_manifest) + 1 > MAX_TAR_MEMBERS:
            raise ValueError(f"Export exceeds MAX_TAR_MEMBERS ({MAX_TAR_MEMBERS})")
        if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
            raise ValueError(f"Export exceeds MAX_UNCOMPRESSED_BYTES ({MAX_UNCOMPRESSED_BYTES})")

        manifest = {
            "capsule_schema_version": CAPSULE_SCHEMA_VERSION,
            "db_user_version": db_user_version,
            "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "redacted_secrets": bool(redact_secrets),
            "redacted_count": redacted_count,
            "files": files_manifest,
        }
        manifest_path = payload_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        tar_tmp = staging_dir / "capsule.tar.gz"
        with tarfile.open(tar_tmp, "w:gz") as tf:
            tf.add(manifest_path, arcname="manifest.json", recursive=False)
            for arcname in sorted(files_manifest):
                tf.add(_safe_child(payload_dir, arcname), arcname=arcname, recursive=False)

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"muse7_capsule_{ts}.muse7capsule.enc" if encrypt else f"muse7_capsule_{ts}.tar.gz"
        if output_path is not None:
            cand = Path(output_path).resolve()
            final_out = cand / default_name if cand.is_dir() else cand
        else:
            final_out = config.your_files_dir.resolve() / default_name

        if encrypt:
            enc_tmp = staging_dir / "capsule.muse7capsule.enc"
            _encrypt_bytes_openssl(tar_tmp, enc_tmp, str(passphrase))
            artifact_tmp = enc_tmp
        else:
            artifact_tmp = tar_tmp

        artifact_sha256 = _sha256_file(artifact_tmp)
        artifact_bytes = artifact_tmp.stat().st_size
        _atomic_copy_file(artifact_tmp, final_out, mode=0o600)

        sha_path = Path(f"{final_out}.sha256")
        _atomic_write_bytes(sha_path, f"{artifact_sha256}  {final_out.name}\n".encode("utf-8"), mode=0o600)

        return {
            "ok": True,
            "capsule_path": str(final_out),
            "sha256_path": str(sha_path),
            "sha256": artifact_sha256,
            "encrypted": bool(encrypt),
            "redacted_secrets": bool(redact_secrets),
            "redacted_count": redacted_count,
            "file_count": len(files_manifest),
            "bytes": artifact_bytes,
            "manifest": manifest,
        }
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)


def _verify_sidecar_if_present(capsule_path: Path) -> bool:
    sha_path = Path(f"{capsule_path}.sha256")
    if not sha_path.is_file():
        return False
    raw = sha_path.read_text(encoding="utf-8").strip()
    expected = raw.split()[0].lower() if raw else ""
    if not expected:
        raise ValueError(f"Empty SHA-256 sidecar file: {sha_path}")
    actual = _sha256_file(capsule_path).lower()
    if not hmac.compare_digest(actual, expected):
        raise ValueError("Capsule SHA-256 sidecar checksum mismatch")
    return True


def _validate_and_extract_tar(tar_path: Path, extract_dir: Path) -> Dict[str, Any]:
    with tarfile.open(tar_path, "r:gz") as tf:
        members = tf.getmembers()
        if len(members) > MAX_TAR_MEMBERS:
            raise ValueError(f"Capsule member count {len(members)} exceeds MAX_TAR_MEMBERS ({MAX_TAR_MEMBERS})")

        total_size = 0
        seen_files: Set[str] = set()
        for m in members:
            raw_name = m.name
            if not raw_name or raw_name.startswith("/") or "\\" in raw_name:
                raise ValueError(f"Unsafe capsule member path rejected: {raw_name!r}")
            parts = Path(raw_name).parts
            if ".." in parts:
                raise ValueError(f"Path traversal in capsule member rejected: {raw_name!r}")
            if m.issym() or m.islnk():
                raise ValueError(f"Symlink/hardlink member rejected: {raw_name!r}")
            if m.isdev() or m.isfifo() or m.ischr() or m.isblk():
                raise ValueError(f"Device/FIFO member rejected: {raw_name!r}")
            if not (m.isreg() or m.isdir()):
                raise ValueError(f"Unsupported non-regular member type rejected: {raw_name!r}")

            if m.isreg():
                if m.size < 0:
                    raise ValueError(f"Negative member size rejected: {raw_name!r}")
                total_size += m.size
                if total_size > MAX_UNCOMPRESSED_BYTES:
                    raise ValueError(
                        f"Capsule uncompressed size exceeds MAX_UNCOMPRESSED_BYTES ({MAX_UNCOMPRESSED_BYTES})"
                    )
                norm = Path(raw_name).as_posix()
                while norm.startswith("./"):
                    norm = norm[2:]
                if norm in seen_files:
                    raise ValueError(f"Duplicate capsule archive member rejected: {norm!r}")
                if norm != "manifest.json" and not norm.startswith(("db/", "home/", "data/")):
                    raise ValueError(f"Unlisted capsule archive path rejected: {norm!r}")
                seen_files.add(norm)

        extract_dir.mkdir(parents=True, exist_ok=True)
        tf.extractall(extract_dir, filter="data")

    manifest_path = extract_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("Capsule missing manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Invalid manifest.json structure")
    schema_ver = manifest.get("capsule_schema_version")
    if isinstance(schema_ver, bool) or not isinstance(schema_ver, int) or schema_ver != CAPSULE_SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported capsule_schema_version: {schema_ver!r}"
        )
    raw_db_ver = manifest.get("db_user_version", 0)
    if raw_db_ver is None:
        db_ver = 0
    elif isinstance(raw_db_ver, bool) or not isinstance(raw_db_ver, int) or raw_db_ver < 0:
        raise ValueError(f"Invalid db_user_version: {raw_db_ver!r}")
    else:
        db_ver = raw_db_ver
    if db_ver > SCHEMA_VERSION:
        raise ValueError(
            f"Capsule db_user_version ({db_ver}) exceeds supported SCHEMA_VERSION ({SCHEMA_VERSION})"
        )

    manifest_files = manifest.get("files")
    if not isinstance(manifest_files, dict):
        raise ValueError("Manifest 'files' must be an object")

    archive_payload_files = seen_files - {"manifest.json"}
    if set(manifest_files.keys()) != archive_payload_files:
        raise ValueError("Manifest file list does not match archive contents")

    for arcname, meta in manifest_files.items():
        if not isinstance(meta, dict):
            raise ValueError(f"Invalid manifest entry for {arcname!r}")
        fp = _safe_child(extract_dir, arcname)
        if not fp.is_file():
            raise ValueError(f"Missing extracted file for {arcname!r}")
        meta_bytes = meta.get("bytes", -1)
        if isinstance(meta_bytes, bool) or not isinstance(meta_bytes, int) or fp.stat().st_size != meta_bytes:
            raise ValueError(f"Byte size mismatch for {arcname!r}")
        actual_sha = _sha256_file(fp)
        if not hmac.compare_digest(actual_sha, str(meta.get("sha256") or "")):
            raise ValueError(f"SHA-256 verification failed for {arcname!r}")

    return manifest


def _prepare_verified_extract(
    capsule_path: Path,
    staging_dir: Path,
    passphrase: Optional[str] = None,
) -> Tuple[Dict[str, Any], Path, bool, bool]:
    resolved = Path(capsule_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Capsule file not found: {resolved}")

    sha_verified = _verify_sidecar_if_present(resolved)
    encrypted = _is_encrypted_capsule_file(resolved)
    if encrypted:
        tar_path = staging_dir / "decrypted.tar.gz"
        _decrypt_file_openssl(resolved, tar_path, passphrase)
    else:
        tar_path = resolved

    extract_dir = staging_dir / "extracted"
    manifest = _validate_and_extract_tar(tar_path, extract_dir)
    return manifest, extract_dir, encrypted, sha_verified


def inspect_capsule(
    capsule_path: Path,
    config: Optional[Muse7Config] = None,
    passphrase: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate capsule integrity and return manifest/inventory summary without modifying target state."""
    eff_cfg = config if config is not None else load_config()
    eff_cfg.ensure_runtime_dirs()
    staging_dir = eff_cfg.tmp_dir / f"capsule_inspect_{os.getpid()}_{secrets.token_hex(4)}"
    staging_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(staging_dir, 0o700)
    try:
        manifest, extract_dir, encrypted, sha_verified = _prepare_verified_extract(
            capsule_path, staging_dir, passphrase=passphrase
        )
        chars_dir = extract_dir / "data" / "characters"
        skills_dir = extract_dir / "data" / "skills"
        home_dir = extract_dir / "home"
        char_slugs = sorted(d.name for d in chars_dir.iterdir() if d.is_dir()) if chars_dir.is_dir() else []
        skill_slugs = sorted(d.name for d in skills_dir.iterdir() if d.is_dir()) if skills_dir.is_dir() else []
        home_files = sorted(f.name for f in home_dir.iterdir() if f.is_file()) if home_dir.is_dir() else []
        return {
            "ok": True,
            "capsule_path": str(Path(capsule_path).resolve()),
            "encrypted": encrypted,
            "sha256_verified": sha_verified,
            "file_count": len(manifest.get("files") or {}),
            "characters": char_slugs,
            "user_skills": skill_slugs,
            "home_files": home_files,
            "has_db": (extract_dir / "db" / "muse7.db").is_file(),
            "manifest": manifest,
        }
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)


def _compute_apply_plan(
    config: Muse7Config,
    eff_home: Path,
    extract_dir: Path,
) -> Tuple[Dict[str, Any], Dict[str, List[str]]]:
    staged_db = extract_dir / "db" / "muse7.db"
    db_rows = 0
    if staged_db.is_file():
        with closing(sqlite3.connect(str(staged_db))) as conn:
            tables = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
            }
            if "memory_entries" in tables:
                db_rows = int(conn.execute("SELECT COUNT(*) FROM memory_entries;").fetchone()[0])

    cap_home_dir = extract_dir / "home"
    home_files = sorted(f.name for f in cap_home_dir.iterdir() if f.is_file()) if cap_home_dir.is_dir() else []

    cap_chars_dir = extract_dir / "data" / "characters"
    cap_chars = (
        sorted(d.name for d in cap_chars_dir.iterdir() if d.is_dir() and _SAFE_SLUG_RE.match(d.name))
        if cap_chars_dir.is_dir()
        else []
    )
    char_collisions = [
        slug for slug in cap_chars if (config.characters_dir / slug).exists()
    ]

    cap_skills_dir = extract_dir / "data" / "skills"
    cap_skills = (
        sorted(d.name for d in cap_skills_dir.iterdir() if d.is_dir() and _SAFE_SLUG_RE.match(d.name))
        if cap_skills_dir.is_dir()
        else []
    )
    skill_collisions = [
        slug for slug in cap_skills if (config.user_skills_dir / slug).exists()
    ]

    would_apply = {
        "has_db": staged_db.is_file(),
        "db_memory_entries": db_rows,
        "home_files": home_files,
        "characters": cap_chars,
        "user_skills": cap_skills,
        "has_onboarding": (extract_dir / "data" / "onboarding.json").is_file(),
        "has_custom_catalog": (extract_dir / "data" / "custom_catalog.json").is_file(),
        "target_home_dir": str(eff_home),
    }
    collisions = {
        "characters": char_collisions,
        "user_skills": skill_collisions,
    }
    return would_apply, collisions


def _create_pre_import_snapshot(config: Muse7Config, eff_home: Path, ts: str) -> Tuple[Path, Dict[str, Any]]:
    backup_dir = config.backups_dir / f"pre_capsule_import_{ts}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(backup_dir, 0o700)

    meta: Dict[str, Any] = {
        "had_db": config.db_path.is_file(),
        "had_onboarding": config.onboarding_state_path.is_file(),
        "had_custom_catalog": config.custom_catalog_path.is_file(),
        "had_characters": config.characters_dir.is_dir(),
        "had_user_skills": config.user_skills_dir.is_dir(),
        "existing_home_files": [],
    }

    if meta["had_db"]:
        _sqlite_backup(config.db_path, backup_dir / "muse7.db")
    if meta["had_onboarding"]:
        _atomic_copy_file(config.onboarding_state_path, backup_dir / "onboarding.json", mode=0o600)
    if meta["had_custom_catalog"]:
        _atomic_copy_file(config.custom_catalog_path, backup_dir / "custom_catalog.json", mode=0o600)
    if meta["had_characters"]:
        shutil.copytree(config.characters_dir, backup_dir / "characters", dirs_exist_ok=True)
    if meta["had_user_skills"]:
        shutil.copytree(config.user_skills_dir, backup_dir / "skills", dirs_exist_ok=True)

    home_bkp = backup_dir / "home"
    home_bkp.mkdir(parents=True, exist_ok=True)
    for fname in TARGET_FILES:
        fp = eff_home / fname
        if fp.is_file():
            meta["existing_home_files"].append(fname)
            _atomic_copy_file(fp, home_bkp / fname, mode=0o600)

    return backup_dir, meta


def _rollback_from_snapshot(config: Muse7Config, eff_home: Path, backup_dir: Path, meta: Dict[str, Any]) -> None:
    if meta["had_db"] and (backup_dir / "muse7.db").is_file():
        _remove_sqlite_sidecars(config.db_path)
        _sqlite_backup(backup_dir / "muse7.db", config.db_path)
    elif not meta["had_db"] and config.db_path.exists():
        _remove_sqlite_sidecars(config.db_path)
        config.db_path.unlink()

    if meta["had_onboarding"] and (backup_dir / "onboarding.json").is_file():
        _atomic_copy_file(backup_dir / "onboarding.json", config.onboarding_state_path, mode=0o600)
    elif not meta["had_onboarding"] and config.onboarding_state_path.exists():
        config.onboarding_state_path.unlink()

    if meta["had_custom_catalog"] and (backup_dir / "custom_catalog.json").is_file():
        _atomic_copy_file(backup_dir / "custom_catalog.json", config.custom_catalog_path, mode=0o600)
    elif not meta["had_custom_catalog"] and config.custom_catalog_path.exists():
        config.custom_catalog_path.unlink()

    if config.characters_dir.exists():
        shutil.rmtree(config.characters_dir)
    if meta["had_characters"] and (backup_dir / "characters").is_dir():
        shutil.copytree(backup_dir / "characters", config.characters_dir)

    if config.user_skills_dir.exists():
        shutil.rmtree(config.user_skills_dir)
    if meta["had_user_skills"] and (backup_dir / "skills").is_dir():
        shutil.copytree(backup_dir / "skills", config.user_skills_dir)

    existing_home = set(meta.get("existing_home_files") or [])
    for fname in TARGET_FILES:
        dst = eff_home / fname
        bkp = backup_dir / "home" / fname
        if fname in existing_home and bkp.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(bkp.read_text(encoding="utf-8"), encoding="utf-8")
        elif fname not in existing_home and dst.exists():
            dst.unlink()


def _merge_database(staged_db: Path, target_db: Path) -> int:
    ensure_schema(target_db)
    inserted = 0
    with closing(sqlite3.connect(str(staged_db))) as src_conn:
        src_conn.row_factory = sqlite3.Row
        src_tables = {
            r["name"] for r in src_conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        }
        with closing(connect_db(target_db)) as dst_conn:
            if "memory_entries" in src_tables:
                existing_pairs = {
                    (str(r["category"]), str(r["content"]))
                    for r in dst_conn.execute("SELECT category, content FROM memory_entries;").fetchall()
                }
                existing_ids = {
                    str(r["entry_id"])
                    for r in dst_conn.execute("SELECT entry_id FROM memory_entries;").fetchall()
                }
                src_rows = src_conn.execute(
                    "SELECT entry_id, category, content, metadata_json, timestamp, expires_at, status "
                    "FROM memory_entries;"
                ).fetchall()
                for row in src_rows:
                    pair = (str(row["category"]), str(row["content"]))
                    if pair in existing_pairs:
                        continue
                    eid = str(row["entry_id"])
                    if eid in existing_ids:
                        eid = f"mem_{int(time.time() * 1000)}_{secrets.token_hex(4)}"
                    dst_conn.execute(
                        """
                        INSERT INTO memory_entries (entry_id, category, content, metadata_json, timestamp, expires_at, status)
                        VALUES (?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            eid,
                            row["category"],
                            row["content"],
                            row["metadata_json"],
                            row["timestamp"],
                            row["expires_at"],
                            row["status"],
                        ),
                    )
                    existing_pairs.add(pair)
                    existing_ids.add(eid)
                    inserted += 1

            if "session_summaries" in src_tables:
                existing_sids = {
                    str(r["session_id"])
                    for r in dst_conn.execute("SELECT session_id FROM session_summaries;").fetchall()
                }
                for srow in src_conn.execute(
                    "SELECT session_id, summary_text, created_at FROM session_summaries;"
                ).fetchall():
                    sid = str(srow["session_id"])
                    if sid in existing_sids:
                        continue
                    dst_conn.execute(
                        "INSERT INTO session_summaries (session_id, summary_text, created_at) VALUES (?, ?, ?);",
                        (sid, srow["summary_text"], srow["created_at"]),
                    )
                    existing_sids.add(sid)

            dst_conn.commit()
    return inserted


def _merge_custom_catalog(staged_cat: Path, target_cat: Path) -> None:
    src = json.loads(staged_cat.read_text(encoding="utf-8"))
    if not isinstance(src, dict):
        return
    dst: Dict[str, Any] = {}
    if target_cat.is_file():
        loaded = json.loads(target_cat.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            dst = loaded

    for kind in ("wardrobe", "location", "weather", "twist"):
        dst_rows = list(dst.get(kind) or []) if isinstance(dst.get(kind), list) else []
        seen_ids = {str(item.get("id")) for item in dst_rows if isinstance(item, dict) and item.get("id")}
        for item in src.get(kind) or []:
            if not isinstance(item, dict):
                continue
            iid = str(item.get("id") or "")
            if iid and iid not in seen_ids:
                dst_rows.append(item)
                seen_ids.add(iid)
        dst[kind] = dst_rows

    _atomic_write_bytes(target_cat, (json.dumps(dst, indent=2, ensure_ascii=False) + "\n").encode("utf-8"), mode=0o600)


def _apply_extracted_capsule(
    config: Muse7Config,
    eff_home: Path,
    extract_dir: Path,
    mode: str,
) -> Dict[str, Any]:
    applied_collisions: Dict[str, List[str]] = {"characters": [], "user_skills": []}
    merged_memory_rows = 0

    staged_db = extract_dir / "db" / "muse7.db"
    if staged_db.is_file():
        if mode == "replace":
            _remove_sqlite_sidecars(config.db_path)
            _sqlite_backup(staged_db, config.db_path)
        else:
            merged_memory_rows = _merge_database(staged_db, config.db_path)

    eff_home.mkdir(parents=True, exist_ok=True)
    for fname in TARGET_FILES:
        cap_md = extract_dir / "home" / fname
        cap_prose = strip_managed_blocks(cap_md.read_text(encoding="utf-8")).strip() if cap_md.is_file() else ""
        target_md = eff_home / fname
        local_prose = strip_managed_blocks(target_md.read_text(encoding="utf-8")).strip() if target_md.is_file() else ""

        if mode == "replace":
            target_md.write_text(f"{cap_prose}\n" if cap_prose else "", encoding="utf-8")
        else:
            if cap_prose and cap_prose not in local_prose:
                combined = f"{local_prose}\n\n{cap_prose}\n" if local_prose else f"{cap_prose}\n"
                target_md.write_text(combined, encoding="utf-8")
            elif not target_md.exists() and local_prose:
                target_md.write_text(f"{local_prose}\n", encoding="utf-8")

    wire_res = wire_home_files(
        home_dir=eff_home,
        muse7_home=config.home,
        data_dir=config.data_dir,
        install_shim=False,
    )
    if wire_res.get("status") == "ERROR":
        raise RuntimeError(f"Destination home wiring failed: {wire_res}")

    staged_chars = extract_dir / "data" / "characters"
    if mode == "replace" and config.characters_dir.exists():
        shutil.rmtree(config.characters_dir)
    if staged_chars.is_dir():
        config.characters_dir.mkdir(parents=True, exist_ok=True)
        for char_src in sorted(staged_chars.iterdir()):
            if not char_src.is_dir() or not _SAFE_SLUG_RE.match(char_src.name):
                continue
            char_dst = _safe_child(config.characters_dir, char_src.name)
            if mode == "merge" and char_dst.exists():
                applied_collisions["characters"].append(char_src.name)
                continue
            char_dst.mkdir(parents=True, exist_ok=True)
            os.chmod(char_dst, 0o700)
            _copy_filtered_tree(char_src, char_dst, redact_md=False)
            for child in char_dst.iterdir():
                if child.is_file() and child.name.startswith("s00."):
                    os.chmod(child, 0o600)

    staged_cat = extract_dir / "data" / "custom_catalog.json"
    if staged_cat.is_file():
        if mode == "replace" or not config.custom_catalog_path.is_file():
            _atomic_copy_file(staged_cat, config.custom_catalog_path, mode=0o600)
        else:
            _merge_custom_catalog(staged_cat, config.custom_catalog_path)

    staged_onb = extract_dir / "data" / "onboarding.json"
    if staged_onb.is_file():
        if mode == "replace" or not config.onboarding_state_path.is_file():
            _atomic_copy_file(staged_onb, config.onboarding_state_path, mode=0o600)

    staged_skills = extract_dir / "data" / "skills"
    if mode == "replace" and config.user_skills_dir.exists():
        shutil.rmtree(config.user_skills_dir)
    if staged_skills.is_dir():
        config.user_skills_dir.mkdir(parents=True, exist_ok=True)
        for skill_src in sorted(staged_skills.iterdir()):
            if not skill_src.is_dir() or not _SAFE_SLUG_RE.match(skill_src.name):
                continue
            skill_dst = _safe_child(config.user_skills_dir, skill_src.name)
            if mode == "merge" and skill_dst.exists():
                applied_collisions["user_skills"].append(skill_src.name)
                continue
            _copy_filtered_tree(skill_src, skill_dst, redact_md=False)

    ensure_schema(config.db_path)
    SkillRouter(config.db_path, config.synonyms_path).build_index(
        config.skills_dir, config.user_skills_dir, config.catalog_path
    )
    blocked = config.autonomy.get("blocked_capabilities", ["media.generate_video"])
    CapabilityRegistry(config.db_path).probe_all(
        config.skills_dir, config.connectors_dir, blocked_names=blocked, user_skills_dir=config.user_skills_dir
    )

    return {
        "merged_memory_rows": merged_memory_rows,
        "collisions": applied_collisions,
        "home_wiring_status": wire_res.get("status"),
    }


def import_capsule(
    config: Muse7Config,
    home_dir: Optional[Path],
    capsule_path: Path,
    mode: str = "dry-run",
    passphrase: Optional[str] = None,
) -> Dict[str, Any]:
    """Verify, pre-validate, snapshot target state, and import a migration capsule with atomic rollback."""
    if mode not in ("dry-run", "merge", "replace"):
        raise ValueError(f"Invalid capsule import mode {mode!r}; expected dry-run, merge, or replace")

    config.ensure_runtime_dirs()
    eff_home = Path(home_dir).resolve() if home_dir is not None else Path.home().resolve()
    staging_dir = config.tmp_dir / f"capsule_import_{os.getpid()}_{secrets.token_hex(4)}"
    staging_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(staging_dir, 0o700)

    try:
        manifest, extract_dir, encrypted, sha_verified = _prepare_verified_extract(
            capsule_path, staging_dir, passphrase=passphrase
        )
        would_apply, collisions = _compute_apply_plan(config, eff_home, extract_dir)

        if mode == "dry-run":
            return {
                "ok": True,
                "mode": "dry-run",
                "encrypted": encrypted,
                "sha256_verified": sha_verified,
                "would_apply": would_apply,
                "collisions": collisions,
                "manifest": manifest,
            }

        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_dir, snapshot_meta = _create_pre_import_snapshot(config, eff_home, ts)
        try:
            apply_res = _apply_extracted_capsule(config, eff_home, extract_dir, mode=mode)
        except Exception as exc:
            _LOGGER.warning("Capsule import failed; rolling back from %s: %s", backup_dir, exc)
            _rollback_from_snapshot(config, eff_home, backup_dir, snapshot_meta)
            raise RuntimeError(
                f"Capsule import failed and rolled back cleanly (rolled_back=True): {exc}"
            ) from exc

        return {
            "ok": True,
            "mode": mode,
            "encrypted": encrypted,
            "sha256_verified": sha_verified,
            "backup_dir": str(backup_dir),
            "applied": would_apply,
            "collisions": apply_res["collisions"],
            "merged_memory_rows": apply_res["merged_memory_rows"],
            "home_wiring_status": apply_res["home_wiring_status"],
            "manifest": manifest,
        }
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)
