"""Trusted process adapter for the 0007 draft gateway. No public inference endpoint."""
from contextlib import contextmanager
from dataclasses import dataclass

from . import gateway as gw
from .call_ledger import Conflict, events
from .generation import Input, MAX_TOKENS, PROFILE, CONTROL, prompt, validate
from .local_process import ProcessFault
from .retrieval import Insufficient
from .vector_search import digest


@dataclass(frozen=True)
class Extraction(gw.Prepared):
    profile: str

    @property
    def evidence(self):
        q = self.job.brief.query
        return Input(q.terms, q.channel, tuple(body for _, body in self.items))

    @property
    def payload(self):
        if (self.profile not in (CONTROL, PROFILE) or self.slot != "draft"
                or self.mode != "final" or self.limit != MAX_TOKENS):
            raise Insufficient
        return prompt(self.evidence)

    @property
    def fingerprint(self):
        return digest((self.profile, self.mode, self.limit, self.items, self.payload.decode("utf8")))


def prepare(engine, job, read, profile):
    base = gw.prepare(engine, job, read, mode="final", limit=MAX_TOKENS)
    req = Extraction(**vars(base), profile=profile)
    prompt(req.evidence)
    if profile not in (CONTROL, PROFILE):
        raise Insufficient
    return req


@contextmanager
def _launch(engine, request, ticket):
    # Share the scope lock only through the actual handoff, never during inference.
    with engine.begin() as c:
        gw._authorized(c, request)
        if gw._find(c, request) != ticket or events(c, ticket.call) != {
                phase: request.fingerprint for phase in ("sent", "accepted", "started")}:
            raise Conflict
        yield


@dataclass(frozen=True)
class Report:
    state: str
    output_digest: str | None = None
    elapsed_ms: int | None = None
    first_json_ms: int | None = None
    peak_bytes: int | None = None


def execute(engine, request, ticket, runner):
    if not isinstance(request, Extraction) or request.profile != runner.profile:
        raise Conflict
    runner.check()
    if not gw.advance(engine, request, ticket, "started"):
        raise Conflict
    try:
        result = runner.run(request.payload, lambda: _launch(engine, request, ticket))
    except (ProcessFault, OSError) as exc:
        reason = exc.args[0] if isinstance(exc, ProcessFault) else "io"
        if reason in ("timeout", "io", "overflow", "transcript", "encoding"):
            gw.timeout(engine, ticket.call)
        else:
            gw.receipt(engine, ticket.call, None)
        return Report(reason)
    try:
        validate(request.evidence, result.raw)
    except Insufficient:
        gw.receipt(engine, ticket.call, None)
        state = "rejected"
    else:
        # The verified extract and references uniquely determine the approved channel copy.
        gw.receipt(engine, ticket.call, request.draft.copy)
        state = "verified"
    return Report(state, digest(result.raw), result.elapsed_ms, result.first_json_ms, result.peak_bytes)
