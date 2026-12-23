"""Portable, versioned observations. Root paths are never part of evidence."""
import json
from pathlib import Path
from ..settings import ROOT
from ..fixtures import fingerprint

VERSION="858.small.1"
EVIDENCE=ROOT/"docs"/"evidence"
DEFAULT=EVIDENCE/"samples"


def save(code,records,folder=DEFAULT):
    folder.mkdir(exist_ok=True,parents=True)
    target=folder/(code+".jsonl")
    temp=target.with_suffix(".tmp")
    with temp.open("w",encoding="utf8",newline="\n") as f:
        for rec in records:
            assert rec["id"] and rec["source"]
            print(json.dumps(dict(rec,metric=code,version=VERSION),ensure_ascii=False,
                             separators=(",",":"),allow_nan=False,default=str),file=f)
    temp.replace(target)
    print(code,len(records),fingerprint(records)[:12],flush=True)


def read(path):
    with Path(path).open(encoding="utf-8-sig") as f:
        return [json.loads(line) for line in f if line.strip()]
