"""Check the isolated, restored media. External access and build-time downloads are not needed."""

from array import array
from hashlib import sha256
import os
from pathlib import Path
import subprocess
from time import monotonic

from .archives import safe
from .build import resources
from .stack import ensure

import course_sources


def executable():
    path = Path(os.environ["APP858_FFMPEG"]).resolve(strict=True)
    ensure(path.is_file() and course_sources.digest(path) == course_sources.FF_HASH, "unexpected media tool")
    return path


def inspect(directory):
    ff = executable()
    results = {}
    for course, (duration, _, audio) in course_sources.LESSONS.items():
        start = monotonic()
        status = resources(160)
        file = safe(directory / "source" / (course + ".mp4"))
        begin = audio[0][0]

        def decode(at, *options):
            cmd = [str(ff), "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
                   "-threads", "1", "-filter_threads", "1", "-protocol_whitelist", "file,pipe",
                   "-ss", str(at), "-i", str(file), *options, "pipe:1"]
            p = subprocess.run(cmd, capture_output=True, timeout=35)
            ensure(p.returncode == 0 and not p.stderr, "media decoding error")
            return p.stdout

        frames = []
        for at in (0, begin, duration - 2):
            raw = decode(at, "-frames:v", "1", "-an", "-vf", "scale=320:180",
                         "-pix_fmt", "rgb24", "-f", "rawvideo")
            ensure(len(raw) == 320 * 180 * 3 and len(set(raw)) >= 32, "missing restored frame")
            frames.append(sha256(raw).hexdigest())
        ensure(frames[0] != frames[1], "no lesson transition")
        sound = []
        for at, _ in audio:
            raw = decode(at, "-t", "2", "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le")
            peak = max(map(abs, array("h", raw)), default=0)
            ensure(len(raw) == 64000 and peak > 300, "missing course speech")
            sound.append(peak)
        results[course] = dict(duration=duration, frames=frames, audio_peaks=sound,
                               seconds=round(monotonic()-start, 3),
                               before_mib=status["available_mib"], after_mib=resources(160)["available_mib"])
    return results
