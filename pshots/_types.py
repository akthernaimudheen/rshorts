"""_types.py — the public data types of render() and verify(). PRIVATE module;
the types are re-exported from `pshots` and that is the only way to reach them."""

from dataclasses import dataclass, field
from typing import Callable, Mapping


@dataclass(frozen=True)
class Toolchain:
    """Where the media tools are. Names are looked up on PATH; paths are used as given."""

    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"


@dataclass(frozen=True)
class Inputs:
    """Media the caller supplies, by the hash the plan references.

    `artifacts` maps a sha256 to a local file (sources, the mix, the ASS file).
    `font_sets` maps a font-set hash (`pshots.font_set_sha256`) to a directory.
    The engine opens them read-only and proves they did not change.
    """

    artifacts: Mapping[str, str] = field(default_factory=dict)
    font_sets: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Control:
    """Caller hooks. `progress(stage, done, total)`; `cancelled()` is polled;
    `deadline` is a time.monotonic() value."""

    cancelled: Callable[[], bool] | None = None
    progress: Callable[[str, int, int], None] | None = None
    deadline: float | None = None


@dataclass(frozen=True)
class SegmentResult:
    scene_id: str
    conform_key: str
    frames: tuple
    path: str
    sha256: str
    bytes: int


@dataclass(frozen=True)
class VerifyResult:
    passed: bool
    checks: tuple
    output_path: str
    output_sha256: str | None
    output_bytes: int | None
    frame_count: int | None
    max_deviation_ticks: int | None
    diagnostics: dict = field(default_factory=dict)

    def check(self, name: str):
        for item in self.checks:
            if item.name == name:
                return item
        raise KeyError(name)

    def failed(self) -> tuple:
        """Names of the gating checks that failed."""
        return tuple(item.name for item in self.checks
                     if item.severity == "error" and not item.passed)


@dataclass(frozen=True)
class RenderResult:
    output_path: str
    output_sha256: str
    output_bytes: int
    frame_count: int
    media_sha256: str
    segments: tuple
    verification: VerifyResult
    engine_version: str
    profile: dict
    toolchain: dict
    inputs: dict
    timings_ms: dict
    diagnostics: dict = field(default_factory=dict)

    def deterministic(self) -> dict:
        """Everything that must be identical for an identical plan, inputs and
        configuration. Paths and timings are excluded on purpose."""
        return {
            "engine_version": self.engine_version,
            "profile": dict(self.profile),
            "toolchain": dict(self.toolchain),
            "media_sha256": self.media_sha256,
            "frame_count": self.frame_count,
            "output_sha256": self.output_sha256,
            "output_bytes": self.output_bytes,
            "segments": [{"scene_id": s.scene_id, "conform_key": s.conform_key,
                          "frames": list(s.frames), "sha256": s.sha256, "bytes": s.bytes}
                         for s in self.segments],
            "inputs": {sha: dict(info) for sha, info in sorted(self.inputs.items())},
        }
