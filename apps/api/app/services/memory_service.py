"""Long-term memory for the follow-up agent.

The agent's memory lives in Hindsight (https://hindsight.ai): every visit, clinician
decision and angiography outcome is *retained* in one memory bank for the clinic,
tagged by patient and by event type. Before a visit the agent *recalls* what it knows
about the patient, and what the clinic's past outcomes taught it; *reflect* turns the
accumulated outcomes into lessons that are retained in turn.

When no Hindsight URL is configured (offline development, the test suite) a small
local memory with the same interface stands in, so the application still runs. It is
clearly reported as a fallback by ``status()`` and in every briefing.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from apps.api.app.core.config import Settings
from apps.api.app.core.logging import get_logger

BANK_NAME = "CardioScope clinic memory"
BANK_MISSION = (
    "You are the long-term memory of a cardiology follow-up assistant. Remember each "
    "patient's visits, the risk model's predictions at each visit, how their measurements "
    "changed, what the clinician decided and why, and what angiography later showed. "
    "Track which model warnings were confirmed or contradicted, so future briefings can "
    "say how far to trust them. This is decision support for clinicians, not diagnosis."
)


def patient_tag(patient_id: str) -> str:
    return f"patient:{patient_id}"


def event_tag(kind: str) -> str:
    return f"event:{kind}"


@dataclass
class MemoryItem:
    """One recalled memory, in a shape the API and the UI can show."""

    id: str
    text: str
    type: str | None = None
    occurred: str | None = None
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MemoryUnavailableError(RuntimeError):
    """The memory backend could not be reached or rejected the call."""


class MemoryBackend(Protocol):
    kind: str

    def ensure_bank(self) -> None: ...

    def retain(self, content: str, *, timestamp: datetime, tags: list[str], context: str,
               metadata: dict[str, str], document_id: str | None = None) -> None: ...

    def recall(self, query: str, *, tags: list[str], max_tokens: int = 2048,
               budget: str = "mid") -> list[MemoryItem]: ...

    def reflect(self, query: str, *, tags: list[str] | None = None) -> str: ...

    def reset(self) -> None: ...

    def status(self) -> dict[str, Any]: ...


# --------------------------------------------------------------------------- Hindsight


class HindsightMemory:
    """Memory in a Hindsight bank (Hindsight Cloud or a self-hosted server)."""

    kind = "hindsight"

    def __init__(self, settings: Settings, client: Any | None = None):
        self.bank = settings.hindsight_bank
        self.url = settings.hindsight_url
        self._api_key = settings.hindsight_api_key
        self._shared_client = client  # injected in tests
        self._local = threading.local()
        self._bank_ready = False
        self._lock = threading.Lock()

    @property
    def client(self) -> Any:
        """A Hindsight client for the calling thread.

        The client's synchronous methods run on the calling thread's event loop, and its
        HTTP session stays bound to the loop it was first used on. FastAPI serves requests
        from a pool of threads, so sharing one client fails with "Timeout context manager
        should be used inside a task"; each thread gets its own instead.
        """
        if self._shared_client is not None:
            return self._shared_client
        client = getattr(self._local, "client", None)
        if client is None:
            from hindsight_client import Hindsight  # imported lazily: optional dependency

            client = Hindsight(base_url=self.url, api_key=self._api_key, timeout=120.0)
            self._local.client = client
        return client

    def _call(self, action: str, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # the client raises several transport/API error types
            get_logger().warning("hindsight %s failed: %s", action, exc)
            raise MemoryUnavailableError(f"Hindsight {action} failed: {exc}") from exc

    def ensure_bank(self) -> None:
        with self._lock:
            if self._bank_ready:
                return
            self._call(
                "create_bank",
                self.client.create_bank,
                bank_id=self.bank,
                name=BANK_NAME,
                mission=BANK_MISSION,
                disposition_skepticism=4,  # outcomes outrank predictions
                disposition_literalism=4,  # clinical facts are kept as stated
                disposition_empathy=2,
            )
            self._bank_ready = True

    def retain(self, content, *, timestamp, tags, context, metadata, document_id=None):
        self.ensure_bank()
        self._call(
            "retain",
            self.client.retain,
            bank_id=self.bank,
            content=content,
            timestamp=timestamp,
            context=context,
            metadata=metadata,
            tags=tags,
            document_id=document_id,
        )

    def recall(self, query, *, tags, max_tokens=2048, budget="mid"):
        self.ensure_bank()
        response = self._call(
            "recall",
            self.client.recall,
            bank_id=self.bank,
            query=query,
            tags=tags,
            tags_match="any_strict",
            max_tokens=max_tokens,
            budget=budget,
        )
        items = []
        for result in response.results or []:
            occurred = result.occurred_start or result.mentioned_at
            items.append(
                MemoryItem(
                    id=str(result.id),
                    text=result.text,
                    type=result.type,
                    occurred=occurred.isoformat() if hasattr(occurred, "isoformat") else occurred,
                    tags=list(result.tags or []),
                )
            )
        return items

    def reflect(self, query, *, tags=None):
        self.ensure_bank()
        kwargs: dict[str, Any] = {"bank_id": self.bank, "query": query, "budget": "mid"}
        if tags:
            kwargs.update(tags=tags, tags_match="any_strict")
        response = self._call("reflect", self.client.reflect, **kwargs)
        return (response.text or "").strip()

    def reset(self) -> None:
        with self._lock:
            try:
                self.client.delete_bank(self.bank)
            except Exception as exc:  # a missing bank is fine
                get_logger().info("hindsight delete_bank: %s", exc)
            self._bank_ready = False

    def status(self) -> dict[str, Any]:
        try:
            version = self.client.get_version()
            return {"backend": self.kind, "connected": True, "bank": self.bank,
                    "detail": f"Hindsight {getattr(version, 'api_version', '')}".strip()}
        except Exception as exc:
            return {"backend": self.kind, "connected": False, "bank": self.bank,
                    "detail": f"Hindsight is configured at {self.url} but did not answer: {exc}"}


# --------------------------------------------------------------------------- local fallback

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "and", "or", "of", "for", "to", "in", "on", "at", "is", "was", "with", "what",
         "how", "this", "that", "patient", "by", "from", "as", "be", "it", "its", "their"}


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1}


class LocalMemory:
    """A JSON-file memory used when Hindsight is not configured.

    Recall is tag filtering plus keyword overlap, newest first; reflect summarizes the
    stored outcome records. Good enough to run the app offline and in tests; it does not
    extract facts, consolidate observations or reason the way Hindsight does.
    """

    kind = "local"

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, records: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(records, indent=1), encoding="utf-8")

    def ensure_bank(self) -> None:
        return None

    def retain(self, content, *, timestamp, tags, context, metadata, document_id=None):
        with self._lock:
            records = self._load()
            records.append(
                {
                    "id": uuid.uuid4().hex[:12],
                    "text": content,
                    "type": "experience" if "event:outcome" in tags or "event:lesson" in tags else "world",
                    "occurred": timestamp.isoformat(),
                    "tags": tags,
                    "context": context,
                    "metadata": metadata,
                }
            )
            self._save(records)

    def recall(self, query, *, tags, max_tokens=2048, budget="mid"):
        wanted = set(tags)
        query_words = _words(query)
        with self._lock:
            records = [r for r in self._load() if not wanted or wanted & set(r["tags"])]
        scored = sorted(
            records,
            key=lambda r: (len(query_words & _words(r["text"])), r["occurred"]),
            reverse=True,
        )
        budget_chars, items = max_tokens * 4, []
        for record in scored:
            budget_chars -= len(record["text"])
            if budget_chars < 0:
                break
            items.append(MemoryItem(record["id"], record["text"], record["type"], record["occurred"], record["tags"]))
        return items

    def reflect(self, query, *, tags=None):
        outcomes = self.recall(query, tags=tags or [event_tag("outcome")], max_tokens=8000)
        if not outcomes:
            return "No angiography outcomes have been recorded yet, so there is nothing to learn from."
        lines = [f"- {item.text}" for item in sorted(outcomes, key=lambda i: i.occurred or "")]
        return "Recorded outcomes (local fallback memory, not summarized by Hindsight):\n" + "\n".join(lines)

    def reset(self) -> None:
        with self._lock:
            if self.path.exists():
                self.path.unlink()

    def status(self) -> dict[str, Any]:
        return {
            "backend": self.kind,
            "connected": True,
            "bank": str(self.path.name),
            "detail": "Hindsight is not configured (set HINDSIGHT_URL); using the local fallback memory.",
        }


def create_memory(settings: Settings) -> MemoryBackend:
    if settings.hindsight_url:
        return HindsightMemory(settings)
    return LocalMemory(settings.followup_dir / "local_memory.json")


def utc(date_text: str) -> datetime:
    """A visit date (YYYY-MM-DD) as a UTC timestamp at 09:00, for Hindsight's temporal index."""
    day = datetime.fromisoformat(date_text)
    return day.replace(hour=9, tzinfo=timezone.utc) if day.tzinfo is None else day
