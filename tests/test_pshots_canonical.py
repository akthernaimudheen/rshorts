"""Canonical JSON gives every plan exactly one byte sequence, and so one name.

FIRST-PARTY TEST (Pshots P0). docs/pshots/EDITPLAN_V1.md §3.
"""

import hashlib

import pytest

import pshots
from pshots import CanonicalError

COMPOSED = "caf" + chr(0xE9)            # NFC
DECOMPOSED = "cafe" + chr(0x301)        # e + combining acute: the same word, not NFC


def test_key_order_and_whitespace_do_not_change_the_bytes():
    one = pshots.canonical_json({"b": 1, "a": [1, 2, {"d": None, "c": True}]})
    two = pshots.canonical_json({"a": [1, 2, {"c": True, "d": None}], "b": 1})
    assert one == two == b'{"a":[1,2,{"c":true,"d":null}],"b":1}'


def test_text_is_utf8_not_escaped():
    assert pshots.canonical_json({"t": COMPOSED}) == ('{"t":"%s"}' % COMPOSED).encode("utf-8")


def test_golden_bytes_and_hash_for_a_canvas():
    canvas = {"width": 1080, "height": 1920, "sar": {"num": 1, "den": 1},
              "pix_fmt": "yuv420p", "fps": {"num": 30, "den": 1}}
    golden = (b'{"fps":{"den":1,"num":30},"height":1920,"pix_fmt":"yuv420p",'
              b'"sar":{"den":1,"num":1},"width":1080}')
    assert pshots.canonical_json(canvas) == golden
    assert pshots.canonical_sha256(canvas) == hashlib.sha256(golden).hexdigest()


@pytest.mark.parametrize("value, path", [
    (1.0, "$"),
    ({"a": {"b": [1, 2.5]}}, "$.a.b[1]"),
    ({"x": float("nan")}, "$.x"),
])
def test_floats_are_refused_with_their_path(value, path):
    with pytest.raises(CanonicalError) as caught:
        pshots.canonical_json(value)
    assert caught.value.code == "plan.float_forbidden"
    assert caught.value.path == path


def test_integers_outside_the_javascript_safe_range_are_refused():
    assert pshots.canonical_json(pshots.MAX_SAFE_INTEGER) == str(pshots.MAX_SAFE_INTEGER).encode()
    with pytest.raises(CanonicalError) as caught:
        pshots.canonical_json({"n": pshots.MAX_SAFE_INTEGER + 1})
    assert caught.value.code == "plan.not_canonical"


def test_strings_must_already_be_nfc():
    assert pshots.canonical_json({"t": COMPOSED})
    with pytest.raises(CanonicalError) as caught:
        pshots.canonical_json({"t": DECOMPOSED})
    assert caught.value.code == "plan.not_canonical"
    with pytest.raises(CanonicalError):
        pshots.canonical_json({DECOMPOSED: 1})


def test_non_json_values_and_keys_are_refused():
    with pytest.raises(CanonicalError):
        pshots.canonical_json({1: "x"})
    with pytest.raises(CanonicalError) as caught:
        pshots.canonical_json({"s": {1, 2}})
    assert caught.value.code == "plan.wrong_type"


def test_deep_nesting_is_checked_without_recursion():
    value = 1
    for _ in range(20_000):
        value = [value]
    pshots.check_canonical(value)
    with pytest.raises(CanonicalError):
        pshots.check_canonical([value, 0.5])


def test_the_first_problem_is_reported_in_document_order():
    with pytest.raises(CanonicalError) as caught:
        pshots.canonical_json({"b": 2.0, "a": 1.5})
    assert caught.value.path == "$.a"


def test_parsing_round_trips_and_refuses_what_encoding_refuses():
    value = {"z": [1, None, True, COMPOSED], "a": {"n": -3}}
    encoded = pshots.canonical_json(value)
    assert pshots.parse_canonical_json(encoded) == value
    assert pshots.canonical_json(pshots.parse_canonical_json(encoded)) == encoded
    for text in ('{"a":1.5}', '{"a":1e3}', '{"a":NaN}', '{"a":Infinity}'):
        with pytest.raises(CanonicalError) as caught:
            pshots.parse_canonical_json(text)
        assert caught.value.code == "plan.float_forbidden"
    with pytest.raises(CanonicalError) as caught:
        pshots.parse_canonical_json('{"a":1,"a":2}')
    assert caught.value.code == "plan.not_canonical"
