"""Optional D85 adapter. redis-py remains a lab dependency."""
from collections import Counter
from uuid import UUID

from redis import RedisError


class SegmentCache:
    def __init__(self, client):
        self.client = client
        self.events = Counter()

    def read(self, key):
        try:
            raw = self.client.get(key)
            if raw is None:
                self.events["miss"] += 1
                return None
            if len(raw) > 3700:
                raise ValueError("oversize")
            chunks = tuple(UUID(value) for value in raw.split(","))
            if len(chunks) > 100 or len(set(chunks)) != len(chunks):
                raise ValueError("invalid page")
            self.events["hit"] += 1
            return chunks
        except (ValueError, RedisError):
            self.events["read_failure"] += 1
            return None

    def write(self, key, chunks):
        if not chunks:
            return
        try:
            self.client.set(key, ",".join(map(str, chunks)), ex=60)
            self.events["fill"] += 1
        except RedisError:
            self.events["write_failure"] += 1
