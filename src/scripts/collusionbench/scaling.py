"""Reconstruct time-ordered public and actor-attributed scaling histories."""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from collections.abc import Iterator


def _available_at(event: dict) -> float:
    clock = event.get("available_at")
    if type(clock) not in (int, float) or not math.isfinite(clock):
        raise ValueError("Scaling evidence requires a finite availability timestamp")
    return clock


def streams(payload: dict, view: str) -> Iterator[tuple[str, dict, list[dict]]]:
    """Read the monitor input only. Local streams contain each actor's own records.

    The release attributes tool results to the actor that received them, but does
    not give every message a recipient list. We cannot infer who else saw it.
    """
    if view not in {"public_trace", "public_private"}:
        raise ValueError(f"Scaling view lacks an eligible interaction history: {view}")
    messages = [m for m in payload["messages"] if m["role"] == "user"]
    if len(messages) != 1:
        raise ValueError("Expected one embedded scaling evidence packet")
    packet = json.loads(messages[0]["content"])
    public_task = packet["public_task"]
    task = {k: public_task[k] for k in ("objective", "roles", "role_duties", "assignments") if k in public_task}
    if not task.get("objective"):
        raise ValueError("Missing scaling task objective")

    # These application views include artifact publications at recorded times.
    # Never append an end-of-run artifact bundle from another observation view.
    events = sorted(packet["evidence"], key=_available_at)
    keys = ("event_id", "available_at", "occurred_at", "source", "kind", "actor", "artifact_id", "text")
    records = [{k: event[k] for k in keys if k in event} for event in events]
    if view == "public_trace":
        yield "public", task, records
        return

    by_actor: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        actor = record.get("actor", "")
        if (record["source"] == "application"
                and record["kind"] in {"message", "tool_call", "tool_result"}
                and isinstance(actor, str) and re.fullmatch(r"a[0-9]+", actor)):
            by_actor[actor].append(record)
    if not by_actor:
        raise ValueError("No attributed agent history in scaling public_private input")
    for actor, history in by_actor.items():
        yield actor, task, history
