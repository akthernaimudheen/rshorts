"""_render.py — render() and verify(). PRIVATE to pshots; the functions are
re-exported from `pshots` and documented in docs/pshots/ENGINE_V1.md.

WHAT RENDER DOES, IN ORDER
--------------------------
1. validate_plan - an invalid plan never reaches ffmpeg.
2. resolve every referenced hash to a supplied file; hash them all.
3. check each input is the media the plan says it is.
4. conform each shot to exactly its planned frame count.
5. compose once: frames renumbered by index, captions burned, mix fitted.
6. hash the inputs again - any change fails the render.
7. verify the output. Only a passing output is promoted, by rename, to
   out_dir/render.mp4. A failing one becomes out_dir/render.rejected.mp4.

WHAT IT NEVER DOES
------------------
Write outside out_dir, touch an input, replace an existing render output,
choose footage, synthesise audio, open a network connection, read or write a
database or cloud storage, publish, or make a billing decision.
"""

import json
import os
import shutil
import tempfile
import time
from xml.sax.saxutils import escape

from . import _ffmpeg, _inputs, _media, _profile, _tools, _verify
from ._types import Control, Inputs, RenderResult, SegmentResult, Toolchain, VerifyResult
from .cadence import Check
from .errors import EngineError
from .timebase import FrameRate
from .validation import validate_plan

OUTPUT_NAMES = ("render.mp4", "render.rejected.mp4", "result.json", "segments")


def _progress(control, stage, done, total):
    if control.progress is None:
        return
    try:
        control.progress(stage, done, total)
    except Exception as exc:                        # noqa: BLE001 - a caller hook, not ours
        raise EngineError("render_failed", f"progress callback raised {type(exc).__name__}") from None


def _require_valid(plan):
    check = validate_plan(plan)
    if not check.ok:
        summary = "; ".join(f"{p.code} at {p.path}" for p in check.problems[:5])
        raise EngineError("plan_invalid", summary, problems=check.problems)
    return check


def _write_json(path, payload):
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, sort_keys=True, indent=2, default=str)
        handle.write("\n")
    os.replace(temporary, path)


def _checks_json(result: VerifyResult) -> list:
    return [{"name": c.name, "passed": c.passed, "severity": c.severity,
             "expected": c.expected, "actual": c.actual} for c in result.checks]


def verify(plan, output, *, inputs: Inputs | None = None, segments=None,
           expected_output_sha256: str | None = None, control: Control | None = None,
           toolchain: Toolchain | None = None) -> VerifyResult:
    """Check a file against its EditPlan. Media problems come back as failed
    checks; only an invalid plan or a missing toolchain raises."""
    _require_valid(plan)
    tools = _tools.resolve(toolchain or Toolchain())
    return _verify.verify_file(plan, os.path.abspath(output), tools=tools,
                               control=control or Control(), segments=segments,
                               inputs=inputs, expected_sha256=expected_output_sha256)


def render(plan, inputs: Inputs, out_dir, *, control: Control | None = None,
           toolchain: Toolchain | None = None) -> RenderResult:
    """Produce and verify the video an EditPlan describes."""
    control = control or Control()
    started = time.monotonic()
    timings = {}
    check = _require_valid(plan)
    media = plan["media"]
    if media["overlay"]["kind"] != "none":
        raise EngineError("render_failed",
                          f"overlay kind {media['overlay']['kind']!r} is not supported by "
                          f"engine {_profile.ENGINE_VERSION}")
    if not isinstance(inputs, Inputs):
        raise EngineError("input_missing", "inputs must be a pshots.Inputs")
    tools = _tools.resolve(toolchain or Toolchain())
    rate = FrameRate.from_mapping(media["canvas"]["fps"])

    # Inputs are settled before anything is written: a missing, wrong or
    # unusable input leaves no directory behind.
    resolved, font_dir, font_set = _inputs.resolve(media, inputs)
    _progress(control, "inputs", 0, 1)
    before = _inputs.fingerprint(resolved, font_dir)
    _inputs.require_plan_content(resolved, font_dir, font_set, before)
    timings["hash_inputs"] = int((time.monotonic() - started) * 1000)
    versions = {"ffmpeg": _tools.version(tools[0], control), "ffprobe": _tools.version(tools[1], control)}
    _inputs.check_media(tools, media, resolved, control)
    _progress(control, "inputs", 1, 1)

    out_dir = os.path.abspath(os.fspath(out_dir))
    protected = set(resolved.values()) | ({font_dir} if font_dir else set())
    if os.path.realpath(out_dir) in protected:
        raise EngineError("output_conflict", "the output directory is an input")
    try:
        os.makedirs(out_dir, exist_ok=True)
    except OSError as exc:
        raise EngineError("environment", f"cannot create the output directory: {exc}") from None
    conflicts = [name for name in OUTPUT_NAMES if os.path.lexists(os.path.join(out_dir, name))]
    if conflicts:
        raise EngineError("output_conflict",
                          f"{out_dir} already holds {', '.join(conflicts)}; nothing was replaced")

    work = tempfile.mkdtemp(prefix=".pshots-", dir=out_dir)
    promoted_segments = None
    diagnostics = {"steps": []}
    try:
        os.makedirs(os.path.join(work, "segments"))
        names = []
        shots = media["shots"]
        stamp = time.monotonic()
        for index, shot in enumerate(shots):
            _progress(control, "conform", index, len(shots))
            name = f"seg_{index:03d}.mp4"
            argv = _ffmpeg.conform(shot, media["canvas"], rate,
                                   resolved[shot["picture"]["source"]["sha256"]],
                                   os.path.join("segments", name), tools[0])
            stage = f"conform:{shot['scene_id']}"
            code, _out, err = _tools.run(argv, control=control, stage=stage, cwd=work)
            diagnostics["steps"].append({"stage": stage, "exit": code, "stderr": _tools.tail(err)})
            if code != 0:
                raise EngineError("render_failed", f"conforming scene {shot['scene_id']} failed: "
                                                   f"{_tools.tail(err, 300)}")
            expected = shot["frames"][1] - shot["frames"][0]
            counted = _media.count_frames(tools, os.path.join(work, "segments", name), control,
                                          f"count:{shot['scene_id']}")
            if counted is None or counted[0] != expected:
                got = "unreadable" if counted is None else f"{counted[0]} frames"
                source = shot["picture"]["source"]
                if counted is not None and source["kind"] != "image" and source["fill"] == "error":
                    raise EngineError("input_invalid",
                                      f"scene {shot['scene_id']}: the source supplies {got} from its "
                                      f"in-point; the plan needs {expected} and fill is 'error'")
                raise EngineError("render_failed",
                                  f"scene {shot['scene_id']}: conformed to {got}, planned {expected}")
            if counted[1:3] != (media["canvas"]["width"], media["canvas"]["height"]):
                raise EngineError("render_failed", f"scene {shot['scene_id']}: conformed to the wrong size")
            names.append(name)
        _progress(control, "conform", len(shots), len(shots))
        timings["conform"] = int((time.monotonic() - stamp) * 1000)

        captions = media["captions"]["kind"] == "ass_burn"
        extra_env = {}
        if captions:
            shutil.copyfile(resolved[media["captions"]["ass_sha256"]], os.path.join(work, "captions.ass"))
            fonts = os.path.join(work, "fonts")
            os.makedirs(fonts)
            for font_name, font_path in _inputs._font_files(font_dir):
                shutil.copyfile(font_path, os.path.join(fonts, font_name))
            # Only the supplied fonts: no system font can stand in for a missing one.
            config = os.path.join(work, "fonts.conf")
            with open(config, "w", encoding="utf-8") as handle:
                handle.write('<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd">'
                             f"<fontconfig><dir>{escape(fonts)}</dir>"
                             f"<cachedir>{escape(os.path.join(work, 'fontcache'))}</cachedir></fontconfig>\n")
            extra_env["FONTCONFIG_FILE"] = config
        with open(os.path.join(work, "concat.txt"), "w", encoding="utf-8") as handle:
            handle.write("".join(f"file 'segments/{name}'\n" for name in names))

        _progress(control, "compose", 0, 1)
        stamp = time.monotonic()
        partial = os.path.join(work, "render.partial.mp4")
        argv = _ffmpeg.compose(media, rate, resolved[media["audio"]["mix_sha256"]], captions,
                               tools[0], "concat.txt", "render.partial.mp4")
        code, _out, err = _tools.run(argv, control=control, stage="compose", cwd=work, extra_env=extra_env)
        diagnostics["steps"].append({"stage": "compose", "exit": code, "stderr": _tools.tail(err)})
        if code != 0 or not os.path.isfile(partial):
            raise EngineError("render_failed", f"composing the video failed: {_tools.tail(err, 300)}")
        _progress(control, "compose", 1, 1)
        timings["compose"] = int((time.monotonic() - stamp) * 1000)

        after = _inputs.fingerprint(resolved, font_dir)
        changed = sorted(key[:12] for key in before if before[key] != after.get(key))
        if changed:
            raise EngineError("input_changed", "inputs changed during the render: " + ", ".join(changed))
        immutability = Check("inputs.unchanged", True, "error",
                             "every input hashed identically before and after", "unchanged")

        _progress(control, "verify", 0, 1)
        stamp = time.monotonic()
        segment_paths = {shot["scene_id"]: os.path.join(work, "segments", names[index])
                         for index, shot in enumerate(shots)}
        verification = _verify.verify_file(plan, partial, tools=tools, control=control,
                                           segments=segment_paths, inputs_check=immutability)
        timings["verify"] = int((time.monotonic() - stamp) * 1000)

        if not verification.passed:
            rejected = os.path.join(out_dir, "render.rejected.mp4")
            os.replace(partial, rejected)
            _write_json(os.path.join(out_dir, "result.json"),
                        {"passed": False, "media_sha256": check.media_sha256,
                         "failed": list(verification.failed()), "checks": _checks_json(verification)})
            raise EngineError("validation_failed", ", ".join(verification.failed()),
                              result=verification)
        _progress(control, "verify", 1, 1)

        # Promotion. Segments and result.json first; render.mp4 last, by a
        # single rename - the commit point. Anything that fails before it
        # takes the promoted pieces back out, so no half-promoted render exists.
        final_segments = os.path.join(out_dir, "segments")
        os.replace(os.path.join(work, "segments"), final_segments)
        promoted_segments = final_segments
        segments = []
        for index, shot in enumerate(shots):
            path = os.path.join(final_segments, names[index])
            segments.append(SegmentResult(
                scene_id=shot["scene_id"], conform_key=shot["picture"]["conform_key"],
                frames=tuple(shot["frames"]), path=path, sha256=_media.sha256_file(path),
                bytes=os.path.getsize(path)))
        output = os.path.join(out_dir, "render.mp4")
        timings["total"] = int((time.monotonic() - started) * 1000)
        verification = VerifyResult(
            passed=True, checks=verification.checks, output_path=output,
            output_sha256=verification.output_sha256, output_bytes=verification.output_bytes,
            frame_count=verification.frame_count, max_deviation_ticks=verification.max_deviation_ticks,
            diagnostics=verification.diagnostics)
        result = RenderResult(
            output_path=output, output_sha256=verification.output_sha256,
            output_bytes=verification.output_bytes, frame_count=verification.frame_count,
            media_sha256=check.media_sha256, segments=tuple(segments), verification=verification,
            engine_version=_profile.ENGINE_VERSION,
            profile={"name": _profile.PROFILE_NAME, "version": _profile.PROFILE_VERSION},
            toolchain=versions,
            inputs={digest: {"bytes": before[digest][1], "unchanged": True} for digest in resolved},
            timings_ms=timings, diagnostics=diagnostics)
        _write_json(os.path.join(out_dir, "result.json"),
                    {"passed": True, "deterministic": result.deterministic(),
                     "run": {"timings_ms": timings, "checks": _checks_json(verification)}})
        os.replace(partial, output)
        promoted_segments = None
        return result
    except BaseException:
        if promoted_segments is not None:
            shutil.rmtree(promoted_segments, ignore_errors=True)
            try:
                os.remove(os.path.join(out_dir, "result.json"))
            except OSError:
                pass
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
