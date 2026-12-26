"""Motion Pipeline compatibility facade: escaped SVG scene script and headless studio brief command."""
import html
import json
import re
import shlex
from pathlib import Path
from typing import Any, Dict, Optional


def generate_motion_plan(
    title: str,
    duration_sec: float = 10.0,
    fps: int = 30,
    resolution: str = "1080x1920",
    output_dir: Optional[Path] = None,
    write_files: bool = False,
    engine: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate an escaped HTML5/SVG motion plan and headless studio CLI render command."""
    m = re.match(r"^(\d+)x(\d+)$", resolution)
    if not m:
        resolution = "1080x1920"
        width, height = 1080, 1920
    else:
        width, height = int(m.group(1)), int(m.group(2))

    fps = max(1, min(60, fps))
    duration_sec = max(0.5, float(duration_sec))

    escaped_title = html.escape(title)

    scene_script = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>{escaped_title}</title>
    <style>
        body, html {{ margin: 0; padding: 0; width: {width}px; height: {height}px; overflow: hidden; background: #0a0a0c; font-family: system-ui, sans-serif; }}
        .stage {{ width: 100%; height: 100%; display: flex; flex-direction: column; justify-content: center; align-items: center; color: #fff; text-align: center; }}
        h1 {{ font-size: 64px; font-weight: 800; background: linear-gradient(135deg, #6366f1, #a855f7, #ec4899); -webkit-background-clip: text; -webkit-text-fill-color: transparent; }}
        p {{ font-size: 28px; color: #94a3b8; }}
        svg {{ width: 200px; height: 200px; margin-bottom: 20px; }}
    </style>
</head>
<body>
    <div class="stage">
        <svg viewBox="0 0 100 100">
            <circle cx="50" cy="50" r="40" fill="url(#grad)" />
            <defs>
                <linearGradient id="grad" x1="0%" y1="0%" x2="100%" y2="100%">
                    <stop offset="0%" stop-color="#6366f1" />
                    <stop offset="100%" stop-color="#ec4899" />
                </linearGradient>
            </defs>
        </svg>
        <h1 id="titleEl">{escaped_title}</h1>
        <p id="subEl">Creative Code-Motion Cinematic Sequence</p>
    </div>
    <script>
        window.seekTo = function(t) {{
            const progress = Math.max(0, Math.min(1, t / {duration_sec}));
            const titleEl = document.getElementById('titleEl');
            const subEl = document.getElementById('subEl');

            const opacity = progress < 0.1 ? progress * 10 : 1.0;
            const translateY = (1.0 - progress) * 30;

            titleEl.style.opacity = opacity;
            titleEl.style.transform = 'translateY(' + translateY + 'px)';
            subEl.style.opacity = opacity;
            subEl.style.transform = 'translateY(' + (translateY * 0.7) + 'px)';
        }};
        window.__renderFrame = function(frame, fps) {{
            window.seekTo((frame || 0) / Math.max(1, fps || 30));
        }};
    </script>
</body>
</html>
"""

    aspect = "16:9" if width > height else "9:16"
    dur_int = max(6, min(60, int(round(duration_sec))))
    safe_title = shlex.quote(title)
    engine_key = str(engine or "").strip().lower().replace("-", "_")
    known_engines = ("kinetic_meme_2d", "pixel_sim_explainer", "threejs_retro_3d")
    if engine_key in known_engines:
        headless_cmd = (
            f"muse7agency code-anim --engine {engine_key} --title {safe_title} "
            f"--aspect {aspect} --duration {max(1, min(12, int(round(duration_sec))))} --json"
        )
    else:
        headless_cmd = (
            f"muse7agency studio brief --mode programmatic --prompt {safe_title} "
            f"--aspect {aspect} --duration {dur_int} --json"
        )

    distribution_pack = {
        "youtube_shorts": {"format": "1080x1920", "max_duration": 60, "tags": ["#shorts", "#tech", "#code"]},
        "tiktok": {"format": "1080x1920", "max_duration": 60, "tags": ["#dev", "#motion"]},
        "instagram_reels": {"format": "1080x1920", "max_duration": 90, "tags": ["#reels", "#design", "#creative"]},
        "x_twitter": {"format": "1280x720", "max_duration": 140, "tags": ["#buildinpublic", "#ai"]},
        "linkedin": {"format": "1200x627", "max_duration": 600, "tags": ["#softwareengineering", "#innovation"]},
        "threads": {"format": "1080x1080", "max_duration": 60, "tags": ["#tech", "#devlife"]},
        "facebook": {"format": "1080x1920", "max_duration": 90, "tags": ["#reels", "#community"]},
    }

    capability_note = {
        "status": "BLOCKED_REGION",
        "alternative_mode": "0-credit headless studio programmatic FFmpeg micro-renderer.",
        "description": (
            "Cloud generation capability media.generate_video is restricted in current region; "
            "falling back to headless muse7agency studio brief --mode programmatic pipeline."
        ),
    }

    result: Dict[str, Any] = {
        "title": title,
        "duration_sec": duration_sec,
        "fps": fps,
        "resolution": resolution,
        "scene_script": scene_script,
        "ffmpeg_command": headless_cmd,
        "distribution_pack": distribution_pack,
        "capability_note": capability_note,
        "code_animation_engine": engine_key if engine_key in known_engines else None,
        "production_route": "code_animation_render" if engine_key in known_engines else None,
    }

    if write_files and output_dir:
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / "scene.html").write_text(scene_script, encoding="utf-8")
        (out_path / "render_cmd.sh").write_text(headless_cmd, encoding="utf-8")
        (out_path / "publish_pack.json").write_text(json.dumps(distribution_pack, indent=2), encoding="utf-8")
        result["files_written"] = [
            str(out_path / "scene.html"),
            str(out_path / "render_cmd.sh"),
            str(out_path / "publish_pack.json"),
        ]

    return result
