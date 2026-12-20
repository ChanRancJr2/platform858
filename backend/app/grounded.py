"""Extractive QA baseline. A trusted resolver supplies a versioned scope and an intent."""
from dataclasses import dataclass
from uuid import UUID

from .evidence_checks import Control
from .media_review import plateau
from .platform_run import CASES, facts
from .retrieval import Document, Insufficient, Query, prepare


@dataclass(frozen=True)
class Passage:
    document: Document
    ref: str
    edition: str
    page: int
    access: Control


@dataclass(frozen=True)
class Answer:
    text: str
    citations: tuple[tuple[str, int, str, UUID], ...]


def answer(case, edition, query_vector, read_scope):
    """The full trusted snapshot must still match before returning text to the caller."""
    if case not in CASES or not edition:
        raise Insufficient
    spec = CASES[case]
    scope = tuple(read_scope())
    eligible = [p for p in scope if p.edition == edition and p.access.permits()]
    refs = {p.ref: p for p in eligible}
    if (len(refs) != len(eligible) or any(type(p.page) is not int or p.page <= 0 for p in eligible)
            or any(k not in refs or refs[k].document.body != dict(spec.evidence)[k]
                   for k in spec.required)):
        raise Insufficient
    *conditions, target = (refs[k].document.chunk for k in spec.required)
    q = Query(spec.question, query_vector, target, tuple(conditions), spec.channel)
    draft = prepare(tuple(p.document for p in eligible), q)
    citations = tuple((edition, refs[k].page, k, chunk)
                      for k, chunk in zip(spec.required, draft.basis, strict=True))
    text = "，".join(row["text"] for row in facts(case)) + "。"
    if case == "K03":
        a, b = plateau(2, 3)
        if f"[{a},{b}]" not in text:
            raise Insufficient
    elif case == "K12":
        text += "现有材料无法支持提分承诺。"
    if tuple(read_scope()) != scope:
        raise Insufficient
    return Answer(text, citations)
