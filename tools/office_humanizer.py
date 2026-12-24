"""Office & Academic Humanizer Analysis Tool (Zero-Dep, Read-Only)."""
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict

from tools.unslop import scan_unslop


def extract_text(path: Path) -> Dict[str, Any]:
    """Extract text from DOCX, PPTX, XLSX, PDF, TXT, or MD files cleanly."""
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(f"File not found: {target}")

    suffix = target.suffix.lower()
    text = ""
    metadata: Dict[str, Any] = {"format": suffix}

    if suffix == ".txt" or suffix == ".md":
        text = target.read_text(encoding="utf-8", errors="replace")
    elif suffix == ".docx":
        import xml.etree.ElementTree as ET
        import zipfile

        try:
            with zipfile.ZipFile(target, "r") as zf:
                if "word/document.xml" in zf.namelist():
                    info = zf.getinfo("word/document.xml")
                    if info.file_size > 20 * 1024 * 1024:
                        raise ValueError("Oversized document.xml entry (>20MB) in zip archive.")
                    xml_content = zf.read(info)
                    root = ET.fromstring(xml_content)
                    texts = []
                    for elem in root.iter():
                        if elem.tag.endswith("t") and elem.text:
                            texts.append(elem.text)
                    text = "\n".join(texts)
                    metadata["extracted_paragraphs"] = len(texts)
        except Exception as e:
            metadata["error"] = str(e)
    elif suffix == ".pptx":
        import xml.etree.ElementTree as ET
        import zipfile

        try:
            with zipfile.ZipFile(target, "r") as zf:
                slide_texts = []
                for name in zf.namelist():
                    if name.startswith("ppt/slides/slide") and name.endswith(".xml"):
                        info = zf.getinfo(name)
                        if info.file_size > 20 * 1024 * 1024:
                            continue
                        xml_content = zf.read(info)
                        root = ET.fromstring(xml_content)
                        for elem in root.iter():
                            if elem.tag.endswith("t") and elem.text:
                                slide_texts.append(elem.text)
                text = "\n".join(slide_texts)
                metadata["slides_scanned"] = len(slide_texts)
        except Exception as e:
            metadata["error"] = str(e)
    elif suffix == ".xlsx":
        import xml.etree.ElementTree as ET
        import zipfile

        try:
            with zipfile.ZipFile(target, "r") as zf:
                sheet_texts = []
                if "xl/sharedStrings.xml" in zf.namelist():
                    info = zf.getinfo("xl/sharedStrings.xml")
                    if info.file_size <= 20 * 1024 * 1024:
                        xml_content = zf.read(info)
                        root = ET.fromstring(xml_content)
                        for elem in root.iter():
                            if elem.tag.endswith("t") and elem.text:
                                sheet_texts.append(elem.text)
                text = "\n".join(sheet_texts)
                metadata["shared_strings_count"] = len(sheet_texts)
        except Exception as e:
            metadata["error"] = str(e)
    elif suffix == ".pdf":
        pdftotext_bin = shutil.which("pdftotext")
        if pdftotext_bin:
            try:
                res = subprocess.run([pdftotext_bin, str(target), "-"], capture_output=True, text=True, timeout=15)
                if res.returncode == 0:
                    text = res.stdout
                else:
                    metadata["error"] = res.stderr
            except Exception as e:
                metadata["error"] = str(e)
        else:
            metadata["status"] = "UNAVAILABLE_DEPENDENCY"
            metadata["message"] = "pdftotext not available on PATH for PDF extraction."
    else:
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except Exception:
            text = ""

    return {
        "text": text,
        "metadata": metadata,
    }


def analyze_humanizer(text: str) -> Dict[str, Any]:
    """Analyze text for AI tells (ID & EN), readability metrics, and suggestions."""
    if not text:
        return {
            "word_count": 0,
            "sentence_count": 0,
            "avg_sentence_len": 0.0,
            "ttr": 0.0,
            "ai_tell_score": 0,
            "ai_tells_found": [],
            "findings": [],
            "suggestions": ["Text is empty."],
        }

    words = re.findall(r"\b\w+\b", text.lower())
    word_count = len(words)
    sentences = re.split(r"[.!?]+", text)
    sentences = [s.strip() for s in sentences if len(s.strip()) > 0]
    sentence_count = len(sentences)

    avg_sentence_len = round(word_count / max(1, sentence_count), 2)
    unique_words = len(set(words))
    ttr = round(unique_words / max(1, word_count), 3)

    ai_patterns = [
        (re.compile(r"\bdelve\b", re.IGNORECASE), "AI-tell word 'delve'"),
        (re.compile(r"\btapestry\b", re.IGNORECASE), "AI-tell word 'tapestry'"),
        (re.compile(r"\btestament\b", re.IGNORECASE), "AI-tell word 'testament'"),
        (re.compile(r"\bit is worth noting\b", re.IGNORECASE), "AI cliche 'it is worth noting'"),
        (re.compile(r"\bnot only \b.*\b but also\b", re.IGNORECASE), "AI contrast formula 'not only X, but also Y'"),
        (re.compile(r"\bperlu dicatat\b", re.IGNORECASE), "AI-tell phrase 'perlu dicatat'"),
        (re.compile(r"\bdapat disimpulkan\b", re.IGNORECASE), "AI-tell phrase 'dapat disimpulkan'"),
        (re.compile(r"\bdi era digital\b", re.IGNORECASE), "AI cliche 'di era digital'"),
        (re.compile(r"\btidak hanya\b.*\bmelainkan juga\b", re.IGNORECASE), "AI-tell formula 'tidak hanya X melainkan juga Y'"),
        (re.compile(r"—"), "Em-dash usage"),
        (re.compile(r"\*\*[A-Z][a-zA-Z\s]+:\*\*"), "Bold-colon lead-in"),
    ]

    tells_found = []
    for pat, desc in ai_patterns:
        matches = pat.findall(text)
        if matches:
            tells_found.append(
                {
                    "pattern": desc,
                    "count": len(matches) if isinstance(matches, list) else 1,
                }
            )

    findings = scan_unslop(text, severity="ERROR")
    for item in findings:
        tells_found.append(
            {
                "pattern": f"{item['rule_id']}: {item['matched_span']}",
                "count": 1,
                "rule_id": item["rule_id"],
                "matched_span": item["matched_span"],
                "fix_hint": item["fix_hint"],
                "severity": item["severity"],
            }
        )

    total_tells = sum(t["count"] for t in tells_found)
    ai_tell_score = min(100, int(total_tells * 12.5 + (1.0 - ttr) * 20.0))

    suggestions = []
    if findings:
        first = findings[0]
        suggestions.append(
            f"{first['rule_id']} matched {first['matched_span']!r}. {first['fix_hint']}"
        )
    if ai_tell_score >= 40:
        suggestions.append("High AI-tell density detected. Replace generic transition formulas with direct assertions.")
    if ttr < 0.4:
        suggestions.append("Low Vocabulary Richness (TTR). Diversify vocabulary and reduce repetitive word usage.")
    if avg_sentence_len > 25:
        suggestions.append("Sentences are lengthy. Break down complex clauses for improved readability.")
    if not suggestions:
        suggestions.append("Text exhibits natural human stylistic flow and good lexical variety.")

    return {
        "word_count": word_count,
        "sentence_count": sentence_count,
        "avg_sentence_len": avg_sentence_len,
        "ttr": ttr,
        "ai_tell_score": ai_tell_score,
        "ai_tells_found": tells_found,
        "findings": findings,
        "suggestions": suggestions,
    }


def humanize_file(path: Path) -> Dict[str, Any]:
    """Extract text from file and analyze humanizer metrics (read-only)."""
    extracted = extract_text(Path(path))
    if "error" in extracted.get("metadata", {}) and not extracted["text"]:
        return {
            "path": str(path),
            "status": "ERROR",
            "metadata": extracted["metadata"],
        }
    analysis = analyze_humanizer(extracted["text"])
    return {
        "path": str(path),
        "status": "SUCCESS",
        "metadata": extracted["metadata"],
        "analysis": analysis,
    }
