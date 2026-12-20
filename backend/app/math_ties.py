"""Offline candidate only. No extra retrieval, target labels or changes to RRF scores."""
from dataclasses import replace
import re
import unicodedata


def markers(value):
    # Narrow surface syntax. Never treat matching tokens as verification of a fact.
    value = unicodedata.normalize("NFKC", value).replace("−", "-")
    return frozenset("#" + token.replace(" ", "") for token in
                     re.findall(r"[+-] *[0-9]+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?", value))


def rerank(ranks, query_text, signatures):
    wanted = markers(query_text)

    def priority(row):
        key, score = row
        return -score, -len(wanted & signatures[key]), key

    return replace(ranks, fused=tuple(sorted(ranks.fused, key=priority)))
