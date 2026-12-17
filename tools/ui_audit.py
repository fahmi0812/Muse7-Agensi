"""UI Audit tool for Muse7-Agency: static HTML/CSS/DESIGN.md analysis and visual QA checklist."""
import html.parser
from pathlib import Path
from typing import Any, Dict, List


class UIParser(html.parser.HTMLParser):
    """HTML structural parser for semantic landmarks, headings, meta tags, and slop copy."""

    def __init__(self):
        super().__init__()
        self.tags_found: List[str] = []
        self.headings: List[str] = []
        self.has_viewport = False
        self.has_lang = False
        self.images_without_alt = 0
        self.inline_style_count = 0
        self.generic_slop_detected = False

    def handle_starttag(self, tag: str, attrs: List[tuple]) -> None:
        self.tags_found.append(tag.lower())
        attr_dict = dict(attrs)

        if tag.lower() in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.headings.append(tag.lower())

        if tag.lower() == "html":
            if "lang" in attr_dict:
                self.has_lang = True

        if tag.lower() == "meta":
            if (attr_dict.get("name") or "").lower() == "viewport":
                self.has_viewport = True

        if tag.lower() == "img":
            alt_val = attr_dict.get("alt")
            if not alt_val or not alt_val.strip():
                self.images_without_alt += 1

        if "style" in attr_dict:
            self.inline_style_count += 1

    def handle_data(self, data: str) -> None:
        slop_phrases = [
            "synergy",
            "seamless integration",
            "cutting-edge",
            "revolutionary platform",
            "empowering workflows",
        ]
        low = data.lower()
        for p in slop_phrases:
            if p in low:
                self.generic_slop_detected = True


def audit_ui(target: Path) -> Dict[str, Any]:
    """Audit HTML/CSS/DESIGN.md files at target and return score + visual QA checklist."""
    target = Path(target)
    if not target.exists():
        return {
            "status": "NOT_FOUND",
            "score": 0,
            "files_audited": 0,
            "audit_details": [],
            "visual_qa_checklist": [],
            "issues_summary": ["Target path does not exist."],
        }

    files_to_audit = []
    if target.is_dir():
        for p in target.glob("**/*"):
            if p.is_file() and p.suffix.lower() in (".html", ".htm", ".css", ".md"):
                files_to_audit.append(p)
    elif target.is_file():
        files_to_audit.append(target)

    if not files_to_audit:
        return {
            "status": "EMPTY",
            "score": 0,
            "files_audited": 0,
            "audit_details": [],
            "visual_qa_checklist": [],
            "issues_summary": ["No valid UI files found to audit."],
        }

    results: List[Dict[str, Any]] = []
    overall_score = 100
    issues = []

    for fpath in files_to_audit:
        content = fpath.read_text(encoding="utf-8", errors="replace")
        file_issues = []

        if fpath.suffix.lower() in (".html", ".htm"):
            parser = UIParser()
            parser.feed(content)

            landmarks = {"main", "header", "nav", "footer"}
            found_landmarks = landmarks.intersection(set(parser.tags_found))
            if len(found_landmarks) < 2:
                file_issues.append("Missing semantic landmarks (<main>, <header>, <nav>, or <footer>).")
                overall_score -= 10

            h_list = parser.headings
            if "h1" not in h_list:
                file_issues.append("Missing <h1> heading.")
                overall_score -= 10
            else:
                h1_count = h_list.count("h1")
                if h1_count > 1:
                    file_issues.append("Multiple <h1> headings found.")
                    overall_score -= 5

            prev_level = 0
            for h in h_list:
                lvl = int(h[1])
                if prev_level > 0 and lvl > prev_level + 1:
                    file_issues.append(
                        f"Heading hierarchy jump detected: {h} follows h{prev_level} without intermediate heading."
                    )
                    overall_score -= 5
                prev_level = lvl

            if not parser.has_viewport:
                file_issues.append('Missing <meta name="viewport" ...> tag.')
                overall_score -= 10

            if not parser.has_lang:
                file_issues.append("Missing html lang attribute.")
                overall_score -= 5

            if parser.images_without_alt > 0:
                file_issues.append(f"Found {parser.images_without_alt} <img> tag(s) without alt text.")
                overall_score -= parser.images_without_alt * 3

            if parser.inline_style_count > 5:
                file_issues.append(
                    f"Excessive inline styles detected ({parser.inline_style_count}). Use CSS classes or design tokens."
                )
                overall_score -= 5

            if parser.generic_slop_detected:
                file_issues.append("Generic AI marketing buzzwords detected (slop copy).")
                overall_score -= 10

        elif fpath.suffix.lower() == ".css":
            if ":root" not in content:
                file_issues.append("CSS missing `:root` design token definitions.")
                overall_score -= 10
            if "!important" in content:
                file_issues.append("Excessive use of `!important` in CSS.")
                overall_score -= 5

        elif fpath.suffix.lower() == ".md" and fpath.name.lower() == "design.md":
            if "#" not in content:
                file_issues.append("DESIGN.md missing structure headers.")
                overall_score -= 5

        results.append(
            {
                "file": str(fpath),
                "issues": file_issues,
                "status": "PASS" if not file_issues else "WARN",
            }
        )
        issues.extend(file_issues)

    overall_score = max(0, overall_score)
    status = "EXCELLENT" if overall_score >= 90 else ("ACCEPTABLE" if overall_score >= 70 else "NEEDS_REFACTOR")

    visual_qa_checklist = [
        {"viewport": "1440x900", "description": "Desktop layout verification (grid alignment, typography scale, whitespace)."},
        {"viewport": "390x844", "description": "Mobile iPhone viewport verification (touch targets >= 44px, no horizontal overflow)."},
        {"media_feature": "prefers-reduced-motion", "description": "Verify animations respect reduced-motion settings."},
        {"contrast_ratio": "WCAG AA", "description": "Verify text contrast ratio >= 4.5:1 against backgrounds."},
    ]

    return {
        "status": status,
        "score": overall_score,
        "files_audited": len(files_to_audit),
        "audit_details": results,
        "visual_qa_checklist": visual_qa_checklist,
        "issues_summary": issues,
    }
