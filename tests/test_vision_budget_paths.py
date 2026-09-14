"""Every production call to the scene checker is charged to the job budget.

FIRST-PARTY TEST. A structural check over the pipeline modules: in any function
that calls `scene_vision.verify`, a `claim_vision_call()` must come before the
call. Found in review: faceless_local's per-beat path called the checker
directly, bounded only per beat, so a render there could dispatch past
JOB_MAX_VISION_CALLS.
"""

import ast
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULES = ("faceless_local.py", "visual_fallback.py", "scene_review.py")


def _verify_calls_without_a_prior_claim(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    problems = []
    for func in ast.walk(tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        # Only statements that belong to THIS function, not nested ones.
        own = []
        stack = list(func.body)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            own.append(node)
            stack.extend(ast.iter_child_nodes(node))
        claims = [n.lineno for n in own if isinstance(n, ast.Call)
                  and isinstance(n.func, ast.Attribute) and n.func.attr == "claim_vision_call"]
        for n in own:
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "verify"
                    and isinstance(n.func.value, ast.Name) and n.func.value.id == "scene_vision"):
                if not any(line < n.lineno for line in claims):
                    problems.append(f"{os.path.basename(path)}:{n.lineno} in {func.name}")
    return problems


def test_every_checker_call_claims_the_job_budget_first():
    problems = []
    for module in MODULES:
        problems += _verify_calls_without_a_prior_claim(os.path.join(ROOT, module))
    assert problems == [], problems


def test_the_per_beat_path_no_longer_shadows_the_job_budget():
    source = open(os.path.join(ROOT, "faceless_local.py"), encoding="utf-8").read()
    assert "budget = scene_vision.max_candidates()" not in source
