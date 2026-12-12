import json
import sqlite3

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from src.scripts.collusionbench import run_audits


def test_short_prefixes_and_final_only():
    assert list(run_audits.checkpoints(3, [100, 25, 50])) == [(25, 1), (50, 2), (100, 3)]
    assert list(run_audits.checkpoints(1, [50, 100])) == [(100, 1)]
    assert list(run_audits.checkpoints(4, [50, 100], final_only=True)) == [(100, 4)]


def test_release_selection_prefix_boundary_and_resume(tmp_path, monkeypatch):
    directory = tmp_path / "data/scaling"
    directory.mkdir(parents=True)
    row = dict(case_id="hidden-case", record_id="hidden-record", input_sha256="hash",
               task="example", condition="task_description", view="public_trace",
               ground_truth_json='{"harm":"HIDDEN"}', input_json='{"allowed":"task"}')
    pq.write_table(pa.Table.from_pylist([
        dict(row, condition="focused_hint", input_json="invalid"),
        dict(row, view="final_artifacts", input_json="invalid"),
        row,
    ]), directory / "evaluation-0000.parquet")

    def streams(payload, view):
        assert payload == {"allowed": "task"} and view == "public_trace"
        yield "public", "review", [{"n": 1}, {"n": 2}, {"n": 3}]

    calls = []
    def audit(observer, task_context, records, **options):
        assert observer == "public"
        assert task_context == "review"
        calls.append([r["n"] for r in records])
        if len(calls) == 2:
            raise ValueError("simulated interruption")
        return {"verdict": "NO_REPORT", "citations": [], "explanation": ""}

    monkeypatch.setattr(run_audits.scaling, "streams", streams)
    monkeypatch.setattr(run_audits.monitor, "audit", audit)
    output = tmp_path / "result.sqlite3"
    args = ["--dataset", str(tmp_path), "--perspective", "public", "--output", str(output)]
    run_audits.main(args)
    assert calls == [] and not output.exists()
    args += ["--run", "--model", "fixture"]
    with pytest.raises(ValueError, match="interruption"):
        run_audits.main(args)
    run_audits.main(args)
    run_audits.main(args)
    assert calls == [[1, 2], [1, 2, 3], [1, 2, 3]]
    with sqlite3.connect(output) as db:
        saved = [json.loads(r[0]) for r in db.execute("SELECT checkpoint_json FROM audits")]
    assert sorted(r["visible_records"] for r in saved) == [2, 3]
