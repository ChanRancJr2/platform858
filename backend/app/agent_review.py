"""Optional, read-only F13 lab. Checkpoints can never authorize model calls."""
from typing import TypedDict
from uuid import UUID

from langchain_core.tools import StructuredTool
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import gateway
from .admissions import digest
from .call_ledger import Conflict, balance
from .metering import Cost, fits
from .retrieval import Insufficient


class State(TypedDict, total=False):
    binding: str
    action: str
    verified: bool


def _graph(saver):
    def clarify(state):
        # Replayed from the beginning. No I/O or side effects in the interrupted node.
        reply = interrupt({"need": "source_version"})
        if reply != state["binding"]:
            raise Conflict
        return {"verified": True}

    def route(state):
        return "clarify" if state["action"] == "request_input" else END

    builder = StateGraph(State)
    builder.add_node("clarify", clarify)
    builder.add_conditional_edges(START, route)
    builder.add_edge("clarify", END)
    return builder.compile(checkpointer=saver)


def _choose(action, version, supplied, request):
    """One proposal. No provider-generated argument is passed to a callable."""
    def lookup_version() -> bool:
        """Match the one current source to a trusted version reference."""
        return supplied == version

    def check_evidence() -> bool:
        """Confirm the reference after rechecking every input against the ceiling."""
        return (supplied == version and bool(request.draft.basis)
                and tuple(item[0] for item in request.items) == request.draft.basis
                and all(body.strip() for _, body in request.items))

    def request_input() -> bool:
        """Ask for a missing reference."""
        return supplied is None

    tools = {f.__name__: f for f in (lookup_version, check_evidence, request_input)}
    if type(action) is not str or action not in tools:
        raise Insufficient
    if not StructuredTool.from_function(tools[action]).invoke({}):
        raise Insufficient
    return action


def review(engine, saver, request, *, action=None, version: UUID | None = None,
           checkpoint: str | None = None):
    """Server-side only. None saver is the fixed baseline. Return status and opaque cursor."""
    if (type(request) is not gateway.Prepared or request.slot != "draft"
            or len(request.job.brief.sources) != 1
            or (version is not None and type(version) is not UUID)):
        raise Insufficient
    job = request.job
    expected = job.brief.sources[0].scope.version
    # A short task lock serializes concurrent resumes. Never wait for a person in this scope.
    with engine.begin() as conn:
        gateway._authorized(conn, request)
        if gateway._find(conn, request):
            return "reconcile", None
        book = balance(conn, job.task.task, job.task.step)
        if not fits(book.limits, book.used, Cost(1, len(request.payload), request.limit)):
            return "over_budget", None
        if saver is None:
            if action is not None or checkpoint is not None:
                raise Conflict
            if version is None:
                return "needs_input", None
            if version != expected:
                raise Insufficient
            return "verified", None

        thread = digest(("f13-v1", job.task.org, job.task.task, job.task.step, job.attempt))
        binding = digest((thread, job.recovery, job.brief.ceiling, expected, request.fingerprint))
        config = {"configurable": {"thread_id": thread}, "recursion_limit": 4}
        graph = _graph(saver)
        state = graph.get_state(config)
        if not state.values:
            if checkpoint is not None:
                raise Conflict
            choice = _choose(action, expected, version, request)
            graph.invoke({"binding": binding, "action": choice, "verified": version is not None},
                         config, durability="sync")
            state = graph.get_state(config)
        elif state.values.get("binding") != binding:
            raise Conflict
        elif checkpoint is not None:
            if action is not None or version != expected:
                raise Insufficient
            if (state.next != ("clarify",) or len(state.interrupts) != 1
                    or state.config["configurable"]["checkpoint_id"] != checkpoint):
                raise Conflict
            graph.invoke(Command(resume=binding), config, durability="sync")
            state = graph.get_state(config)
        elif action != state.values.get("action") or (
                version != (None if action == "request_input" else expected)):
            raise Conflict

        if state.values.get("binding") != binding:
            raise Conflict
        if state.next == ("clarify",) and len(state.interrupts) == 1:
            return "needs_input", state.config["configurable"]["checkpoint_id"]
        if state.next or state.values.get("verified") is not True:
            raise Conflict
        return "verified", None
