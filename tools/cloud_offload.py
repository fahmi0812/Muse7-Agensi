"""Cloud Offload & GitHub Actions Workflow Generator tool for Muse7-Agency (Zero PyYAML dependency)."""
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.resource_governor import ResourceGovernor
from core.taint_guard import TaintGuard


def plan_offload(
    task_type: str,
    estimated_ram_mib: float = 100.0,
    ram_mib: Optional[float] = None,
    needs_gpu: bool = False,
    needs_browser: bool = False,
    mem_available_mib: Optional[float] = None,
    gpu_endpoint: Optional[str] = None,
    endpoint: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute local vs remote cloud offload plan based on available RAM and GPU/browser needs."""
    actual_ram = ram_mib if ram_mib is not None else estimated_ram_mib
    actual_mem_avail = mem_available_mib
    if actual_mem_avail is None:
        try:
            gov_decision = ResourceGovernor().evaluate()
            actual_mem_avail = float(gov_decision.mem_available_mib)
        except Exception:
            actual_mem_avail = 4000.0

    target_endpoint = gpu_endpoint or endpoint or "local://runtime"

    pathway = "LOCAL_STDLIB"
    decision = "LOCAL"
    reason = "Task fits local resource budget and capabilities."

    if needs_gpu or actual_ram > 2048 or actual_ram > actual_mem_avail:
        pathway = "REMOTE_GPU_API"
        decision = "OFFLOAD_CLOUD"
        reason = "Task requires high RAM or GPU acceleration."
        target_endpoint = gpu_endpoint or endpoint or "https://api.cloud-gpu.muse7.dev/v1"
    elif needs_browser:
        pathway = "STEALTH_BROWSER"
        decision = "OFFLOAD_BROWSER"
        reason = "Task requires stealth browser execution."
        target_endpoint = endpoint or "http://localhost:9222"

    return {
        "task_type": task_type,
        "execution_plan": {
            "task_type": task_type,
            "pathway": pathway,
            "target_endpoint": target_endpoint,
            "estimated_ram_mib": actual_ram,
            "requires_gpu": needs_gpu,
            "requires_browser": needs_browser,
        },
        "decision": decision,
        "reason": reason,
        "target_endpoint": target_endpoint,
        "ram_mib": actual_ram,
    }


def generate_github_workflow(
    job_kind: str,
    repo_name: str,
    commands: Optional[List[str]] = None,
    output_path: Optional[Path] = None,
    timeout_minutes: int = 30,
) -> Dict[str, Any]:
    """Generate a validated GitHub Actions workflow YAML without PyYAML."""
    valid_kinds = {"rust", "go", "docker", "blender", "heavy-test"}
    if job_kind not in valid_kinds:
        raise ValueError(f"Invalid job kind: '{job_kind}'. Must be one of {valid_kinds}")

    if commands is None:
        if job_kind == "rust":
            commands = ["cargo test --release"]
        elif job_kind == "go":
            commands = ["go test -v ./..."]
        elif job_kind == "docker":
            commands = ["docker build -t muse7-ci ."]
        elif job_kind == "blender":
            commands = ["blender --background --python render.py"]
        else:
            commands = ["python3 -m unittest discover -s tests -v"]

    tg = TaintGuard()
    validated_commands = []
    for cmd in commands:
        allowed, reason = tg.evaluate_command(cmd)
        if not allowed:
            raise ValueError(f"Command denied by TaintGuard policy: '{cmd}' -> {reason}")
        validated_commands.append(cmd)

    setup_step_yaml = ""
    if job_kind == "rust":
        setup_step_yaml = "      - name: Set up Rust\n        uses: actions-rust-lang/setup-rust-toolchain@v1\n"
    elif job_kind == "go":
        setup_step_yaml = '      - name: Set up Go\n        uses: actions/setup-go@v5\n        with:\n          go-version: "1.22"\n'
    elif job_kind == "docker":
        setup_step_yaml = "      - name: Set up Docker Buildx\n        uses: docker/setup-buildx-action@v3\n"
    elif job_kind == "blender":
        setup_step_yaml = "      - name: Install Blender\n        run: sudo apt-get update && sudo apt-get install -y blender\n"
    else:
        setup_step_yaml = '      - name: Set up Python 3.12\n        uses: actions/setup-python@v5\n        with:\n          python-version: "3.12"\n'

    cmd_str = " && ".join(validated_commands)

    workflow_yaml = f"""name: Muse 7 CI - {job_kind.upper()}

on:
  workflow_dispatch:
  push:
    branches: [main, master]
  pull_request:
    branches: [main, master]

jobs:
  ci-{job_kind}:
    runs-on: ubuntu-latest
    timeout-minutes: {timeout_minutes}
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4
{setup_step_yaml}      - name: Execute CI Commands & Generate Log
        run: ({cmd_str}) 2>&1 | tee muse7-ci-output.log
      - name: Generate Artifact SHA256 Checksum for FactGate
        run: sha256sum muse7-ci-output.log > muse7-ci-artifacts.sha256
      - name: Upload CI Artifacts
        uses: actions/upload-artifact@v4
        with:
          name: muse7-{job_kind}-artifacts
          path: |
            muse7-ci-output.log
            muse7-ci-artifacts.sha256
"""

    if output_path:
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(workflow_yaml, encoding="utf-8")

    return {
        "job_kind": job_kind,
        "repo_name": repo_name,
        "commands": validated_commands,
        "workflow_yaml": workflow_yaml,
        "output_path": str(output_path) if output_path else None,
    }
