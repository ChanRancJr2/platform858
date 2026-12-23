from academy.search import rewrite,fuse,neighbors


def test_rewrite_and_fuse():
    assert "采样" in rewrite("频谱混叠怎么办")
    result,score=fuse([["A","B"],["C","B"]])
    assert result==["B","A","C"]
    assert score["B"]==2/62


def test_linked_lesson_has_real_variants():
    items={str(i):dict(topic=t,attributes={"lesson":t},code=str(i),location="页",id=i)
           for i,t in enumerate(("conv","conv","shift"))}
    nearby=neighbors(items,"0","conv-001")
    assert len(nearby)==1 and nearby[0]["code"]=="1"


def test_family_links_only_the_recorded_lesson_without_duplicate_chunks():
    items={str(i):dict(topic="sample",attributes={"lesson":lesson},code=code,location=str(i),id=code)
           for i,(code,lesson) in enumerate([("note","a"),("clip","a"),("clip","a"),("other","b")])}
    paths=neighbors(items,"3","sample-02",{"note"})
    assert [p["code"] for p in paths]==["note","clip"]
    assert paths[1]["path"]==["family:sample-02","source:note","lesson:a","source:clip"]
    assert not neighbors(items,"0","unknown",{"missing"})


def test_lookup_rounds_filter_spurious_hits(monkeypatch):
    from academy import search
    calls=[]
    def retrieve(*args,**kwargs):
        calls.append(kwargs)
        return {"trace":[],"hits":[dict(kind="note",code="noise")] if len(calls)==1 else
                    [dict(kind="video",code="clip"),dict(kind="note",code="note")],
                "graph":[dict(path=["family:test",n],code=n) for n in ("note","clip")]}
    monkeypatch.setattr(search,"retrieve",retrieve)
    result=search.investigate(None,None,"复习","tutor","test")
    assert calls[1]["codes"]=={"note","clip"}
    assert result["rounds"][0]["missing"]==["note","video"] and not result["rounds"][1]["missing"]
    assert [r["code"] for r in result["hits"]]==["clip","note"]


def test_incomplete_evidence_is_reported(monkeypatch):
    from academy import search
    monkeypatch.setattr(search,"retrieve",lambda *a,**k:{"trace":[],"hits":[]})
    result=search.investigate(None,None,"复习","tutor","absent")
    assert not result["hits"] and "依据不足" in result["trace"][-1]
