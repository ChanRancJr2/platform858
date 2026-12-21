import pytest

from tests.quality_probe import distribution, guard


def test_observed_tail_uses_nearest_rank():
    assert distribution([i for i in range(100, 0, -1)]) == {"n":100, "p50":50, "p95":95, "p99":99, "max":100}
    assert distribution([1, 1, 2, 9])["p95"] == 9
    with pytest.raises(ValueError):
        distribution([])


@pytest.mark.parametrize("reason", ["memory", "system", "workspace", "time", "stop"])
def test_no_new_load_below_reserve(reason):
    state = dict(memory=4096, system=16, workspace=21, time=30, stop=False)
    guard(**state)
    state[reason] = True if reason == "stop" else 0
    with pytest.raises(RuntimeError, match=reason):
        guard(**state)


def test_stop_file_between_waves_prevents_more_work(tmp_path, monkeypatch, capsys):
    from tests import quality_probe as q

    path = tmp_path / "halt"
    monkeypatch.setattr(q, "STOP", path)
    monkeypatch.setattr(q, "memory_mib", lambda: 4096)
    monkeypatch.setattr(q, "resources", lambda: dict(memory=4096, system=16, workspace=21))
    seen = []

    def action(i):
        seen.append(i)
        if i == 0:
            path.touch(exist_ok=False)

    with pytest.raises(RuntimeError, match="stop"):
        q.Probe(None).measure("stop", 2, 5, action)
    assert sorted(seen) == [0, 1]
    out = capsys.readouterr().out
    assert '"stopped": true' in out and '"n": 2' in out and '"planned": 5' in out


def test_probe_retains_failure_without_retry(monkeypatch, capsys):
    from tests import quality_probe as q

    monkeypatch.setattr(q, "memory_mib", lambda: 4096)
    monkeypatch.setattr(q.Probe, "check", lambda self: None)
    seen = []

    def fail(i):
        seen.append(i)
        raise TimeoutError("must not log the body")

    with pytest.raises(RuntimeError, match="failed requests"):
        q.Probe(None).measure("timeout", 1, 4, fail)
    out = capsys.readouterr().out
    assert seen == [0] and "must not log" not in out
    assert '"TimeoutError": 1' in out and '"automatic_retries": 0' in out
