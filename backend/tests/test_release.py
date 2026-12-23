"""Check the evidence bundle even when Docker and the model processes are stopped."""
import pytest
from academy.evaluations import verify_release as release


def test_offline_replay():
    release.run()


@pytest.mark.parametrize("failure",["missing_reply","degraded_grade","reused_evidence","model_meter","invisible_card"])
def test_corrupt_desktop_evidence_is_rejected(failure):
    d=release.load("desktop-journey")
    if failure=="missing_reply":
        d["sales"]["replies"].pop()
    elif failure=="degraded_grade":
        d["study"]["teacher_signed"]=False
    elif failure=="reused_evidence":
        d["study"]["search_rounds"][-1]["missing"]=["video"]
    elif failure=="model_meter":
        d["models"]["calls"][0]["tokens_in"]=0
    elif failure=="invisible_card":
        d["screenshots"]["publish"]="0"*64
    with pytest.raises(ValueError,match="证据不一致"):
        release.journey("desktop-journey",d)


def test_unpredicted_rare_class_is_not_excluded():
    scored=release.scores(["A","B"],["1","2"],["A","B"],["A","A"])
    assert scored["macro_f1"]==.3333 and scored["class_f1"]=={"A":.66667,"B":0}
    assert scored["errors"]==["2"]
