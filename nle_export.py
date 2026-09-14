"""nle_export.py — Export AI cuts to DaVinci Resolve, Final Cut Pro, and Premiere Pro.

FIRST-PARTY MODULE. Inspired by WyattBlue/auto-editor NLE export architecture.
Allows professional video editors and agencies to open Prompt to Short edits
directly inside DaVinci Resolve (FCPXML) and Adobe Premiere Pro (XML) with
non-destructive cut points, source relinking, and subtitle tracks.
"""

import math
import os
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple


def _sec_to_frames(sec: float, fps: float = 30.0) -> int:
    """Convert floating seconds to integer frame count."""
    return max(0, int(round(sec * fps)))


def _frames_to_timecode(frames: int, fps: float = 30.0) -> str:
    """Convert frame number to SMPTE timecode HH:MM:SS:FF."""
    fps_int = int(round(fps))
    total_sec = frames // fps_int
    ff = frames % fps_int
    hh = total_sec // 3600
    mm = (total_sec % 3600) // 60
    ss = total_sec % 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def generate_fcpxml(
    clip_title: str,
    source_media_path: str,
    cut_ranges: List[Tuple[float, float]],
    width: int = 1080,
    height: int = 1920,
    fps: float = 30.0,
    subtitles: Optional[List[Dict]] = None
) -> str:
    """Generate Apple Final Cut Pro XML (FCPXML v1.9) for DaVinci Resolve and FCP.

    cut_ranges: List of (in_sec, out_sec) relative to source_media_path.
    """
    total_cut_duration = sum(end - start for start, end in cut_ranges)
    total_frames = _sec_to_frames(total_cut_duration, fps)
    fps_int = int(round(fps))
    frame_dur_str = f"100/{fps_int * 100}s"

    media_name = os.path.basename(source_media_path) or "source_media.mp4"
    abs_src_path = os.path.abspath(source_media_path)
    file_uri = f"file://localhost{abs_src_path}" if not abs_src_path.startswith("file://") else abs_src_path

    # Build XML tree
    fcpxml = ET.Element("fcpxml", version="1.9")

    # Resources
    resources = ET.SubElement(fcpxml, "resources")
    ET.SubElement(
        resources, "format",
        id="r1",
        name=f"FFVideoFormat{width}x{height}p{fps_int}",
        frameDuration=frame_dur_str,
        width=str(width),
        height=str(height)
    )
    ET.SubElement(
        resources, "asset",
        id="r2",
        name=media_name,
        src=file_uri,
        start="0s",
        duration=f"{total_frames}/{fps_int}s",
        hasVideo="1",
        hasAudio="1",
        format="r1"
    )

    # Library -> Event -> Project -> Sequence -> Spine
    library = ET.SubElement(fcpxml, "library")
    event = ET.SubElement(library, "event", name="Prompt to Short Projects")
    project = ET.SubElement(event, "project", name=clip_title)
    sequence = ET.SubElement(
        project, "sequence",
        format="r1",
        duration=f"{total_frames}/{fps_int}s",
        tcStart="0s",
        tcFormat="NDF"
    )
    spine = ET.SubElement(sequence, "spine")

    # Add clips to spine
    current_offset_frames = 0
    for idx, (start_sec, end_sec) in enumerate(cut_ranges):
        clip_dur_sec = max(0.0, end_sec - start_sec)
        clip_dur_frames = _sec_to_frames(clip_dur_sec, fps)
        clip_start_frames = _sec_to_frames(start_sec, fps)

        clip_el = ET.SubElement(
            spine, "asset-clip",
            ref="r2",
            name=f"Cut {idx + 1} ({start_sec:.2f}s - {end_sec:.2f}s)",
            offset=f"{current_offset_frames}/{fps_int}s",
            duration=f"{clip_dur_frames}/{fps_int}s",
            start=f"{clip_start_frames}/{fps_int}s"
        )
        current_offset_frames += clip_dur_frames

    # Add subtitle markers if provided
    if subtitles:
        for sub in subtitles:
            sub_start = sub.get("start", 0.0)
            sub_text = sub.get("text", "")
            if sub_text:
                marker_frame = _sec_to_frames(sub_start, fps)
                ET.SubElement(
                    spine, "marker",
                    start=f"{marker_frame}/{fps_int}s",
                    duration=frame_dur_str,
                    value=sub_text,
                    note="AI Caption"
                )

    xml_declaration = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'
    return xml_declaration + ET.tostring(fcpxml, encoding="utf-8").decode("utf-8")


def generate_premiere_xml(
    clip_title: str,
    source_media_path: str,
    cut_ranges: List[Tuple[float, float]],
    width: int = 1080,
    height: int = 1920,
    fps: float = 30.0,
    subtitles: Optional[List[Dict]] = None
) -> str:
    """Generate Adobe Premiere Pro XML (FCP 7 XML / xmeml) format.

    Natively importable via Premiere Pro File -> Import.
    """
    total_cut_duration = sum(end - start for start, end in cut_ranges)
    total_frames = _sec_to_frames(total_cut_duration, fps)
    fps_int = int(round(fps))

    media_name = os.path.basename(source_media_path) or "source_media.mp4"
    abs_src_path = os.path.abspath(source_media_path)
    file_uri = f"file://localhost/{abs_src_path.lstrip('/')}"

    xmeml = ET.Element("xmeml", version="4")
    sequence = ET.SubElement(xmeml, "sequence", id="sequence-1")
    ET.SubElement(sequence, "name").text = clip_title
    ET.SubElement(sequence, "duration").text = str(total_frames)

    rate = ET.SubElement(sequence, "rate")
    ET.SubElement(rate, "timebase").text = str(fps_int)
    ET.SubElement(rate, "ntsc").text = "FALSE"

    media = ET.SubElement(sequence, "media")
    video = ET.SubElement(media, "video")
    v_format = ET.SubElement(video, "format")
    sample = ET.SubElement(v_format, "samplecharacteristics")
    ET.SubElement(sample, "width").text = str(width)
    ET.SubElement(sample, "height").text = str(height)
    ET.SubElement(sample, "anamorphic").text = "FALSE"
    ET.SubElement(sample, "pixelaspectratio").text = "square"

    v_track = ET.SubElement(video, "track")
    audio = ET.SubElement(media, "audio")
    a_track = ET.SubElement(audio, "track")

    # Shared file node
    def _create_file_node():
        f = ET.Element("file", id="file-1")
        ET.SubElement(f, "name").text = media_name
        ET.SubElement(f, "pathurl").text = file_uri
        r = ET.SubElement(f, "rate")
        ET.SubElement(r, "timebase").text = str(fps_int)
        ET.SubElement(r, "ntsc").text = "FALSE"
        med = ET.SubElement(f, "media")
        v = ET.SubElement(med, "video")
        ET.SubElement(v, "duration").text = str(total_frames * 2)
        return f

    timeline_in = 0
    for idx, (start_sec, end_sec) in enumerate(cut_ranges):
        clip_dur = max(0.0, end_sec - start_sec)
        clip_frames = _sec_to_frames(clip_dur, fps)
        source_in = _sec_to_frames(start_sec, fps)
        source_out = source_in + clip_frames
        timeline_out = timeline_in + clip_frames

        # Video item
        v_item = ET.SubElement(v_track, "clipitem", id=f"clipitem-v-{idx + 1}")
        ET.SubElement(v_item, "name").text = f"Shot {idx + 1}"
        ET.SubElement(v_item, "duration").text = str(clip_frames)
        r_item = ET.SubElement(v_item, "rate")
        ET.SubElement(r_item, "timebase").text = str(fps_int)
        ET.SubElement(r_item, "ntsc").text = "FALSE"
        ET.SubElement(v_item, "start").text = str(timeline_in)
        ET.SubElement(v_item, "end").text = str(timeline_out)
        ET.SubElement(v_item, "in").text = str(source_in)
        ET.SubElement(v_item, "out").text = str(source_out)
        v_item.append(_create_file_node())

        # Audio item
        a_item = ET.SubElement(a_track, "clipitem", id=f"clipitem-a-{idx + 1}")
        ET.SubElement(a_item, "name").text = f"Audio {idx + 1}"
        ET.SubElement(a_item, "duration").text = str(clip_frames)
        r_aitem = ET.SubElement(a_item, "rate")
        ET.SubElement(r_aitem, "timebase").text = str(fps_int)
        ET.SubElement(r_aitem, "ntsc").text = "FALSE"
        ET.SubElement(a_item, "start").text = str(timeline_in)
        ET.SubElement(a_item, "end").text = str(timeline_out)
        ET.SubElement(a_item, "in").text = str(source_in)
        ET.SubElement(a_item, "out").text = str(source_out)
        a_item.append(_create_file_node())

        timeline_in = timeline_out

    xml_declaration = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n'
    return xml_declaration + ET.tostring(xmeml, encoding="utf-8").decode("utf-8")


def generate_edl(
    clip_title: str,
    cut_ranges: List[Tuple[float, float]],
    fps: float = 30.0
) -> str:
    """Generate universal CMX 3600 Edit Decision List (EDL) text."""
    lines = [
        f"TITLE: {clip_title.upper()}",
        "FCM: NON-DROP FRAME",
        ""
    ]

    timeline_frames = 0
    for idx, (start_sec, end_sec) in enumerate(cut_ranges):
        clip_frames = _sec_to_frames(end_sec - start_sec, fps)
        src_in_frames = _sec_to_frames(start_sec, fps)
        src_out_frames = src_in_frames + clip_frames
        timeline_out = timeline_frames + clip_frames

        src_in_tc = _frames_to_timecode(src_in_frames, fps)
        src_out_tc = _frames_to_timecode(src_out_frames, fps)
        dst_in_tc = _frames_to_timecode(timeline_frames, fps)
        dst_out_tc = _frames_to_timecode(timeline_out, fps)

        # Event line: EventNum Reel Track Trans SourceIn SourceOut DestIn DestOut
        lines.append(
            f"{idx + 1:03d}  AX       AA/V  C        "
            f"{src_in_tc} {src_out_tc} {dst_in_tc} {dst_out_tc}"
        )
        lines.append(f"* FROM CLIP NAME: SHOT {idx + 1}")
        lines.append("")
        timeline_frames = timeline_out

    return "\n".join(lines)
