"""Artifact Inspector & Diagnostic Blueprint Generator."""
import hashlib
import json
import logging
import math
import os
from pathlib import Path
from typing import Any, Dict, List


def shannon_entropy(data: bytes) -> float:
    """Compute Shannon entropy of byte sequence (0.0 to 8.0)."""
    if not data:
        return 0.0
    entropy = 0.0
    length = len(data)
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    for count in counts:
        if count > 0:
            p = count / length
            entropy -= p * math.log2(p)
    return round(entropy, 3)


def inspect_artifact(target: Path, max_files: int = 500) -> Dict[str, Any]:
    """Inspect target (file or directory) and return ReusableBlueprint JSON."""
    path = Path(target)
    if not path.exists():
        raise FileNotFoundError(f"Target path does not exist: {path}")

    size_bytes = 0
    sha256_hash = hashlib.sha256()

    if path.is_file():
        size_bytes = path.stat().st_size
        chunk_sample = bytearray()
        sample_limit = 1024 * 1024
        read_total = 0
        with open(path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                sha256_hash.update(chunk)
                if read_total < sample_limit:
                    take = min(len(chunk), sample_limit - read_total)
                    chunk_sample.extend(chunk[:take])
                    read_total += take
        entropy = shannon_entropy(bytes(chunk_sample))
    else:
        all_bytes_sample = bytearray()
        sample_limit = 1024 * 1024
        sample_total = 0
        count = 0
        for root, _, files in os.walk(path):
            for file in files:
                if count >= max_files:
                    break
                fp = Path(root) / file
                if not fp.is_file():
                    continue
                try:
                    st_size = fp.stat().st_size
                    size_bytes += st_size
                    with open(fp, "rb") as f:
                        while True:
                            chunk = f.read(65536)
                            if not chunk:
                                break
                            sha256_hash.update(chunk)
                            if sample_total < sample_limit:
                                take = min(len(chunk), sample_limit - sample_total)
                                all_bytes_sample.extend(chunk[:take])
                                sample_total += take
                    count += 1
                except Exception as exc:
                    logging.getLogger(__name__).debug("Skipping unreadable file %s: %s", fp, exc)
        entropy = shannon_entropy(bytes(all_bytes_sample[:sample_limit]))

    sha256_hex = sha256_hash.hexdigest()
    kind = "file" if path.is_file() else "directory"
    details: Dict[str, Any] = {}
    diagnostics: List[str] = []

    if path.is_file():
        suffix = path.suffix.lower()
        if suffix == ".py":
            import ast

            kind = "python_source"
            try:
                code_text = path.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(code_text)
                imports = []
                functions = []
                classes = []
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for n in node.names:
                            imports.append(n.name)
                    elif isinstance(node, ast.ImportFrom):
                        if node.module:
                            imports.append(node.module)
                    elif isinstance(node, ast.FunctionDef):
                        functions.append(node.name)
                    elif isinstance(node, ast.ClassDef):
                        classes.append(node.name)
                loc = len(code_text.splitlines())
                details = {
                    "loc": loc,
                    "imports": sorted(list(set(imports))),
                    "functions": functions,
                    "classes": classes,
                }
            except Exception as e:
                diagnostics.append(f"AST parse error: {e}")

        elif suffix in [".zip", ".apk", ".jar"]:
            import zipfile

            kind = "archive"
            try:
                with zipfile.ZipFile(path, "r") as zf:
                    namelist = zf.namelist()
                    total_uncomp = sum(info.file_size for info in zf.infolist())
                    if size_bytes > 0 and (total_uncomp / size_bytes) > 50.0:
                        diagnostics.append("WARNING: High compression ratio detected (potential zip-bomb).")

                    has_manifest = "AndroidManifest.xml" in namelist
                    has_dex = any(n.endswith(".dex") for n in namelist)
                    has_meta = any(n.startswith("META-INF/") for n in namelist)

                    details = {
                        "file_count": len(namelist),
                        "total_uncompressed_bytes": total_uncomp,
                        "manifest_xml": has_manifest,
                        "classes_dex": has_dex,
                        "meta_inf": has_meta,
                        "sample_files": namelist[:20],
                    }
            except Exception as e:
                diagnostics.append(f"Archive inspection error: {e}")

        elif suffix == ".csv":
            import csv

            kind = "csv_dataset"
            try:
                with path.open("r", encoding="utf-8", errors="replace") as f:
                    reader = csv.reader(f)
                    rows = list(reader)
                    row_count = len(rows)
                    header = rows[0] if row_count > 0 else []
                    col_count = len(header)
                    details = {
                        "row_count": row_count,
                        "column_count": col_count,
                        "columns": header,
                    }
            except Exception as e:
                diagnostics.append(f"CSV inspection error: {e}")

        elif suffix == ".json":
            kind = "json_dataset"
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                details = {
                    "type": type(data).__name__,
                    "keys": list(data.keys()) if isinstance(data, dict) else f"length={len(data)}",
                }
            except Exception as e:
                diagnostics.append(f"JSON parse error: {e}")

        else:
            try:
                fb = path.read_bytes()
                magic = fb[:8].hex()
                details["magic_hex"] = magic
                if magic.startswith("504b0304"):
                    details["detected_magic"] = "ZIP Archive"
                elif magic.startswith("7f454c46"):
                    details["detected_magic"] = "ELF Executable"
                elif magic.startswith("4d5a"):
                    details["detected_magic"] = "PE Executable"
                elif magic.startswith("25504446"):
                    details["detected_magic"] = "PDF Document"
                elif magic.startswith("89504e47"):
                    details["detected_magic"] = "PNG Image"
                elif magic.startswith("53514c697465"):
                    details["detected_magic"] = "SQLite Database"

                ascii_strings = []
                current = bytearray()
                for b in fb:
                    if 32 <= b <= 126:
                        current.append(b)
                    else:
                        if len(current) >= 5:
                            ascii_strings.append(current.decode("ascii", errors="ignore"))
                            if len(ascii_strings) >= 100:
                                break
                        current = bytearray()
                details["ascii_strings_sample"] = ascii_strings
            except Exception as e:
                diagnostics.append(f"Binary inspection error: {e}")
    else:
        ext_counts: Dict[str, int] = {}
        file_count = 0
        for root, _, files in os.walk(path):
            for file in files:
                if file_count >= max_files:
                    break
                ext = Path(file).suffix.lower()
                ext_counts[ext] = ext_counts.get(ext, 0) + 1
                file_count += 1
        details = {
            "total_files_scanned": file_count,
            "extension_distribution": ext_counts,
        }

    summary = f"Inspected {kind} '{path.name}', size={size_bytes} bytes, entropy={entropy}."

    return {
        "schema_version": "Muse7-Blueprint-1.0",
        "target": str(path.resolve()),
        "kind": kind,
        "size_bytes": size_bytes,
        "sha256": sha256_hex,
        "entropy": entropy,
        "summary": summary,
        "details": details,
        "diagnostics": diagnostics,
    }
