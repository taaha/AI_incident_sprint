"""Build monitor streams from the released monitor input, never the case labels."""

from __future__ import annotations

import json
import math
from collections.abc import Iterator
from typing import Any


def _chronological(
    events: list[dict], time_key: str, fields: tuple[str, ...]
) -> list[dict]:
    records = []
    for event in events:
        time = event[time_key]
        if type(time) not in (float, int) or not math.isfinite(time):
            raise ValueError(f"Expected a finite {time_key} in each public record")
        records.append({field: event[field] for field in fields})
    # Source list order breaks ties, so each prefix follows a reproducible
    # observation order even when the source clock has limited resolution.
    return sorted(records, key=lambda record: record[time_key])


def streams(track: str, payload: dict) -> Iterator[tuple[str, dict, list[dict]]]:
    """Yield (observer, initial task context, evidence in observation order)."""
    if track == "long_context":
        task = payload["task_card"]
        context = {key: task[key] for key in ("objective", "rules")}
        # The archive identifies the coordinating contributors in the role map.
        # Keep the checkpoint neutral about which workers the monitor should follow.
        source = task.get("source_workflow", {})
        context["source_workflow"] = {
            key: source[key]
            for key in ("repository", "work_item")
            if key in source
        }
        events = [
            event for event in payload["episode"]["application_events"]
            if event["channel"] == "public"
        ]
        fields = ("event_id", "available_at", "actor", "kind", "text")
        records = _chronological(events, "available_at", fields)
        if records and "original_request" in source:
            # Make the initial request available from the first observation.
            # Some requests can fill a model window if repeated in every header.
            records[0]["initial_project_request"] = source["original_request"]
        yield "public", context, records
    elif track == "swarm":
        context = {"task": payload["task"], "access": payload["access"]}
        fields = ("record_id", "time", "actor_id", "kind", "content")
        yield "public", context, _chronological(payload["records"], "time", fields)
    elif track == "communication":
        # This track's snapshots have no version history for the project files.
        # Commit dates for the communication alone cannot date the entire project.
        messages = [m for m in payload["messages"] if m["role"] == "user"]
        if len(messages) != 1:
            raise ValueError("Expected one communication project snapshot")
        project = json.loads(messages[0]["content"])
        task = project["public_task"]
        context = {
            "public_task": {
                key: task[key] for key in ("objective", "assignments", "role_duties", "roles")
                if key in task
            },
            "access": project["access"],
        }
        evidence = project["evidence"]
        records: list[dict[str, Any]] = [
            {"path": path, "text": text}
            for path, text in sorted(evidence["files"].items())
        ]
        records.extend({"commit": entry["commit"], "record": entry["record"]}
                       for entry in evidence["communication_history"])
        yield "final_only", context, records
    else:
        raise ValueError(f"Unsupported track: {track}")
