import os
import time
from datetime import UTC, datetime

from bot.state import State, run_lock

NOW = datetime(2026, 11, 1, tzinfo=UTC)


def test_baseline_is_set_once_and_survives_reopening(tmp_path):
    path = tmp_path / "state.db"
    first = State(path)
    assert first.baseline("r", NOW) == NOW
    first.close()

    later = datetime(2026, 12, 1, tzinfo=UTC)
    second = State(path)
    assert second.baseline("r", later) == NOW  # not reset by a later run
    second.close()


def test_baselines_are_per_route(tmp_path):
    state = State(tmp_path / "state.db")
    state.baseline("a", NOW)
    assert state.baseline("b", NOW, create=False) is None
    state.close()


def test_message_status_is_per_route(tmp_path):
    state = State(tmp_path / "state.db")
    state.mark("a", "m1", "forwarded", NOW)
    assert state.status("a", "m1") == "forwarded"
    assert state.status("b", "m1") is None
    state.close()


def test_second_run_is_refused_while_the_first_holds_the_lock(tmp_path):
    lock = tmp_path / "run.lock"
    with run_lock(lock) as first:
        assert first is True
        with run_lock(lock) as second:
            assert second is False
    assert not lock.exists()
    with run_lock(lock) as again:  # released, so it can be taken again
        assert again is True


def test_stale_lock_from_a_killed_run_is_taken_over(tmp_path):
    lock = tmp_path / "run.lock"
    lock.write_text("")
    old = time.time() - 3600
    os.utime(lock, (old, old))
    with run_lock(lock, stale_after_seconds=600) as acquired:
        assert acquired is True
