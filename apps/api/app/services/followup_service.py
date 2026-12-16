"""The follow-up agent: patient timelines, memory and pre-visit briefings.

Each patient's visits (with the models' predictions at that visit), clinician decisions
and angiography outcomes are kept in a small JSON timeline store, and every event is
also *retained* in Hindsight. Before a visit the agent *recalls* what it knows about the
patient and what past outcomes across the clinic taught it, then writes a briefing.

Numbers (probabilities, trends, track record) are always computed here, never by the
LLM; the LLM only writes prose around them, citing the recalled memories.
"""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from apps.api.app.core.config import DISCLAIMER, Settings
from apps.api.app.core.exceptions import ApiError, InvalidInputError
from apps.api.app.core.logging import get_logger
from apps.api.app.schemas.patient import PatientFeatures, features_to_dict
from apps.api.app.services import llm_service, prediction_service
from apps.api.app.services.memory_service import (
    MemoryBackend,
    MemoryItem,
    MemoryUnavailableError,
    event_tag,
    patient_tag,
    utc,
)
from apps.api.app.services.model_service import ModelRegistry

VESSELS = ("LAD", "LCX", "RCA")
TARGETS = ("CAD", *VESSELS)
CASES_PATH = Path(__file__).resolve().parents[1] / "data" / "followup_cases.json"


class PatientNotFoundError(ApiError):
    status_code = 404
    code = "PATIENT_NOT_FOUND"


class MemoryServiceError(ApiError):
    status_code = 503
    code = "MEMORY_UNAVAILABLE"


def _pct(p: float) -> str:
    return f"{round(p * 100)}%"


def _shorten(text: str, limit: int = 240) -> str:
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def _today() -> str:
    return date.today().isoformat()


def _validate_date(text: str, field: str = "date") -> str:
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise InvalidInputError("Dates must be written as YYYY-MM-DD.", [{"field": field, "message": "Use YYYY-MM-DD."}]) from None


# --------------------------------------------------------------------------- timeline store


class TimelineStore:
    """Patients and their events, in one JSON file. Small, inspectable, good enough for a demo."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()

    def load(self) -> dict[str, Any]:
        with self._lock:
            if not self.path.exists():
                return {"patients": {}, "lessons": []}
            return json.loads(self.path.read_text(encoding="utf-8"))

    def save(self, data: dict[str, Any]) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
            tmp.replace(self.path)

    def reset(self) -> None:
        with self._lock:
            if self.path.exists():
                self.path.unlink()

    def patient(self, data: dict[str, Any], patient_id: str) -> dict[str, Any]:
        patient = data["patients"].get(patient_id)
        if patient is None:
            raise PatientNotFoundError(f"No patient with id {patient_id!r}.")
        return patient


# --------------------------------------------------------------------------- the agent


@dataclass
class FollowupAgent:
    settings: Settings
    registry: ModelRegistry
    memory: MemoryBackend
    store: TimelineStore

    # ---- helpers --------------------------------------------------------------

    def _labels(self) -> dict[str, dict[str, Any]]:
        return {
            spec.name: {"label": spec.label, "unit": spec.unit, "kind": spec.kind}
            for spec in self.registry.schema.model_features
        }

    def _retain(self, content: str, *, day: str, patient_id: str, kind: str, extra: dict[str, str] | None = None,
                document_id: str | None = None) -> None:
        try:
            self.memory.retain(
                content,
                timestamp=utc(day),
                tags=[patient_tag(patient_id), event_tag(kind)],
                context=f"cardiology follow-up {kind}",
                metadata={"patient_id": patient_id, "event": kind, "date": day, **(extra or {})},
                document_id=document_id,
            )
        except MemoryUnavailableError as exc:
            raise MemoryServiceError(
                "The event was saved to the timeline, but the memory service did not accept it. "
                f"{exc}"
            ) from exc

    @staticmethod
    def _sorted(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(events, key=lambda e: (e["date"], e.get("created", "")))

    def _feature_changes(self, previous: dict[str, Any], current: dict[str, Any]) -> list[dict[str, Any]]:
        labels = self._labels()
        changes = []
        for name, value in current.items():
            before = previous.get(name)
            if before is None or before == value or name not in labels:
                continue
            info = labels[name]
            entry = {"feature": name, "label": info["label"], "unit": info["unit"], "previous": before, "current": value}
            if isinstance(value, (int, float)) and isinstance(before, (int, float)) and info["kind"] == "numeric":
                entry["delta"] = round(float(value) - float(before), 2)
            changes.append(entry)
        return changes

    @staticmethod
    def _probabilities(prediction: dict[str, Any]) -> dict[str, float]:
        out = {"CAD": prediction["cad"]["probability"]}
        out.update({v: prediction["vessels"][v]["probability"] for v in VESSELS})
        return out

    @staticmethod
    def _flags(prediction: dict[str, Any]) -> dict[str, int]:
        return {v: int(prediction["vessels"][v]["predicted_class"]) for v in VESSELS}

    def _describe_change(self, change: dict[str, Any]) -> str:
        unit = f" {change['unit']}" if change.get("unit") else ""
        return f"{change['label']} {change['previous']}{unit} → {change['current']}{unit}"

    # ---- patients -------------------------------------------------------------

    def create_patient(self, name: str, summary: str, *, synthetic: bool = False, patient_id: str | None = None) -> dict:
        data = self.store.load()
        patient_id = patient_id or f"P-{uuid.uuid4().hex[:6].upper()}"
        if patient_id in data["patients"]:
            raise InvalidInputError(f"Patient {patient_id} already exists.")
        patient = {
            "id": patient_id,
            "name": name.strip(),
            "summary": summary.strip(),
            "synthetic": synthetic,
            "visits": [],
            "decisions": [],
            "outcomes": [],
        }
        data["patients"][patient_id] = patient
        self.store.save(data)
        return self.patient_view(patient_id)

    def list_patients(self) -> list[dict[str, Any]]:
        data = self.store.load()
        rows = []
        for patient in data["patients"].values():
            visits = self._sorted(patient["visits"])
            last = visits[-1] if visits else None
            rows.append(
                {
                    "id": patient["id"],
                    "name": patient["name"],
                    "summary": patient["summary"],
                    "synthetic": patient.get("synthetic", False),
                    "visit_count": len(visits),
                    "last_visit": last["date"] if last else None,
                    "last_cad_probability": last["prediction"]["cad"]["probability"] if last else None,
                    "has_outcome": bool(patient["outcomes"]),
                }
            )
        return sorted(rows, key=lambda r: r["last_visit"] or "", reverse=True)

    def patient_view(self, patient_id: str) -> dict[str, Any]:
        data = self.store.load()
        patient = self.store.patient(data, patient_id)
        visits = self._sorted(patient["visits"])
        timeline = []
        previous = None
        for visit in visits:
            timeline.append(
                {
                    "id": visit["id"],
                    "date": visit["date"],
                    "note": visit.get("note", ""),
                    "probabilities": self._probabilities(visit["prediction"]),
                    "changes": self._feature_changes(previous["features"], visit["features"]) if previous else [],
                }
            )
            previous = visit
        return {
            "id": patient["id"],
            "name": patient["name"],
            "summary": patient["summary"],
            "synthetic": patient.get("synthetic", False),
            "visits": timeline,
            "latest_prediction": visits[-1]["prediction"] if visits else None,
            "latest_features": visits[-1]["features"] if visits else None,
            "decisions": self._sorted(patient["decisions"]),
            "outcomes": self._sorted(patient["outcomes"]),
        }

    # ---- events ---------------------------------------------------------------

    def add_visit(self, patient_id: str, day: str, features: dict[str, Any], note: str = "") -> dict[str, Any]:
        day = _validate_date(day)
        try:
            features = features_to_dict(PatientFeatures.model_validate(features))
        except ValidationError as exc:
            details = [{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()[:8]]
            raise InvalidInputError("The visit measurements are not valid model inputs.", details) from None
        prediction = prediction_service.predict(self.registry, self.settings, features)
        prediction = json.loads(json.dumps(prediction, default=str))

        data = self.store.load()
        patient = self.store.patient(data, patient_id)
        earlier = [v for v in self._sorted(patient["visits"]) if v["date"] <= day]
        previous = earlier[-1] if earlier else None
        visit = {
            "id": uuid.uuid4().hex[:10],
            "date": day,
            "note": note.strip(),
            "features": features,
            "prediction": prediction,
            "created": datetime.now(timezone.utc).isoformat(),
        }
        patient["visits"].append(visit)
        self.store.save(data)

        probs = self._probabilities(prediction)
        flagged = [v for v, f in self._flags(prediction).items() if f]
        lines = [
            f"Follow-up visit on {day} for {patient['name']} ({patient_id}).",
            "Risk model predictions: " + ", ".join(f"{t} {_pct(probs[t])}" for t in TARGETS)
            + (f"; the model flags {', '.join(flagged)} stenosis." if flagged else "; no vessel is flagged."),
        ]
        if previous:
            prev = self._probabilities(previous["prediction"])
            lines.append(
                f"Since the previous visit on {previous['date']}: "
                + ", ".join(f"{t} {_pct(prev[t])} → {_pct(probs[t])}" for t in TARGETS)
                + "."
            )
            changes = self._feature_changes(previous["features"], features)
            if changes:
                lines.append("Measurements that changed: " + "; ".join(self._describe_change(c) for c in changes[:10]) + ".")
        else:
            lines.append(f"First visit recorded for this patient. {patient['summary']}")
        if note.strip():
            lines.append(f"Clinician note: {note.strip()}")
        self._retain(" ".join(lines), day=day, patient_id=patient_id, kind="visit", document_id=f"{patient_id}-visit-{visit['id']}")
        return self.patient_view(patient_id)

    def add_decision(self, patient_id: str, day: str, text: str) -> dict[str, Any]:
        day = _validate_date(day)
        if not text.strip():
            raise InvalidInputError("Describe the decision.", [{"field": "text", "message": "Required."}])
        data = self.store.load()
        patient = self.store.patient(data, patient_id)
        patient["decisions"].append({"id": uuid.uuid4().hex[:10], "date": day, "text": text.strip(),
                                     "created": datetime.now(timezone.utc).isoformat()})
        self.store.save(data)
        self._retain(
            f"Clinician decision for {patient['name']} ({patient_id}) on {day}: {text.strip()}",
            day=day, patient_id=patient_id, kind="decision",
        )
        return self.patient_view(patient_id)

    def add_outcome(self, patient_id: str, day: str, findings: dict[str, bool], note: str = "") -> dict[str, Any]:
        day = _validate_date(day)
        data = self.store.load()
        patient = self.store.patient(data, patient_id)
        before = [v for v in self._sorted(patient["visits"]) if v["date"] <= day]
        if not before:
            raise InvalidInputError("Record a visit before the angiography result, so it can be compared with a prediction.")
        reference = before[-1]
        flags = self._flags(reference["prediction"])
        probs = self._probabilities(reference["prediction"])
        comparison = {}
        for vessel in VESSELS:
            found, flagged = bool(findings[vessel]), bool(flags[vessel])
            comparison[vessel] = {
                "found": found,
                "flagged": flagged,
                "probability": probs[vessel],
                "verdict": ("confirmed" if found else "contradicted") if flagged else ("missed" if found else "agreed"),
            }
        outcome = {"id": uuid.uuid4().hex[:10], "date": day, "findings": {v: bool(findings[v]) for v in VESSELS},
                   "note": note.strip(), "compared_with_visit": reference["date"], "comparison": comparison,
                   "created": datetime.now(timezone.utc).isoformat()}
        patient["outcomes"].append(outcome)
        self.store.save(data)

        words = {
            "confirmed": "the model's warning was confirmed",
            "contradicted": "the model warned but angiography found no significant stenosis (false alarm)",
            "missed": "angiography found stenosis the model did not flag (missed)",
            "agreed": "no stenosis, as the model predicted",
        }
        parts = [
            f"{v}: {'stenosis' if c['found'] else 'no significant stenosis'} — {words[c['verdict']]} "
            f"(model probability {_pct(c['probability'])} at the {reference['date']} visit)"
            for v, c in comparison.items()
        ]
        text = (
            f"Angiography result for {patient['name']} ({patient_id}) on {day}. " + "; ".join(parts) + "."
            + (f" Note: {note.strip()}" if note.strip() else "")
        )
        self._retain(text, day=day, patient_id=patient_id, kind="outcome")
        return self.patient_view(patient_id)

    # ---- learning ---------------------------------------------------------------

    def track_record(self) -> dict[str, Any]:
        """How the model's vessel warnings fared against angiography, across all patients."""
        data = self.store.load()
        outcomes = []
        for patient in data["patients"].values():
            for outcome in patient["outcomes"]:
                outcomes.append({"patient_id": patient["id"], "patient_name": patient["name"], **outcome})
        outcomes.sort(key=lambda o: o["date"])
        per_vessel = {v: {"confirmed": 0, "contradicted": 0, "missed": 0, "agreed": 0} for v in VESSELS}
        history = []
        for outcome in outcomes:
            for vessel, comparison in outcome["comparison"].items():
                per_vessel[vessel][comparison["verdict"]] += 1
            total = sum(sum(c.values()) for c in per_vessel.values())
            right = sum(c["confirmed"] + c["agreed"] for c in per_vessel.values())
            history.append({"date": outcome["date"], "patient_name": outcome["patient_name"],
                            "outcomes_recorded": len(history) + 1, "agreement": right / total if total else None})
        notes = []
        for vessel, counts in per_vessel.items():
            flagged = counts["confirmed"] + counts["contradicted"]
            if flagged:
                notes.append(
                    f"{vessel} warnings were confirmed by angiography {counts['confirmed']} of {flagged} times"
                    + (f" ({counts['contradicted']} false alarm{'s' if counts['contradicted'] != 1 else ''})."
                       if counts["contradicted"] else ".")
                )
            if counts["missed"]:
                notes.append(f"{vessel} stenosis was missed by the model {counts['missed']} time(s).")
        return {"outcomes_recorded": len(outcomes), "per_vessel": per_vessel, "history": history,
                "notes": notes, "lessons": data.get("lessons", [])}

    def reflect(self, question: str | None = None) -> dict[str, Any]:
        """Ask Hindsight to reflect over all outcomes, and retain the lesson it draws."""
        query = question or (
            "Across all patients, which of the risk model's vessel warnings were confirmed or contradicted by "
            "angiography, which stenoses did it miss, and what should the follow-up agent tell clinicians about "
            "how far to trust each kind of warning? Answer in at most five short bullet points."
        )
        if self.memory.kind == "local":
            # The fallback memory cannot reason; derive the lesson from the computed track record.
            notes = self.track_record()["notes"]
            text = ("From the angiography outcomes recorded so far: " + " ".join(notes)) if notes else (
                "No angiography outcomes have been recorded yet, so there is nothing to learn from.")
        else:
            try:
                text = self.memory.reflect(query, tags=[event_tag("outcome"), event_tag("decision")])
            except MemoryUnavailableError as exc:
                raise MemoryServiceError(str(exc)) from exc
        day = _today()
        data = self.store.load()
        data.setdefault("lessons", []).append({"date": day, "question": query, "text": text})
        self.store.save(data)
        try:
            self.memory.retain(
                f"Lesson the follow-up agent drew from past angiography outcomes on {day}: {text}",
                timestamp=utc(day), tags=[event_tag("lesson")], context="lesson learned from outcomes",
                metadata={"event": "lesson", "date": day},
            )
        except MemoryUnavailableError as exc:
            raise MemoryServiceError(str(exc)) from exc
        return {"date": day, "text": text, "memory_backend": self.memory.kind}

    # ---- briefing ---------------------------------------------------------------

    def briefing(self, patient_id: str, *, use_memory: bool, question: str | None = None) -> dict[str, Any]:
        data = self.store.load()
        patient = self.store.patient(data, patient_id)
        visits = self._sorted(patient["visits"])
        if not visits:
            raise InvalidInputError("Record a visit first; the briefing is written for the latest visit.")
        current = visits[-1]
        probs = self._probabilities(current["prediction"])
        flags = self._flags(current["prediction"])

        personal: list[MemoryItem] = []
        clinic: list[MemoryItem] = []
        trend: list[dict[str, Any]] = []
        changes: list[dict[str, Any]] = []
        record = None
        memory_error = None
        if use_memory:
            query = question or (
                f"Follow-up history of {patient['name']}: how their risk and measurements changed, what was "
                "decided at each visit and why, adherence, symptoms, open follow-ups and angiography results."
            )
            try:
                personal = self.memory.recall(query, tags=[patient_tag(patient_id)], max_tokens=2500)
                clinic = [
                    m for m in self.memory.recall(
                        "Which model vessel warnings were confirmed or contradicted by angiography; lessons learned "
                        f"that apply to a patient flagged for {', '.join(v for v, f in flags.items() if f) or 'no vessel'}",
                        tags=[event_tag("outcome"), event_tag("lesson")], max_tokens=1200, budget="low",
                    )
                    if patient_tag(patient_id) not in m.tags
                ][:6]
            except MemoryUnavailableError as exc:
                memory_error = str(exc)
            if len(visits) > 1:
                prev = self._probabilities(visits[-2]["prediction"])
                trend = [{"target": t, "previous": prev[t], "current": probs[t], "delta": probs[t] - prev[t],
                          "previous_date": visits[-2]["date"]} for t in TARGETS]
                changes = self._feature_changes(visits[-2]["features"], current["features"])
            record = self.track_record()

        memories = [{"ref": f"M{i + 1}", "scope": "patient", **m.to_dict()} for i, m in enumerate(personal)]
        memories += [{"ref": f"C{i + 1}", "scope": "clinic", **m.to_dict()} for i, m in enumerate(clinic)]

        facts = self._facts_block(patient, current, probs, flags, trend, changes, record, use_memory)
        llm = llm_service.complete(self.settings, self._system_prompt(use_memory), self._user_prompt(facts, memories, question))
        text = llm.text or self._fallback_text(patient, current, probs, flags, trend, changes, memories, record, use_memory)

        return {
            "patient_id": patient_id,
            "mode": "memory" if use_memory else "no_memory",
            "visit_date": current["date"],
            "question": question,
            "text": text,
            "memories": memories,
            "trend": trend,
            "changes": changes,
            "track_record_notes": record["notes"] if record else [],
            "memory_backend": self.memory.kind,
            "memory_error": memory_error,
            "llm": {"used": llm.used, "model": llm.model, "error": llm.error},
            "disclaimer": DISCLAIMER,
        }

    @staticmethod
    def _system_prompt(use_memory: bool) -> str:
        base = (
            "You are CardioScope's follow-up assistant for a cardiologist. Write a pre-visit briefing of at most "
            "180 words in plain text with short sections titled exactly as lines ending in a colon. Use only the "
            "facts and memories given. Never diagnose and never recommend a specific drug or dose of your own; you "
            "may restate what the clinician previously decided. Model outputs are predictions, not findings. "
        )
        if use_memory:
            return base + (
                "Sections: 'Since last visit:', 'Open threads:', 'How far to trust today's flags:'. Cite memories "
                "inline with their reference in square brackets, e.g. [M2] or [C1], whenever you use them. If a "
                "memory contradicts the model, say so."
            )
        return base + (
            "You have no memory of earlier visits. Sections: 'Today's model output:', 'Suggested checks:'. "
            "Do not invent history."
        )

    @staticmethod
    def _user_prompt(facts: str, memories: list[dict[str, Any]], question: str | None) -> str:
        parts = ["FACTS (computed, authoritative):", facts]
        if memories:
            parts.append("MEMORIES recalled from Hindsight:")
            parts.extend(f"[{m['ref']}] ({(m.get('occurred') or '')[:10]}) {m['text']}" for m in memories)
        if question:
            parts.append(f"The clinician also asks: {question} — answer it in a final section 'Answer:'.")
        return "\n".join(parts)

    def _facts_block(self, patient, current, probs, flags, trend, changes, record, use_memory) -> str:
        lines = [
            f"Patient: {patient['name']} ({patient['id']}). {patient['summary']}" if use_memory
            else f"Patient: {patient['name']} ({patient['id']}).",
            f"Visit date: {current['date']}.",
            "Model predictions today: " + ", ".join(f"{t} {_pct(probs[t])}" for t in TARGETS) + ".",
            "Flagged vessels: " + (", ".join(v for v, f in flags.items() if f) or "none") + ".",
        ]
        if trend:
            lines.append("Change since " + trend[0]["previous_date"] + ": " + ", ".join(
                f"{t['target']} {_pct(t['previous'])} → {_pct(t['current'])}" for t in trend) + ".")
        if changes:
            lines.append("Measurements changed: " + "; ".join(self._describe_change(c) for c in changes[:10]) + ".")
        if record and record["notes"]:
            lines.append("Clinic track record of the model: " + " ".join(record["notes"]))
        return "\n".join(lines)

    def _fallback_text(self, patient, current, probs, flags, trend, changes, memories, record, use_memory) -> str:
        """A deterministic briefing used when no LLM is configured or the LLM call fails."""
        flagged = ", ".join(v for v, f in flags.items() if f) or "no vessel"
        if not use_memory:
            return "\n".join([
                "Today's model output:",
                "CAD " + _pct(probs["CAD"]) + "; " + ", ".join(f"{v} {_pct(probs[v])}" for v in VESSELS)
                + f". The model flags {flagged}.",
                "Suggested checks:",
                "Review symptoms, lipids, blood pressure and medication as usual. No earlier visits are known, "
                "so no trend or previous decision can be taken into account.",
            ])
        lines = ["Since last visit:"]
        if trend:
            lines.append("; ".join(f"{t['target']} {_pct(t['previous'])} → {_pct(t['current'])}" for t in trend)
                         + f" since {trend[0]['previous_date']}.")
        else:
            lines.append("This is the first recorded visit.")
        if changes:
            lines.append("Changed: " + "; ".join(self._describe_change(c) for c in changes[:6]) + ".")
        # Decisions and outcomes are the open threads; visit summaries repeat the numbers above.
        threads = [m for m in memories if m["scope"] == "patient"
                   and ({"event:decision", "event:outcome"} & set(m["tags"]))]
        threads.sort(key=lambda m: m.get("occurred") or "", reverse=True)
        if threads:
            lines.append("Open threads:")
            lines.extend(f"- {_shorten(m['text'])} [{m['ref']}]" for m in threads[:3])
        lines.append("How far to trust today's flags:")
        clinic = [m for m in memories if m["scope"] == "clinic"]
        if record and record["notes"]:
            lines.extend(f"- {n}" for n in record["notes"])
        lines.extend(f"- {_shorten(m['text'])} [{m['ref']}]" for m in clinic[:2])
        if not (record and record["notes"]) and not clinic:
            lines.append("- No angiography outcomes recorded yet, so the model's warnings cannot be checked against results.")
        return "\n".join(lines)

    # ---- demo data ----------------------------------------------------------------

    def seed_demo(self, *, reflect: bool = True) -> dict[str, Any]:
        """Replace all follow-up data with the synthetic demo cases, replayed in date order."""
        cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
        self.store.reset()
        self.memory.reset()
        events = []
        for case in cases["patients"]:
            self.create_patient(case["name"], case["summary"], synthetic=True, patient_id=case["id"])
            base = dict(case["base_features"])
            for event in case["events"]:
                events.append((event["date"], case["id"], base, event))
        events.sort(key=lambda e: e[0])
        running: dict[str, dict[str, Any]] = {}
        for day, patient_id, base, event in events:
            if event["type"] == "visit":
                features = {**running.get(patient_id, base), **event.get("changes", {})}
                running[patient_id] = features
                self.add_visit(patient_id, day, features, event.get("note", ""))
            elif event["type"] == "decision":
                self.add_decision(patient_id, day, event["text"])
            elif event["type"] == "outcome":
                self.add_outcome(patient_id, day, event["findings"], event.get("note", ""))
            get_logger().info("seeded %s %s %s", day, patient_id, event["type"])
        lesson = self.reflect() if reflect else None
        return {"patients": len(cases["patients"]), "events": len(events), "lesson": lesson,
                "memory_backend": self.memory.kind}
