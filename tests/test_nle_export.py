"""Unit tests for nle_export.py."""

import xml.etree.ElementTree as ET
import pytest

import nle_export


def test_timecode_helpers():
    # 30 fps
    assert nle_export._sec_to_frames(1.0, 30.0) == 30
    assert nle_export._sec_to_frames(0.5, 30.0) == 15
    assert nle_export._frames_to_timecode(30, 30.0) == "00:00:01:00"
    assert nle_export._frames_to_timecode(3635, 30.0) == "00:02:01:05"


def test_generate_fcpxml_valid_structure():
    cuts = [(1.5, 5.0), (10.2, 16.8)]
    xml_str = nle_export.generate_fcpxml(
        clip_title="Test Viral Hook",
        source_media_path="/path/to/my_podcast.mp4",
        cut_ranges=cuts,
        width=1080,
        height=1920,
        fps=30.0,
        subtitles=[{"start": 2.0, "text": "Wait for it..."}]
    )

    assert "<?xml version" in xml_str
    # Extract XML without DOCTYPE line for python ElementTree validation
    clean_xml = "\n".join(line for line in xml_str.splitlines() if not line.startswith("<!DOCTYPE"))
    root = ET.fromstring(clean_xml)

    assert root.tag == "fcpxml"
    assert root.attrib.get("version") == "1.9"

    # Check resources
    resources = root.find("resources")
    assert resources is not None
    asset = resources.find("asset")
    assert asset is not None
    assert "my_podcast.mp4" in asset.attrib.get("name", "")

    # Check clips in spine
    spine = root.find(".//spine")
    assert spine is not None
    clips = spine.findall("asset-clip")
    assert len(clips) == 2

    # Check subtitle marker
    markers = spine.findall("marker")
    assert len(markers) == 1
    assert markers[0].attrib.get("value") == "Wait for it..."


def test_generate_premiere_xml_valid_structure():
    cuts = [(2.0, 7.0), (12.0, 18.0)]
    xml_str = nle_export.generate_premiere_xml(
        clip_title="Premiere Test Project",
        source_media_path="/media/vlog_interview.mp4",
        cut_ranges=cuts,
        width=1080,
        height=1920,
        fps=30.0
    )

    assert "<?xml version" in xml_str
    clean_xml = "\n".join(line for line in xml_str.splitlines() if not line.startswith("<!DOCTYPE"))
    root = ET.fromstring(clean_xml)

    assert root.tag == "xmeml"
    seq = root.find("sequence")
    assert seq is not None
    assert seq.find("name").text == "Premiere Test Project"

    # Video track items
    v_track = seq.find(".//video/track")
    assert v_track is not None
    v_items = v_track.findall("clipitem")
    assert len(v_items) == 2

    # Audio track items
    a_track = seq.find(".//audio/track")
    assert a_track is not None
    a_items = a_track.findall("clipitem")
    assert len(a_items) == 2


def test_generate_edl():
    cuts = [(0.0, 5.0), (10.0, 15.0)]
    edl_text = nle_export.generate_edl("EDL Project", cuts, fps=30.0)
    assert "TITLE: EDL PROJECT" in edl_text
    assert "001  AX" in edl_text
    assert "002  AX" in edl_text
    assert "00:00:00:00 00:00:05:00 00:00:00:00 00:00:05:00" in edl_text
