"""Subscribe, disconnect, re-submit the same request, then resume from the last SSE ID."""
from __future__ import annotations
from contextlib import closing
import json
from uuid import uuid4
from .latency import client_for
from .files import EVIDENCE
from ..settings import Settings


def observe(client):
    payload=dict(key="sse-"+uuid4().hex,query="在职复习的一周安排",explain=True)
    uid=client.post("/api/search",json=payload).raise_for_status().json()["job"]
    url="/api/jobs/"+uid
    events=url+"/events"
    with client.stream("GET",events,timeout=200) as response:
        response.raise_for_status()
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if line.startswith("data:"):
                first=json.loads(line[5:])
                break
    cursor=first["seq"]
    same=client.post("/api/search",json=payload).raise_for_status().json()["job"]
    assert same==uid
    changes=[]
    with client.stream("GET",events,headers={"Last-Event-ID":str(cursor)},timeout=210) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith("data:"):continue
            item=json.loads(line[5:])
            if "seq" in item:changes.append(item["seq"])
            else:
                assert item["state"]=="succeeded"
                break
    final=client.get(url).raise_for_status().json()
    seqs=[x["seq"] for x in final["events"]]
    assert changes and seqs==[cursor,*changes] and len(seqs)==len(set(seqs))
    assert final["state"]=="succeeded" and final["attempt"]==1 and final["result"]["answer"]
    return dict(job=uid,attempt=final["attempt"],same_job=same==uid,last_id=cursor,received_after=changes,
                persisted=seqs,state=final["state"],model=final["result"]["model"],call=final["result"]["call"],
                citation=final["result"]["citation"],usage=final["result"]["usage"])


if __name__=="__main__":
    with closing(client_for(Settings.read())) as c:proof=observe(c)
    (EVIDENCE/"sse.json").write_text(json.dumps(proof,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(proof)
