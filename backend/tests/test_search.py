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
