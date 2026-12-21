import pytest
from app.preview import mp4
from fastapi import Request


@pytest.mark.parametrize(
    ("ranges", "status", "body", "value"),
    [
        ([], 200, b"012345", None),
        (["bytes=0-"], 206, b"012345", "bytes 0-5/6"),
        (["bytes=2-4"], 206, b"234", "bytes 2-4/6"),
        (["bytes=-1"], 206, b"5", "bytes 5-5/6"),
        (["bytes=3-7"], 206, b"345", "bytes 3-5/6"),
        (["bytes=6-"], 416, b"", "bytes */6"),
        (["bytes=-0"], 416, b"", "bytes */6"),
        (["bytes=2-1"], 416, b"", "bytes */6"),
        (["bytes=1-3,4-5"], 200, b"012345", None),
        (["bytes=0-2", "bytes=4-"], 200, b"012345", None),
        (["bytes=" + ("9" * 5000) + "-1"], 200, b"012345", None),
    ],
)
def test_range(ranges, status, body, value):
    request = Request({"type": "http", "headers": [(b"range", r.encode()) for r in ranges]})
    r = mp4(request, b"012345")
    assert r.status_code == status and r.body == body
    assert r.headers.get("content-range") == value
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["accept-ranges"] == "bytes"


def test_if_range_without_validator_returns_full():
    request = Request({"type": "http", "headers": [(b"range", b"bytes=0-1"), (b"if-range", b'"old"')]})
    r = mp4(request, b"012345")
    assert r.status_code == 200 and r.body == b"012345"
