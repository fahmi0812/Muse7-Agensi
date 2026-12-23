"""Multi-title Komik Bersuara projects: many series, one folder each."""
import json, re
from pathlib import Path
from studio.comic_plan import EPISODE_DEFAULTS, FLOW_STEPS
from studio.episodes import atomic_write_json, now_iso

def slugify(title):
    slug = re.sub(r"[^a-z0-9]+", "-", str(title).lower()).strip("-")[:64]
    if not slug:
        raise ValueError("title must contain letters or digits")
    return slug

def projects_root(data_dir):
    return Path(data_dir) / "comic_projects"

def create_project(data_dir, title, genre="", engine="full_muse"):
    slug = slugify(title)
    folder = projects_root(data_dir) / slug
    if (folder / "project.json").exists():
        raise ValueError(f"project {slug!r} already exists; pick another title")
    folder.mkdir(parents=True, exist_ok=True)
    project = {
        "slug": slug, "title": str(title), "genre": genre, "engine": engine,
        "status": "setup", "current_step": FLOW_STEPS[0],
        "defaults": EPISODE_DEFAULTS, "episodes": [],
        "created_at": now_iso(),
    }
    atomic_write_json(folder / "project.json", project)
    return project

def list_projects(data_dir):
    root = projects_root(data_dir)
    if not root.is_dir():
        return []
    out = []
    for folder in sorted(root.iterdir()):
        f = folder / "project.json"
        if f.is_file():
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
    return out
