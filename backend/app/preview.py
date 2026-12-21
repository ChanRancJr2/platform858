"""One byte range over an already authorized, immutable local MP4. RFC 9110 sections 14–15."""

import re

from fastapi import Request, Response


def mp4(request: Request, clip: bytes) -> Response:
    size = len(clip)
    headers = {
        "Accept-Ranges": "bytes",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Cache-Control": "no-store",
    }
    fields = request.headers.getlist("range")
    # There is no cache validator. An If-Range cannot match. Ignore malformed/multipart ranges.
    match = (
        re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", fields[0].strip(), re.IGNORECASE)
        if len(fields) == 1 and "if-range" not in request.headers
        else None
    )
    if not match or not any(match.groups()):
        return Response(clip, media_type="video/mp4", headers=headers)
    a, b = match.groups()
    first = int(a) if a else max(size - int(b), 0)
    last = min(size - 1, int(b)) if a and b else size - 1
    if first > last:
        return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
    headers["Content-Range"] = f"bytes {first}-{last}/{size}"
    return Response(clip[first : last + 1], status_code=206, media_type="video/mp4", headers=headers)
