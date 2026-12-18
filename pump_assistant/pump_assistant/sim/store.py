"""The simulator's own SQLite file (SIM data folder only): sessions, turns and scores. Never the production DB."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS sim_sessions (
  id TEXT PRIMARY KEY,
  scenario_id TEXT NOT NULL,
  category TEXT NOT NULL,
  source TEXT NOT NULL,          -- agent | autorun
  job_id INTEGER NOT NULL,
  status TEXT NOT NULL,          -- open | ended | abandoned
  started_at REAL NOT NULL,
  ended_at REAL,
  verdict TEXT,
  score TEXT
);
CREATE TABLE IF NOT EXISTS sim_turns (
  session_id TEXT NOT NULL,
  n INTEGER NOT NULL,
  kind TEXT NOT NULL,
  text TEXT NOT NULL,
  reply TEXT NOT NULL,
  outcome TEXT NOT NULL,
  latency_ms INTEGER NOT NULL,
  tts TEXT NOT NULL,
  tts_ms INTEGER NOT NULL,
  flags TEXT NOT NULL,
  at REAL NOT NULL,
  PRIMARY KEY (session_id, n)
);
"""


class SimStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            columns = {r[1] for r in conn.execute("PRAGMA table_info(sim_sessions)")}
            if "tag" not in columns:  # added Dec 2026: a player's own label for a batch of plays
                conn.execute("ALTER TABLE sim_sessions ADD COLUMN tag TEXT NOT NULL DEFAULT ''")

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def add_session(self, session_id: str, scenario_id: str, category: str, source: str, job_id: int,
                    tag: str = "") -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO sim_sessions (id, scenario_id, category, source, job_id, status, started_at, tag) "
                         "VALUES (?,?,?,?,?, 'open', ?, ?)", (session_id, scenario_id, category, source, job_id,
                                                             time.time(), tag))

    def move_job(self, session_id: str, job_id: int) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE sim_sessions SET job_id=? WHERE id=?", (job_id, session_id))

    def add_turn(self, session_id: str, n: int, turn) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO sim_turns VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (session_id, n, turn.kind, turn.text, turn.reply, turn.outcome, turn.latency_ms, turn.tts,
                          turn.tts_ms, json.dumps(turn.flags), time.time()))

    def end_session(self, session_id: str, status: str, verdict: dict | None, score: dict) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE sim_sessions SET status=?, ended_at=?, verdict=?, score=? WHERE id=?",
                         (status, time.time(), json.dumps(verdict or {}), json.dumps(score), session_id))

    def abandon_open(self, older_than: float | None = None) -> int:
        """Open sessions idle since before older_than (all of them when None) can't go on."""
        cutoff = time.time() if older_than is None else older_than
        with self.connect() as conn:
            return conn.execute(
                "UPDATE sim_sessions SET status='abandoned', ended_at=? WHERE status='open' AND "
                "COALESCE((SELECT MAX(at) FROM sim_turns WHERE session_id=sim_sessions.id), started_at) < ?",
                (time.time(), cutoff)).rowcount

    def session(self, session_id: str) -> dict | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM sim_sessions WHERE id=?", (session_id,)).fetchone()
            if not row:
                return None
            turns = conn.execute("SELECT * FROM sim_turns WHERE session_id=? ORDER BY n", (session_id,)).fetchall()
        out = dict(row)
        out["verdict"] = json.loads(out["verdict"]) if out["verdict"] else None
        out["score"] = json.loads(out["score"]) if out["score"] else None
        out["turns"] = [{**dict(t), "flags": json.loads(t["flags"])} for t in turns]
        return out

    def ended(self, since: float = 0.0) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM sim_sessions WHERE status='ended' AND ended_at>=? ORDER BY ended_at",
                                (since,)).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["score"] = json.loads(item["score"]) if item["score"] else {}
            item["verdict"] = json.loads(item["verdict"]) if item["verdict"] else {}
            out.append(item)
        return out

    def plays(self) -> dict[str, dict]:
        """Per scenario: how many times played and solved, by any player."""
        stats: dict[str, dict] = {}
        for item in self.ended():
            entry = stats.setdefault(item["scenario_id"], {"played": 0, "solved": 0, "autorun": 0})
            entry["played"] += 1
            entry["solved"] += 1 if item["score"].get("solved") else 0
            entry["autorun"] += 1 if item["source"] == "autorun" else 0
        return stats

    def open_sessions(self) -> list[dict]:
        with self.connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM sim_sessions WHERE status='open'").fetchall()]
