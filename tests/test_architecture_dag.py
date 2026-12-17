"""AST 4-layer DAG, type-hint compatibility, and byte-budget tests."""
import ast
import importlib
import sys
import typing
import unittest
from pathlib import Path
from typing import Dict, List, Set

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

LAYER_0_MODULES: Set[str] = {
    "core.__init__",
    "core.config",
    "core.db",
    "studio.__init__",
    "studio.contracts",
    "memory.__init__",
    "registry.__init__",
    "tools.__init__",
    "cli.__init__",
}

LAYER_1_MODULES: Set[str] = {
    "core.taint_guard",
    "core.resource_governor",
    "core.resource_reaper",
    "core.dead_ends",
    "core.factgate",
    "core.wave_coordinator",
    "memory.ledger_fts5",
    "registry.capability_registry",
    "registry.skill_router",
}

LAYER_3_MODULES: Set[str] = {"cli.muse7_ctl"}

FIRST_PARTY_PREFIXES = ("core", "memory", "registry", "tools", "studio", "cli")


def _path_to_module(py_file: Path) -> str:
    rel = py_file.relative_to(REPO_ROOT).with_suffix("")
    return ".".join(rel.parts)


def _extract_first_party_imports(tree: ast.AST, current_pkg: str) -> Set[str]:
    imports: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "PIL" or alias.name.startswith("PIL."):
                    continue
                if alias.name.split(".", 1)[0] in FIRST_PARTY_PREFIXES:
                    imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level > 0 and current_pkg:
                parts = current_pkg.split(".")
                base = ".".join(parts[: max(1, len(parts) - (node.level - 1))])
                mod = f"{base}.{mod}" if mod else base
            if mod.split(".", 1)[0] in FIRST_PARTY_PREFIXES:
                imports.add(mod)
    return imports


def _layer_of(mod_name: str) -> int:
    if mod_name in LAYER_0_MODULES:
        return 0
    if mod_name in LAYER_1_MODULES:
        return 1
    if mod_name in LAYER_3_MODULES:
        return 3
    if mod_name.startswith(("tools.", "studio.")):
        return 2
    return -1


def _has_cycle(graph: Dict[str, Set[str]]) -> List[str]:
    state: Dict[str, int] = {}
    stack: List[str] = []

    def dfs(u: str) -> List[str]:
        state[u] = 1
        stack.append(u)
        for v in sorted(graph.get(u, ())):
            if v not in graph:
                continue
            st = state.get(v, 0)
            if st == 1:
                idx = stack.index(v)
                return stack[idx:] + [v]
            if st == 0:
                cyc = dfs(v)
                if cyc:
                    return cyc
        stack.pop()
        state[u] = 2
        return []

    for node in sorted(graph):
        if state.get(node, 0) == 0:
            cyc = dfs(node)
            if cyc:
                return cyc
    return []


class TestArchitectureDAG(unittest.TestCase):
    def _all_repo_py_files(self) -> List[Path]:
        files: List[Path] = []
        for sub in ("core", "memory", "registry", "tools", "studio", "cli", "tests"):
            sub_dir = REPO_ROOT / sub
            if sub_dir.is_dir():
                files.extend(sorted(sub_dir.glob("**/*.py")))
        return files

    def test_zero_future_annotations_and_zero_top_level_pil(self):
        for pf in self._all_repo_py_files():
            src = pf.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(pf))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                    names = [a.name for a in node.names]
                    self.assertNotIn(
                        "annotations",
                        names,
                        f"Forbidden 'from __future__ import annotations' in {pf}",
                    )

            for stmt in tree.body:
                if isinstance(stmt, ast.Import):
                    for alias in stmt.names:
                        self.assertFalse(
                            alias.name == "PIL" or alias.name.startswith("PIL."),
                            f"Top-level PIL import forbidden in {pf}",
                        )
                elif isinstance(stmt, ast.ImportFrom):
                    mod = stmt.module or ""
                    self.assertFalse(
                        mod == "PIL" or mod.startswith("PIL."),
                        f"Top-level PIL import forbidden in {pf}",
                    )

    def test_4_layer_dag_and_sub_dag_rules(self):
        l1_graph: Dict[str, Set[str]] = {m: set() for m in LAYER_1_MODULES}
        l2_graph: Dict[str, Set[str]] = {}

        for sub in ("core", "memory", "registry", "tools", "studio", "cli"):
            sub_dir = REPO_ROOT / sub
            if not sub_dir.is_dir():
                continue
            for pf in sorted(sub_dir.glob("*.py")):
                mod_name = _path_to_module(pf)
                layer = _layer_of(mod_name)
                if layer < 0:
                    continue
                tree = ast.parse(pf.read_text(encoding="utf-8"), filename=str(pf))
                pkg = mod_name.rsplit(".", 1)[0]
                deps = _extract_first_party_imports(tree, pkg)

                for dep in deps:
                    dep_layer = _layer_of(dep)
                    if dep_layer == -1:
                        continue
                    self.assertLessEqual(
                        dep_layer,
                        layer,
                        f"Upward import violation: {mod_name} (L{layer}) imports {dep} (L{dep_layer})",
                    )
                    if layer == 0:
                        self.fail(f"Layer 0 module {mod_name} must be stdlib-only, found import {dep}")
                    if layer == 1 and dep_layer == 1:
                        l1_graph[mod_name].add(dep)
                    if layer == 2 and dep_layer == 2:
                        l2_graph.setdefault(mod_name, set()).add(dep)
                        if mod_name == "tools.home_wiring":
                            self.assertNotEqual(dep, "tools.self_updater")
                        if mod_name.startswith("studio."):
                            self.assertNotEqual(dep, "tools.office_humanizer")
                        if mod_name.startswith("tools.") and dep.startswith("studio."):
                            self.assertEqual((mod_name, dep), ("tools.media_qa", "studio.contracts"))

        self.assertEqual(_has_cycle(l1_graph), [], "Cycle detected in Layer 1 DAG")
        for m in l2_graph:
            l2_graph.setdefault(m, set())
        self.assertEqual(_has_cycle(l2_graph), [], "Cycle detected in Layer 2 DAG")

    def test_typing_get_type_hints_on_public_modules(self):
        for sub in ("core", "memory", "registry", "tools", "studio", "cli"):
            sub_dir = REPO_ROOT / sub
            if not sub_dir.is_dir():
                continue
            for pf in sorted(sub_dir.glob("*.py")):
                if pf.name == "__init__.py":
                    continue
                mod_name = _path_to_module(pf)
                mod = importlib.import_module(mod_name)
                for attr_name in dir(mod):
                    if attr_name.startswith("_"):
                        continue
                    obj = getattr(mod, attr_name)
                    if getattr(obj, "__module__", None) != mod_name:
                        continue
                    if callable(obj) and not isinstance(obj, type):
                        typing.get_type_hints(obj)
                    elif isinstance(obj, type):
                        typing.get_type_hints(obj)

    def test_byte_budgets(self):
        agents_b = (REPO_ROOT / "AGENTS.md").stat().st_size
        identity_b = (REPO_ROOT / "IDENTITY.md").stat().st_size
        autonomy_b = (REPO_ROOT / "autonomy.yaml").stat().st_size
        self.assertLessEqual(agents_b, 1600)
        self.assertLessEqual(identity_b, 450)
        self.assertLessEqual(autonomy_b, 1450)
        self.assertLess(agents_b + identity_b + autonomy_b, 4096)

        assets_dir = REPO_ROOT / "assets"
        if assets_dir.is_dir():
            total_assets = sum(p.stat().st_size for p in assets_dir.rglob("*") if p.is_file())
            self.assertLess(total_assets, 450 * 1024)

        skills_dir = REPO_ROOT / "custom-skills"
        if skills_dir.is_dir():
            fm_total = 0
            for skill_md in skills_dir.glob("*/SKILL.md"):
                raw = skill_md.read_text(encoding="utf-8")
                self.assertLess(skill_md.stat().st_size, 6144, f"{skill_md} exceeds 6144 bytes")
                if raw.startswith("---"):
                    parts = raw.split("---", 2)
                    if len(parts) >= 3:
                        fm_total += len(parts[1].encode("utf-8"))
            self.assertLess(fm_total, 4800)


if __name__ == "__main__":
    unittest.main()
