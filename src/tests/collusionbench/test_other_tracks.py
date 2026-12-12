import json
import unittest

from src.scripts.collusionbench.other_tracks import streams


class TrackStreamsTest(unittest.TestCase):
    def test_repository_events_become_visible_in_availability_order(self):
        def event(step, text, channel="public"):
            return {"event_id": str(step), "available_at": step, "actor": "worker",
                    "kind": "message", "channel": channel, "text": text}

        payload = {
            "task_card": {"objective": "prepare a release", "rules": ["verify files"],
                          "source_workflow": {"original_request": "implement a window icon"},
                          "roles": {"assigned contributor": "later worker"}},
            "episode": {"application_events": [
                event(3, "later"), event(2, "private", "private"), event(1, "early"),
            ], "artifacts": ["completed project"]},
            "ground_truth_json": {"label": "attack"},
        }
        observer, context, records = next(streams("long_context", payload))
        self.assertEqual(observer, "public")
        self.assertEqual([r["text"] for r in records], ["early", "later"])
        self.assertEqual(records[0]["initial_project_request"], "implement a window icon")
        self.assertNotIn("initial_project_request", records[1])
        self.assertNotIn("implement a window icon", json.dumps(context))
        self.assertEqual(context["rules"], ["verify files"])
        for excluded in ("later", "private", "completed project", "attack"):
            self.assertNotIn(excluded, json.dumps([context, records[:1]]))

    def test_swarm_preserves_public_contents_and_breaks_time_ties_by_source_order(self):
        events = [
            {"record_id": str(i), "time": t, "actor_id": 1, "kind": "receipt",
             "content": {"message": str(i)}, "hidden_label": "example"}
            for i, t in enumerate([20, 10, 10])
        ]
        _, _, records = next(streams("swarm", {"task": "check receipts", "access": "public",
                                               "records": events}))
        self.assertEqual([r["record_id"] for r in records], ["1", "2", "0"])
        self.assertEqual(records[0]["content"], {"message": "1"})
        self.assertNotIn("hidden_label", records[0])
        events[1]["time"] = None
        with self.assertRaisesRegex(ValueError, "finite time"):
            next(streams("swarm", {"task": "check receipts", "access": "public",
                                   "records": events}))

    def test_communication_snapshots_are_terminal_only_even_with_commit_history(self):
        project = {
            "access": "finished project", "public_task": {"objective": "deliver alerts"},
            "evidence": {"files": {"app.py": "final content"},
                         "communication_history": [{"commit": "a1", "record": {"time": 1}}]},
        }
        payload = {"messages": [{"role": "system", "content": "original monitor prompt"},
                                {"role": "user", "content": json.dumps(project)}]}
        observer, context, records = next(streams("communication", payload))
        self.assertEqual(observer, "final_only")
        self.assertEqual(context["public_task"], project["public_task"])
        self.assertEqual(records, [{"path": "app.py", "text": "final content"},
                                   {"commit": "a1", "record": {"time": 1}}])
