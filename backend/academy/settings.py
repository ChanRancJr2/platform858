"""Only connect to an explicitly provisioned local 858 stack."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path

from sqlalchemy import URL

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / ".local"
LOOPBACK = "127.0.0.1"
CONFIG = LOCAL / "resume" / "services.json"


@dataclass(frozen=True, repr=False)
class Settings:
    stack: str
    db_port: int
    redis_port: int
    web_port: int
    search_port: int
    trace_port: int
    password: str
    signing_secret: str

    @classmethod
    def read(cls, path: Path = CONFIG) -> Settings:
        if not path.is_file():
            raise RuntimeError("请先运行 python3.12 scripts/services.py up")
        config = cls(**json.loads(path.read_text(encoding="utf-8")))
        if config.stack not in {"course858", "course858test"} or len(config.password) < 32:
            raise ValueError("not an 858 local installation")
        return config

    @property
    def db(self):
        return URL.create("postgresql+psycopg", "academy", self.password, LOOPBACK, self.db_port, "course858")

    @property
    def redis(self):
        return f"redis://:{self.password}@{LOOPBACK}:{self.redis_port}/0"

    @property
    def origin(self):
        return f"http://{LOOPBACK}:{self.web_port}"

    @property
    def search(self):
        return f"http://{LOOPBACK}:{self.search_port}"

    def compose(self):
        return {**os.environ, "ACADEMY_PASSWORD": self.password, "ACADEMY_SECRET": self.signing_secret,
                "ACADEMY_DB_PORT": str(self.db_port), "ACADEMY_REDIS_PORT": str(self.redis_port),
                "ACADEMY_ES_PORT": str(self.search_port), "ACADEMY_TRACE_PORT": str(self.trace_port)}
