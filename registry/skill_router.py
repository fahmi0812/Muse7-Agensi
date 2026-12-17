"""Skill Router for Muse7-Agency: bilingual FTS5 BM25 routing over SQLite v2."""
import json
import logging
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import load_config
from core.db import SCHEMA_VERSION, connect_db, ensure_schema


class SkillRouter:
    """FTS5-powered bilingual Indonesian/English skill router."""

    def __init__(self, db_path: Path, synonyms_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.synonyms = self._load_synonyms(Path(synonyms_path))
        self.init_schema_and_defaults()

    def _load_synonyms(self, path: Path) -> Dict[str, Dict[str, List[str]]]:
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _connect(self) -> sqlite3.Connection:
        return connect_db(self.db_path)

    def init_schema_and_defaults(self) -> None:
        schema_path = Path(__file__).parent.parent / "memory" / "schema.sql"
        ensure_schema(self.db_path, schema_path, schema_version=SCHEMA_VERSION)

    def _parse_skill_md(
        self, skill_md_path: Path, base_dir: Path
    ) -> Optional[Tuple[str, str, str, str, str, str]]:
        try:
            content = skill_md_path.read_text(encoding="utf-8", errors="replace")
            name = ""
            domain = "general"
            description = ""
            body = content
            if content.startswith("---"):
                parts = content.split("---", 2)
                if len(parts) >= 3:
                    fm = parts[1]
                    body = parts[2]
                    for line in fm.splitlines():
                        if ":" in line:
                            k, v = line.split(":", 1)
                            k = k.strip().lower()
                            v = v.strip().strip("\"'")
                            if k == "name":
                                name = v
                            elif k == "domain":
                                domain = v
                            elif k == "description":
                                description = v
            if not name:
                name = skill_md_path.parent.name
            if not description:
                description = body.strip()[:200]

            skill_id = skill_md_path.parent.name
            try:
                rel_path = str(skill_md_path.relative_to(base_dir))
            except ValueError:
                try:
                    rel_path = str(skill_md_path.relative_to(Path(__file__).parent.parent))
                except ValueError:
                    rel_path = str(skill_md_path)
            return (skill_id, domain, name, description, rel_path, "AVAILABLE")
        except Exception:
            return None

    def build_index(
        self,
        custom_skills_dir: Optional[Path] = None,
        user_skills_dir: Optional[Path] = None,
        catalog_path: Optional[Path] = None,
    ) -> None:
        self.init_schema_and_defaults()

        skills_map: Dict[str, Tuple[str, str, str, str, str, str]] = {}

        if user_skills_dir and Path(user_skills_dir).exists():
            ud = Path(user_skills_dir)
            for root, _, files in os.walk(ud):
                if "SKILL.md" in files:
                    p = Path(root) / "SKILL.md"
                    parsed = self._parse_skill_md(p, ud.parent)
                    if parsed:
                        skills_map[parsed[0]] = parsed

        target_custom = (
            Path(custom_skills_dir)
            if custom_skills_dir
            else Path(__file__).parent.parent / "custom-skills"
        )
        if target_custom.exists():
            for root, _, files in os.walk(target_custom):
                if "SKILL.md" in files:
                    p = Path(root) / "SKILL.md"
                    parsed = self._parse_skill_md(p, target_custom.parent)
                    if parsed:
                        skills_map[parsed[0]] = parsed

        target_catalog = (
            Path(catalog_path)
            if catalog_path
            else Path(__file__).parent.parent / "registry" / "skill_catalog.json"
        )
        if target_catalog.exists():
            try:
                cat_data = json.loads(target_catalog.read_text(encoding="utf-8"))
                for item in cat_data.get("skills", []):
                    sid = item.get("skill_id")
                    if sid and sid not in skills_map:
                        domain = item.get("domain", "general")
                        name = item.get("name", sid)
                        desc = item.get("description", "")
                        tags = item.get("tags", [])
                        if tags:
                            desc = f"{desc} Tags: {' '.join(tags)}"
                        repo = item.get("repo", "")
                        ref = item.get("ref", "")
                        path = item.get("path", "")
                        cat_path = f"catalog:{repo}:{ref}:{path}"
                        skills_map[sid] = (sid, domain, name, desc, cat_path, "CATALOG")
            except Exception as exc:
                logging.getLogger(__name__).debug("Failed to load skill catalog %s: %s", target_catalog, exc)

        with closing(self._connect()) as conn:
            with conn:
                if skills_map:
                    for sid, domain, name, desc, path, status in skills_map.values():
                        conn.execute(
                            """
                            INSERT INTO skills_index (skill_id, domain, name, description, path, status)
                            VALUES (?, ?, ?, ?, ?, ?)
                            ON CONFLICT(skill_id) DO UPDATE SET
                                domain=excluded.domain,
                                name=excluded.name,
                                description=excluded.description,
                                path=excluded.path,
                                status=excluded.status;
                            """,
                            (sid, domain, name, desc, path, status),
                        )

                    active_ids = list(skills_map.keys())
                    placeholders = ",".join(["?"] * len(active_ids))
                    conn.execute(
                        f"DELETE FROM skills_index WHERE skill_id NOT IN ({placeholders});",
                        active_ids,
                    )
                else:
                    conn.execute("DELETE FROM skills_index;")

    def expand_query(self, query: str) -> str:
        raw_tokens = re.findall(r"[a-zA-Z0-9_\+\-]+", query.lower())
        if not raw_tokens:
            return ""
        expanded_set = set(raw_tokens)

        for t in raw_tokens:
            for _, lang_dict in self.synonyms.items():
                match_found = False
                for _, words in lang_dict.items():
                    if t in words or any(t == w.lower() for w in words):
                        match_found = True
                        break
                if match_found:
                    for _, words in lang_dict.items():
                        for w in words[:12]:
                            expanded_set.add(w.lower())

        quoted = [f'"{tok}"' for tok in sorted(expanded_set) if tok]
        if not quoted:
            return ""
        return " OR ".join(quoted)

    def route(
        self,
        query: str,
        top_k: int = 3,
        include_catalog: bool = True,
        catalog_only: bool = False,
    ) -> List[Dict[str, Any]]:
        raw_tokens = re.findall(r"[a-zA-Z0-9_\+\-]+", query.lower())
        if not raw_tokens:
            return []

        with closing(self._connect()) as conn:
            try:
                count = conn.execute("SELECT COUNT(*) FROM skills_index;").fetchone()[0]
                if count == 0:
                    cfg = load_config()
                    user_dir = getattr(cfg, "user_skills_dir", None)
                    catalog_p = Path(__file__).parent / "skill_catalog.json"
                    self.build_index(
                        custom_skills_dir=None, user_skills_dir=user_dir, catalog_path=catalog_p
                    )
            except sqlite3.OperationalError:
                cfg = load_config()
                user_dir = getattr(cfg, "user_skills_dir", None)
                catalog_p = Path(__file__).parent / "skill_catalog.json"
                self.build_index(
                    custom_skills_dir=None, user_skills_dir=user_dir, catalog_path=catalog_p
                )

        fts_query = self.expand_query(query)
        fetch_limit = max(top_k * 5, 25)

        if catalog_only:
            status_clause = "s.status = 'CATALOG'"
        elif include_catalog:
            status_clause = "s.status IN ('AVAILABLE', 'CATALOG')"
        else:
            status_clause = "s.status = 'AVAILABLE'"

        with closing(self._connect()) as conn:
            try:
                if fts_query:
                    cur = conn.execute(
                        f"""
                        SELECT s.skill_id, s.domain, s.name, s.description, s.path, s.status, rank
                        FROM skills_fts f
                        JOIN skills_index s ON f.skill_id = s.skill_id
                        WHERE skills_fts MATCH ? AND {status_clause}
                        ORDER BY rank
                        LIMIT ?;
                        """,
                        (fts_query, fetch_limit),
                    )
                else:
                    cur = conn.execute(
                        f"""
                        SELECT s.skill_id, s.domain, s.name, s.description, s.path, s.status, 0.0 as rank
                        FROM skills_index s
                        WHERE {status_clause}
                        LIMIT ?;
                        """,
                        (fetch_limit,),
                    )
                rows = cur.fetchall()
            except sqlite3.OperationalError:
                return []

            results: List[Dict[str, Any]] = []
            query_lower = query.lower()

            for r in rows:
                item = dict(r)
                affinity_score = 1.0
                domain = item["domain"]
                if "shopping" in domain.lower() and not any(
                    w in query_lower for w in ["shop", "buy", "belanja", "jual"]
                ):
                    affinity_score = 0.1

                item["affinity_score"] = affinity_score
                if item["status"] == "CATALOG":
                    item["install_hint"] = f"python3 cli/muse7_ctl.py acquire-skill {item['skill_id']}"
                results.append(item)

            results.sort(
                key=lambda x: (
                    0 if x["status"] == "AVAILABLE" else 1,
                    x.get("rank", 0.0),
                    -x["affinity_score"],
                )
            )
            return results[:top_k]
