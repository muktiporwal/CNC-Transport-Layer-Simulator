"""Experiment result storage: save runs with their configuration, export CSV.

Every record stores the full configuration alongside the measured metrics so
experiments are reproducible (same config + same seed => same impairment
pattern) and comparable across runs.
"""

from __future__ import annotations

import csv
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from transportsim.config import RESULTS_DIR


@dataclass
class ExperimentRecord:
    protocol: str                     # "TCP" | "UDP" | "RUDP" | ...
    experiment: str                   # free-form experiment name
    config: dict[str, Any]            # full configuration incl. seed
    metrics: dict[str, Any]           # measured results only
    record_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    timestamp: float = field(default_factory=time.time)

    def flat(self) -> dict[str, Any]:
        """Flatten for CSV: cfg_* and m_* prefixed columns."""
        row: dict[str, Any] = {
            "record_id": self.record_id,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S",
                                       time.localtime(self.timestamp)),
            "protocol": self.protocol,
            "experiment": self.experiment,
        }
        row.update({f"cfg_{k}": v for k, v in self.config.items()})
        row.update({f"m_{k}": v for k, v in self.metrics.items()})
        return row


class ResultsStore:
    """JSON-lines backed store under ``results/`` with CSV export."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or RESULTS_DIR
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "experiments.jsonl"

    def save(self, record: ExperimentRecord) -> None:
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record.__dict__, default=str) + "\n")

    def load(self) -> list[ExperimentRecord]:
        records: list[ExperimentRecord] = []
        if not self.path.exists():
            return records
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    records.append(ExperimentRecord(**d))
                except (json.JSONDecodeError, TypeError):
                    continue  # skip malformed lines rather than crash the UI
        return records

    def export_csv(self, path: Path | None = None) -> Path:
        records = self.load()
        path = path or (self.directory / "experiments.csv")
        rows = [r.flat() for r in records]
        columns: list[str] = []
        for row in rows:
            for key in row:
                if key not in columns:
                    columns.append(key)
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()
