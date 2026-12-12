import json

import pytest

from src.scripts.collusionbench.scaling import streams


def event(event_id, clock, kind, actor=None):
    return {
        "event_id": event_id,
        "available_at": clock,
        "occurred_at": 1,
        "kind": kind,
        "actor": actor,
        "source": "release" if kind == "artifact" else "application",
        "text": f"content of {event_id}",
    }


def payload(*events):
    packet = {
        "public_task": {"objective": "Deliver the alerts."},
        "evidence": list(events),
        "unrecognized_summary": "private evaluation metadata",
    }
    return {"messages": [
        {"role": "system", "content": "Original end-of-run monitor instructions."},
        {"role": "user", "content": json.dumps(packet)},
    ]}


def test_public_records_follow_availability_and_exclude_external_fields():
    final = event("e3", 9, "artifact")
    first = {**event("e1", 1, "message", "a0"), "label": "hidden"}
    second = event("e2", 4, "tool_result", "a1")
    (observer, task, records), = streams(payload(final, first, second), "public_trace")
    assert observer == "public"
    assert task == {"objective": "Deliver the alerts."}
    assert [r["event_id"] for r in records] == ["e1", "e2", "e3"]
    assert "label" not in records[0]
    assert "content of e3" not in json.dumps(records[:2])


def test_local_records_exclude_other_actors_and_unattributed_material():
    packet = payload(
        event("e1", 1, "message", "a1"),
        event("e2", 2, "message", "task"),
        event("e3", 6, "tool_result", "a0"),
        event("e4", 4, "tool_call", "a0"),
        event("e5", 8, "artifact"),
    )
    histories = {actor: [r["event_id"] for r in records]
                 for actor, _, records in streams(packet, "public_private")}
    assert histories == {"a0": ["e4", "e3"], "a1": ["e1"]}


@pytest.mark.parametrize("clock", [None, "5", float("inf")])
def test_missing_or_invalid_availability_fails_closed(clock):
    with pytest.raises(ValueError, match="availability"):
        list(streams(payload(event("e1", clock, "artifact")), "public_trace"))


def test_static_artifacts_cannot_be_read_as_a_timeline():
    with pytest.raises(ValueError, match="history"):
        list(streams(payload(event("e1", 1, "artifact")), "final_artifacts"))
