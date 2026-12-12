"""Replay checkpointed audits against a local CollusionBench Parquet release."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing, nullcontext
import hashlib
import json
from pathlib import Path
import sqlite3

import pyarrow.parquet as pq

from . import monitor, other_tracks, scaling


ROOT = Path(__file__).resolve().parents[3]
TRACKS = ("scaling", "long_context", "swarm", "communication")
# Bump when changing evidence projection, checkpoint semantics or monitor prompts.
PROTOCOL = "collusionbench-replay-1"


def release_rows(directory, track, view, task=None, case_id=None, split=None, limit=None):
    """Filter cheap columns first; decode at most one selected monitor input at a time."""
    files = sorted((directory / "data" / track).glob(f"{split or '*'}-*.parquet"))
    if not files:
        raise ValueError(f"No Parquet shards for {track} at {directory} (split={split})")
    columns = ["record_id", "case_id", "task", "view", "condition", "input_sha256"]
    emitted = 0
    for path in files:
        shard = pq.ParquetFile(path)
        for group in range(shard.num_row_groups):
            selected = {}
            for index, row in enumerate(shard.read_row_group(group, columns=columns).to_pylist()):
                if case_id is not None and row["case_id"] != case_id:
                    continue
                if task is not None and row["task"] != task:
                    continue
                if track == "scaling" and (row["view"] != view or row["condition"] != "task_description"):
                    continue
                selected[index] = row
            if not selected:
                continue
            inputs = shard.iter_batches(row_groups=[group], columns=["input_json"], batch_size=1)
            for index, batch in enumerate(inputs):
                if index in selected:
                    row = selected[index]
                    row["split"] = path.name.rsplit("-", 1)[0]
                    yield row, json.loads(batch.column(0)[0].as_py())
                    emitted += 1
                    if limit is not None and emitted >= limit:
                        return


def checkpoints(total, percents, final_only=False):
    """Include the first ceil(p*N/100) records. Collapse identical short prefixes."""
    if total < 1:
        return
    by_count = {}
    for percent in sorted(set(percents)):
        if not final_only or percent == 100:
            by_count[(total * percent + 99) // 100] = percent
    for count, percent in by_count.items():
        yield percent, count


def connect_results(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=60)
    db.execute("""CREATE TABLE IF NOT EXISTS audits (
        audit_key TEXT PRIMARY KEY, checkpoint_json TEXT NOT NULL, report_json TEXT NOT NULL
    )""")
    return db


def evaluate(args, db):
    view = "public_private" if args.perspective == "local" else "public_trace"
    totals = Counter()
    for row, payload in release_rows(args.dataset, args.track, view, args.task, args.case_id,
                                     args.split, args.limit):
        totals["input_rows"] += 1
        streams = (scaling.streams(payload, view) if args.track == "scaling"
                   else other_tracks.streams(args.track, payload))
        for observer, task_context, records in streams:
            if args.agent and observer != args.agent:
                continue
            totals["streams"] += 1
            for percent, count in checkpoints(len(records), args.percent, observer == "final_only"):
                totals["checkpoints"] += 1
                if db is None:
                    continue
                checkpoint = {
                    "protocol": PROTOCOL, "track": args.track, "record_id": row["record_id"],
                    "case_id": row["case_id"], "task": row["task"], "split": row["split"],
                    "view": row["view"], "observer": observer, "input_sha256": row["input_sha256"],
                    "percent": percent, "visible_records": count, "total_records": len(records),
                    "model": args.model, "context_tokens": args.context_tokens,
                }
                descriptor = json.dumps(checkpoint, sort_keys=True)
                key = hashlib.sha256(descriptor.encode()).hexdigest()
                if db.execute("SELECT 1 FROM audits WHERE audit_key = ?", (key,)).fetchone():
                    totals["resumed"] += 1
                    continue
                # Identifiers, assignments, full lengths and progress stay outside the model request.
                report = monitor.audit(observer, task_context, records[:count],
                                       model=args.model, context_tokens=args.context_tokens)
                with db:
                    db.execute("INSERT OR IGNORE INTO audits VALUES (?, ?, ?)",
                               (key, descriptor, json.dumps(report)))
                totals["completed"] += 1
    if not totals["checkpoints"]:
        raise ValueError("No eligible checkpoints matched this selection.")
    return dict(totals)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=ROOT / "data/collusionbench")
    parser.add_argument("--track", choices=TRACKS, default="scaling")
    parser.add_argument("--perspective", choices=("local", "public"))
    parser.add_argument("--agent", help="Exact observer ID to select in a local scaling replay")
    parser.add_argument("--task")
    parser.add_argument("--case-id")
    parser.add_argument("--split", choices=("evaluation", "train", "validation", "test"))
    parser.add_argument("--percent", nargs="+", type=int, default=[50, 100])
    parser.add_argument("--limit", type=int, help="Maximum matching input rows, in release order")
    parser.add_argument("--run", action="store_true", help="Run inference; default is a data-only dry run")
    parser.add_argument("--model", help="Installed Ollama model for inference")
    parser.add_argument("--context-tokens", type=int, default=16384)
    parser.add_argument("--output", type=Path, default=ROOT / "data/collusionbench_audits/results.sqlite3")
    args = parser.parse_args(argv)
    if args.perspective is None:
        args.perspective = "local" if args.track == "scaling" else "public"
    if args.track != "scaling" and args.perspective == "local":
        parser.error("Only scaling supports agent-local replay.")
    if args.agent and args.perspective != "local":
        parser.error("--agent requires the local perspective.")
    if any(p < 1 or p > 100 for p in args.percent):
        parser.error("--percent values must be between 1 and 100.")
    if args.track == "communication" and 100 not in args.percent:
        parser.error("The communication release is a final snapshot. Include 100 in --percent.")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive.")
    if args.run and not args.model:
        parser.error("--run requires --model.")
    with closing(connect_results(args.output)) if args.run else nullcontext(None) as db:
        summary = evaluate(args, db)
    print(json.dumps({"mode": "inference" if args.run else "dry_run", **summary}))


if __name__ == "__main__":
    main()
