"""_inputs.py — resolving, fingerprinting and checking supplied media. PRIVATE to pshots.

An input is named by the hash the plan references and nothing else. Before a
render every input is hashed; after it, hashed again. Content that does not
match the plan, or that moved while the engine worked, fails the render.
"""

import os

from . import _media
from .canonical import CanonicalError, canonical_sha256
from .errors import EngineError

FONT_SUFFIXES = (".ttf", ".otf", ".ttc", ".otc")
FONT_SET_DOMAIN = "ptshort.fontset/1"


def _font_files(directory: str) -> list:
    names = sorted(name for name in os.listdir(directory)
                   if not name.startswith(".") and os.path.isfile(os.path.join(directory, name)))
    return [(name, os.path.join(directory, name)) for name in names]


def font_set_sha256(directory: str) -> str:
    """Name of a font directory: every regular, non-hidden file in it, by name,
    size and content. Subdirectories are not part of a font set."""
    entries = [{"name": name, "bytes": os.path.getsize(path), "sha256": _media.sha256_file(path)}
               for name, path in _font_files(directory)]
    return canonical_sha256({"domain": FONT_SET_DOMAIN, "files": entries})


def references(media) -> tuple:
    """(files, font_set): every sha256 a plan's media needs, with the role it plays."""
    files = {}
    for shot in media["shots"]:
        source = shot["picture"]["source"]
        files.setdefault(source["sha256"], f"source of scene {shot['scene_id']} ({source['kind']})")
    files.setdefault(media["audio"]["mix_sha256"], "audio mix")
    font_set = None
    if media["captions"]["kind"] == "ass_burn":
        files.setdefault(media["captions"]["ass_sha256"], "caption file")
        font_set = media["captions"]["font_set_sha256"]
    return files, font_set


def resolve(media, inputs) -> tuple:
    """(sha -> path, font directory or None). Raises input_missing."""
    files, font_set = references(media)
    resolved = {}
    for digest, role in files.items():
        path = (inputs.artifacts or {}).get(digest)
        if not isinstance(path, str) or not os.path.isfile(path):
            raise EngineError("input_missing", f"no file supplied for the {role} ({digest[:12]})")
        resolved[digest] = os.path.realpath(path)
    font_dir = None
    if font_set is not None:
        font_dir = (inputs.font_sets or {}).get(font_set)
        if not isinstance(font_dir, str) or not os.path.isdir(font_dir):
            raise EngineError("input_missing", f"no directory supplied for font set {font_set[:12]}")
        font_dir = os.path.realpath(font_dir)
    return resolved, font_dir, font_set


def fingerprint(resolved: dict, font_dir: str | None) -> dict:
    """What 'unchanged' means for every input: content, size and mtime per file."""
    marks = {digest: _media.snapshot(path) for digest, path in resolved.items()}
    if font_dir is not None:
        marks["fonts"] = tuple((name,) + _media.snapshot(path) for name, path in _font_files(font_dir))
    return marks


def require_plan_content(resolved: dict, font_dir, font_set, marks: dict) -> None:
    for digest in resolved:
        if marks[digest][0] != digest:
            raise EngineError("input_changed",
                              f"supplied file for {digest[:12]} has different content")
    if font_dir is not None:
        try:
            actual = font_set_sha256(font_dir)
        except CanonicalError:
            raise EngineError("input_invalid", "a font file name is not NFC text") from None
        if actual != font_set:
            raise EngineError("input_changed", f"font directory does not match font set {font_set[:12]}")
        if not any(name.lower().endswith(FONT_SUFFIXES) for name, *_ in marks["fonts"]):
            raise EngineError("input_invalid", "the font set contains no font file")


def check_media(tools, media, resolved: dict, control) -> None:
    """Every input is the kind of media the plan says it is. Raises input_invalid."""
    for shot in media["shots"]:
        source = shot["picture"]["source"]
        info = _media.probe(tools, resolved[source["sha256"]], control, stage=f"probe:{shot['scene_id']}")
        streams = (info or {}).get("streams") or []
        if not any(stream.get("codec_type") == "video" for stream in streams):
            raise EngineError("input_invalid",
                              f"source of scene {shot['scene_id']} is not readable {source['kind']} media")

    audio = media["audio"]
    info = _media.probe(tools, resolved[audio["mix_sha256"]], control, stage="probe:mix")
    streams = [s for s in (info or {}).get("streams") or [] if s.get("codec_type") == "audio"]
    if not streams:
        raise EngineError("input_invalid", "the audio mix is not readable audio")
    stream = streams[0]
    try:
        rate, channels = int(stream.get("sample_rate")), int(stream.get("channels"))
        samples = int(stream.get("duration_ts"))
    except (TypeError, ValueError):
        raise EngineError("input_invalid", "the audio mix does not declare its length") from None
    if not str(stream.get("codec_name", "")).startswith("pcm_"):
        raise EngineError("input_invalid", "the audio mix must be uncompressed PCM")
    if rate != audio["sample_rate"] or channels != audio["channels"]:
        raise EngineError("input_invalid",
                          f"the audio mix is {rate} Hz x{channels}; the plan says "
                          f"{audio['sample_rate']} Hz x{audio['channels']}")
    total = media["clock"]["total_samples"]
    if not total <= samples <= audio["samples"]:
        raise EngineError("input_invalid",
                          f"the audio mix has {samples} samples; the plan needs between "
                          f"{total} (narration) and {audio['samples']} (padded)")

    if media["captions"]["kind"] == "ass_burn":
        path = resolved[media["captions"]["ass_sha256"]]
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError):
            raise EngineError("input_invalid", "the caption file is not UTF-8 text") from None
        if "[Events]" not in text:
            raise EngineError("input_invalid", "the caption file is not an ASS script")
