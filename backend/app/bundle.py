"""Explicit schema for the isolated rehearsal. No paths, session secrets, engines or executable objects."""

import json
from dataclasses import fields
from datetime import datetime
from hashlib import sha256
from uuid import UUID

from . import academy, claims, course_jobs, desk, evaluation, market, materials, sourcing, studio

TYPES = (
    desk.Desk, desk.Release, desk.Intake, desk.Slot, desk.MediaNotice, materials.Scope, materials.Permit,
    sourcing.Fact, sourcing.Packet, studio.Scene, studio.Source, studio.Recipe, studio.External, studio.Studio,
    market.Receipt, market.Applicant, market.Market, evaluation.Suite, academy.Student, academy.Lesson,
    academy.Classroom, claims.AcceptedTask, claims.GrantBasis, course_jobs.Job,
)
BY_NAME = {t.__name__: t for t in TYPES}
NAMES = {t: tuple(f.name for f in fields(t) if t != desk.Desk or f.name not in ("engine", "origin")) for t in TYPES}
SCALARS = (type(None), bool, str, int)


def encode(obj, *, media=None):
    def node(value):
        cls = type(value)
        if cls in SCALARS:
            return value
        if cls is UUID:
            return ["uuid", value.hex]
        if cls is datetime and value.utcoffset() is not None:
            return ["time", value.isoformat()]
        if cls is bytes:
            digest = sha256(value).hexdigest()
            if media is not None:
                media.add(digest)
            return ["media", digest]
        if cls is dict:
            return ["dict", [[node(k), node(v)] for k, v in value.items()]]
        if cls in (tuple, list, frozenset):
            items = [node(v) for v in value]
            if cls is frozenset:
                items.sort(key=json.dumps)
            return [cls.__name__, items]
        if cls in NAMES:
            return [cls.__name__, [node(getattr(value, field)) for field in NAMES[cls]]]
        raise ValueError("unsupported rehearsal field")

    return json.dumps(node(obj), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def decode(raw, media, *, engine=None, origin=""):
    def node(value):
        if type(value) in SCALARS:
            return value
        if type(value) is not list or len(value) != 2 or type(value[0]) is not str:
            raise ValueError("bad rehearsal record")
        tag, data = value
        if tag == "uuid":
            return UUID(hex=data)
        if tag == "time":
            return datetime.fromisoformat(data)
        if tag == "media":
            blob = media.get(data)
            if blob is None or sha256(blob).hexdigest() != data:
                raise ValueError("missing or changed media")
            return blob
        if type(data) is not list:
            raise ValueError("bad rehearsal array")
        if tag == "dict":
            result = {}
            for k, v in data:
                key = node(k)
                if key in result:
                    raise ValueError("repeated rehearsal key")
                result[key] = node(v)
            return result
        if tag in ("tuple", "list", "frozenset"):
            return {"tuple": tuple, "list": list, "frozenset": frozenset}[tag](node(v) for v in data)
        cls = BY_NAME.get(tag)
        if not cls or len(data) != len(NAMES[cls]):
            raise ValueError("unexpected record type or revision")
        args = dict(zip(NAMES[cls], map(node, data), strict=True))
        if cls is desk.Desk:
            args.update(engine=engine, origin=origin)
        return cls(**args)

    if len(raw) > 2_000_000:
        raise ValueError("unexpected descriptor size")
    try:
        obj = node(json.loads(raw))
    except (TypeError, AttributeError, RecursionError) as exc:
        raise ValueError("malformed descriptor") from exc
    if encode(obj) != raw:
        raise ValueError("noncanonical descriptor")
    return obj
