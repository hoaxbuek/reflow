from concurrent.futures import ThreadPoolExecutor
from threading import Lock

import pytest

from lol_agent.data_sources.cn import lcu


@pytest.fixture(autouse=True)
def reset_auto_credentials_cache(monkeypatch):
    monkeypatch.setattr(lcu, "_auto_credentials_cache", None)


def test_failure_cooldown_suppresses_repeated_process_probes(monkeypatch):
    now = [100.0]
    probes = []
    monkeypatch.setattr(lcu, "monotonic", lambda: now[0])

    def failing_probe():
        probes.append(1)
        raise lcu.ClientError("未检测到客户端")

    monkeypatch.setattr(lcu, "_probe_windows_credentials", failing_probe)
    for _ in range(20):
        with pytest.raises(lcu.ClientError, match="未检测到客户端"):
            lcu.auto_credentials()
    assert len(probes) == 1

    now[0] += lcu._AUTO_CREDENTIALS_FAILURE_COOLDOWN + 0.1
    with pytest.raises(lcu.ClientError, match="未检测到客户端"):
        lcu.auto_credentials()
    assert len(probes) == 2


def test_concurrent_cache_misses_share_one_probe(monkeypatch):
    import time

    probes = []
    guard = Lock()
    expected = lcu.Credentials(51234, "pw-secret")

    def slow_probe():
        with guard:
            probes.append(1)
        time.sleep(0.05)
        return expected

    monkeypatch.setattr(lcu, "_probe_windows_credentials", slow_probe)
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda _: lcu.auto_credentials(), range(32)))
    assert results == [expected] * 32
    assert probes == [1]
    assert expected.password == "pw-secret"
    assert "pw-secret" not in repr(results[0])


def test_concurrent_failures_share_one_probe_and_cooldown(monkeypatch):
    import time

    probes = []
    guard = Lock()

    def slow_failing_probe():
        with guard:
            probes.append(1)
        time.sleep(0.05)
        raise lcu.ClientError("探测失败")

    monkeypatch.setattr(lcu, "_probe_windows_credentials", slow_failing_probe)
    with ThreadPoolExecutor(max_workers=16) as pool:
        outcomes = list(pool.map(_capture_error, range(24)))
    assert outcomes == ["探测失败"] * 24
    assert probes == [1]


def _capture_error(_):
    try:
        lcu.auto_credentials()
    except lcu.ClientError as exc:
        return str(exc)
    raise AssertionError("expected ClientError")


def test_lockfile_path_bypasses_auto_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(
        lcu, "_probe_windows_credentials",
        lambda: (_ for _ in ()).throw(AssertionError("lockfile 不应触发进程探测")),
    )
    lockfile = tmp_path / "lockfile"
    lockfile.write_text("LeagueClient:1234:56789:lockpass:https", encoding="utf-8")
    creds = lcu.credentials(lockfile)
    assert (creds.port, creds.password) == (56789, "lockpass")
