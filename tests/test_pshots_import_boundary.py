"""The Pshots boundary, held structurally - and P0's zero runtime reach with it.

FIRST-PARTY TEST (Pshots P0). docs/adr/0001-pshots-media-engine.md, D1.

* `pshots/` imports only the standard library and itself: it cannot reach
  into PromptToShort, so it cannot quietly take a product decision.
* The only module that imports `pshots` is `edit_plan.py`, and `edit_plan.py`
  imports only the standard library and `pshots`.
* No module outside tests imports `edit_plan` or `pshots`. In P0 nothing in
  production can execute this code. P2 changes this test deliberately.
"""

import ast
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.join(ROOT, "pshots")
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "tests", "output",
             "assets", "private_storage", "preview_storage", "uploads", "backups", "logs",
             "dashboard", "remotion", "render-service", "screenshots", "fonts"}


def _imports(path):
    tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((alias.name, 0) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.append((node.module or "", node.level))
    return found


def _top(name):
    return name.split(".")[0]


def _repo_modules():
    """Every Python file the repository ships: tracked, or new and not ignored.

    Gitignored operator scratch scripts at the root are not production code
    (some do not even parse), so git's own view decides. Without git, walk the
    tree and let unparseable files through - nothing can import them.
    """
    try:
        listed = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", "*.py"],
            cwd=ROOT, capture_output=True, timeout=60, check=True).stdout.decode("utf-8")
        for relative in filter(None, listed.split("\0")):
            if relative.split("/")[0] in SKIP_DIRS:
                continue
            path = os.path.join(ROOT, relative)
            if os.path.isfile(path):
                yield path
        return
    except (OSError, subprocess.SubprocessError):
        pass
    for directory, subdirs, files in os.walk(ROOT):
        subdirs[:] = [d for d in subdirs if d not in SKIP_DIRS and not d.startswith(".")]
        for name in files:
            if name.endswith(".py"):
                yield os.path.join(directory, name)


def test_pshots_imports_only_the_standard_library():
    offenders = []
    for directory, _subdirs, files in os.walk(PACKAGE):
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(directory, name)
            for module, level in _imports(path):
                if level > 0:
                    continue                            # inside the package
                if _top(module) not in sys.stdlib_module_names:
                    offenders.append(f"{os.path.relpath(path, ROOT)} imports {module}")
    assert not offenders, offenders


def test_edit_plan_imports_only_the_standard_library_and_pshots():
    offenders = [module for module, level in _imports(os.path.join(ROOT, "edit_plan.py"))
                 if level == 0 and _top(module) not in sys.stdlib_module_names
                 and _top(module) != "pshots" and module != "__future__"]
    assert not offenders, offenders


def test_nothing_in_production_imports_pshots_or_edit_plan():
    offenders, scanned = [], 0
    for path in _repo_modules():
        relative = os.path.relpath(path, ROOT)
        if relative.startswith("pshots" + os.sep):
            continue
        try:
            imports = _imports(path)
        except SyntaxError:
            continue
        scanned += 1
        for module, level in imports:
            if level:
                continue
            top = _top(module)
            if top == "pshots" and relative != "edit_plan.py":
                offenders.append(f"{relative} imports pshots")
            if top == "edit_plan":
                offenders.append(f"{relative} imports edit_plan")
    assert scanned > 50, "the scan found too few modules to mean anything"
    assert not offenders, offenders


def _private_reach(path):
    """Imports of pshots submodules, and attribute access to pshots._private names."""
    tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names if alias.name.startswith("pshots.")]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module.startswith("pshots."):
                found.append(node.module)
            elif node.module == "pshots":
                found += [f"pshots.{alias.name}" for alias in node.names if alias.name.startswith("_")]
        elif (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
              and node.value.id == "pshots" and node.attr.startswith("_")):
            found.append(f"pshots.{node.attr}")
    return found


def test_prompttoshort_uses_only_the_public_pshots_api():
    offenders = []
    for path in _repo_modules():
        relative = os.path.relpath(path, ROOT)
        if relative.startswith("pshots" + os.sep):
            continue
        try:
            reach = _private_reach(path)
        except SyntaxError:
            continue
        offenders += [f"{relative}: {name}" for name in reach]
    assert not offenders, offenders


ENGINE_TESTS = ("pshots_media.py", "test_pshots_render.py", "test_pshots_render_failures.py",
                "test_pshots_verify.py", "test_pshots_render_determinism.py")


def test_engine_tests_exercise_only_the_public_contract():
    offenders = []
    for name in ENGINE_TESTS:
        offenders += [f"{name}: {reach}" for reach in _private_reach(os.path.join(ROOT, "tests", name))]
    assert not offenders, offenders


def test_the_public_api_is_render_and_verify_over_plain_types():
    import pshots
    for name in ("render", "verify", "Inputs", "Control", "Toolchain", "RenderResult",
                 "SegmentResult", "VerifyResult", "EngineError", "font_set_sha256", "validate_plan"):
        assert name in pshots.__all__ and hasattr(pshots, name), name
    assert not [name for name in pshots.__all__ if name.startswith("_")]


def test_the_scanner_sees_every_import_form(tmp_path):
    sample = tmp_path / "sample.py"
    sample.write_text("import os\nimport pshots.schema as s\nfrom edit_plan import derive\n"
                      "def f():\n    from pshots import validate_plan\n    from . import sibling\n",
                      encoding="utf-8")
    found = _imports(str(sample))
    assert ("pshots.schema", 0) in found and ("edit_plan", 0) in found
    assert ("pshots", 0) in found and ("", 1) in found


def test_importing_the_contract_loads_no_prompttoshort_module():
    probe = (
        "import os, sys\n"
        f"root = {ROOT!r}\n"
        "sys.path.insert(0, root)\n"
        "before = set(sys.modules)\n"
        "import edit_plan, pshots\n"
        "loaded = []\n"
        "for name in sorted(set(sys.modules) - before):\n"
        "    origin = getattr(sys.modules[name], '__file__', None) or ''\n"
        "    if origin.startswith(root) and name.split('.')[0] not in ('pshots', 'edit_plan'):\n"
        "        loaded.append(name)\n"
        "print(','.join(loaded))\n")
    result = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True,
                            text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""
