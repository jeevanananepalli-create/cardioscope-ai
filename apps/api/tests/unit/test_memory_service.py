"""The Hindsight adapter, against a fake client (no server needed)."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from apps.api.app.core.config import Settings
from apps.api.app.services import llm_service
from apps.api.app.services.memory_service import (
    HindsightMemory,
    LocalMemory,
    MemoryUnavailableError,
    create_memory,
)


class FakeHindsight:
    def __init__(self, fail: bool = False):
        self.calls: list[tuple[str, dict]] = []
        self.fail = fail

    def create_bank(self, **kwargs):
        self.calls.append(("create_bank", kwargs))

    def retain(self, **kwargs):
        if self.fail:
            raise ConnectionError("down")
        self.calls.append(("retain", kwargs))

    def recall(self, **kwargs):
        self.calls.append(("recall", kwargs))
        result = SimpleNamespace(id="m1", text="LDL rose to 158", type="world",
                                 occurred_start=datetime(2026, 6, 12, tzinfo=timezone.utc),
                                 mentioned_at=None, tags=["patient:P-1"])
        return SimpleNamespace(results=[result])

    def reflect(self, **kwargs):
        self.calls.append(("reflect", kwargs))
        return SimpleNamespace(text="  LCX warnings were often false alarms.  ")


def _memory(fake):
    return HindsightMemory(Settings(hindsight_url="http://hindsight.test", hindsight_bank="bank-x"), client=fake)


def test_retain_creates_bank_once_and_passes_tags_and_time():
    fake = FakeHindsight()
    memory = _memory(fake)
    when = datetime(2026, 3, 10, 9, tzinfo=timezone.utc)
    for _ in range(2):
        memory.retain("visit", timestamp=when, tags=["patient:P-1", "event:visit"], context="c", metadata={"a": "b"})
    names = [name for name, _ in fake.calls]
    assert names == ["create_bank", "retain", "retain"]
    retain = fake.calls[1][1]
    assert retain["bank_id"] == "bank-x" and retain["timestamp"] == when
    assert retain["tags"] == ["patient:P-1", "event:visit"]


def test_recall_maps_results_and_filters_by_tag():
    fake = FakeHindsight()
    items = _memory(fake).recall("history", tags=["patient:P-1"])
    recall = dict(fake.calls)["recall"]
    assert recall["tags"] == ["patient:P-1"] and recall["tags_match"] == "any_strict"
    assert items[0].text == "LDL rose to 158" and items[0].occurred.startswith("2026-06-12")


def test_reflect_returns_trimmed_text():
    assert _memory(FakeHindsight()).reflect("q") == "LCX warnings were often false alarms."


def test_backend_errors_become_memory_unavailable():
    with pytest.raises(MemoryUnavailableError):
        _memory(FakeHindsight(fail=True)).retain(
            "x", timestamp=datetime.now(timezone.utc), tags=[], context="", metadata={}
        )


def test_create_memory_picks_backend(tmp_path):
    assert isinstance(create_memory(Settings(followup_dir=tmp_path)), LocalMemory)


def test_local_memory_filters_by_tag(tmp_path):
    memory = LocalMemory(tmp_path / "m.json")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    memory.retain("Ravi LDL 158", timestamp=now, tags=["patient:A"], context="", metadata={})
    memory.retain("Lakshmi normal CT", timestamp=now, tags=["patient:B"], context="", metadata={})
    assert [m.text for m in memory.recall("LDL", tags=["patient:A"])] == ["Ravi LDL 158"]


def test_llm_failure_falls_back(monkeypatch):
    def boom(*args, **kwargs):
        raise httpx.ConnectError("no network")

    monkeypatch.setattr(httpx, "post", boom)
    result = llm_service.complete(Settings(llm_api_key="k"), "s", "u")
    assert result.used is False and "failed" in result.error


def test_llm_not_configured():
    result = llm_service.complete(Settings(llm_api_key=None), "s", "u")
    assert result.used is False and result.text is None


def test_each_thread_gets_its_own_hindsight_client(monkeypatch):
    # The real client's HTTP session is bound to one event loop, and FastAPI serves
    # requests from several threads, so a shared client fails on a second thread.
    import threading

    import hindsight_client

    made = []

    class RecordingHindsight:
        def __init__(self, **kwargs):
            made.append(kwargs)

    monkeypatch.setattr(hindsight_client, "Hindsight", RecordingHindsight)
    memory = HindsightMemory(Settings(hindsight_url="https://hs.example", hindsight_api_key="k"))

    first = memory.client
    assert memory.client is first  # reused on the same thread

    seen = []
    worker = threading.Thread(target=lambda: seen.append(memory.client))
    worker.start()
    worker.join()

    assert seen[0] is not first
    assert len(made) == 2
    assert made[0] == {"base_url": "https://hs.example", "api_key": "k", "timeout": 120.0}
