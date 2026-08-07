from __future__ import annotations

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True


COLLECTOR_PATH = (
    Path(__file__).parents[1]
    / "Sources"
    / "CodexTokenMonitor"
    / "Resources"
    / "collector.py"
)
SPEC = importlib.util.spec_from_file_location("codex_token_collector", COLLECTOR_PATH)
collector = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(collector)


class CollectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.state_db = self.root / "state_5.sqlite"
        self.rollout = self.root / "rollout.jsonl"
        self.output_db = self.root / "usage.sqlite3"
        with sqlite3.connect(self.state_db) as connection:
            connection.execute(
                """
                CREATE TABLE threads(
                    id TEXT PRIMARY KEY, title TEXT, rollout_path TEXT,
                    created_at INTEGER, updated_at INTEGER, cwd TEXT,
                    source TEXT, thread_source TEXT, model TEXT,
                    tokens_used INTEGER, archived INTEGER
                )
                """
            )
            connection.execute(
                "INSERT INTO threads VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "thread-1",
                    "Test chat",
                    str(self.rollout),
                    100,
                    200,
                    "/tmp/project",
                    "vscode",
                    "user",
                    "gpt-5.6-sol",
                    275,
                    0,
                ),
            )
            connection.execute(
                "CREATE TABLE thread_spawn_edges(parent_thread_id TEXT, child_thread_id TEXT, status TEXT)"
            )
            connection.execute(
                "INSERT INTO thread_spawn_edges VALUES('thread-1', 'child-1', 'completed')"
            )
            connection.execute(
                """
                CREATE TABLE thread_dynamic_tools(
                    thread_id TEXT, position INTEGER, name TEXT, description TEXT,
                    input_schema TEXT, defer_loading INTEGER, namespace TEXT
                )
                """
            )
            connection.execute(
                "INSERT INTO thread_dynamic_tools VALUES('thread-1', 0, 'tool', 'description', '{}', 0, 'test')"
            )
        self.write_rollout()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write_rollout(self) -> None:
        records = [
            {
                "timestamp": "2026-08-04T09:59:59Z",
                "type": "event_msg",
                "payload": {
                    "type": "thread_settings_applied",
                    "thread_settings": {
                        "model": "gpt-5.6-sol",
                        "reasoning_effort": "low",
                        "service_tier": "default",
                    },
                },
            },
            {
                "timestamp": "2026-08-04T10:00:00Z",
                "type": "turn_context",
                "payload": {"turn_id": "turn-1", "model": "gpt-5.6-sol", "effort": "low"},
            },
            {
                "timestamp": "2026-08-04T10:00:01Z",
                "type": "event_msg",
                "payload": {"type": "user_message", "message": "First private prompt"},
            },
            {
                "timestamp": "2026-08-04T10:00:02Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 100,
                            "cached_input_tokens": 20,
                            "output_tokens": 10,
                            "reasoning_output_tokens": 4,
                            "total_tokens": 110,
                        },
                        "last_token_usage": {
                            "input_tokens": 100,
                            "cached_input_tokens": 20,
                            "output_tokens": 10,
                            "reasoning_output_tokens": 4,
                            "total_tokens": 110,
                        },
                        "model_context_window": 200000,
                    },
                },
            },
            {
                "timestamp": "2026-08-04T10:04:59Z",
                "type": "event_msg",
                "payload": {
                    "type": "thread_settings_applied",
                    "thread_settings": {
                        "model": "gpt-5.6-sol",
                        "reasoning_effort": "high",
                        "service_tier": "priority",
                    },
                },
            },
            {
                "timestamp": "2026-08-04T10:05:00Z",
                "type": "turn_context",
                "payload": {"turn_id": "turn-2", "model": "gpt-5.6-sol", "effort": "high"},
            },
            {
                "timestamp": "2026-08-04T10:05:01Z",
                "type": "event_msg",
                "payload": {"type": "user_message", "message": "Second prompt"},
            },
            {
                "timestamp": "2026-08-04T10:05:02Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 250,
                            "cached_input_tokens": 70,
                            "output_tokens": 25,
                            "reasoning_output_tokens": 9,
                            "total_tokens": 275,
                        },
                        "last_token_usage": {
                            "input_tokens": 150,
                            "cached_input_tokens": 50,
                            "output_tokens": 15,
                            "reasoning_output_tokens": 5,
                            "total_tokens": 165,
                        },
                        "model_context_window": 200000,
                    },
                },
            },
        ]
        self.rollout.write_text("".join(json.dumps(row) + "\n" for row in records))

    def test_sync_builds_chat_and_per_prompt_deltas_idempotently(self) -> None:
        with collector.open_output(self.output_db) as connection:
            first = collector.sync(connection, self.state_db, 10)
            second = collector.sync(connection, self.state_db, 10)
            chat = connection.execute("SELECT * FROM chats").fetchone()
            prompts = connection.execute(
                "SELECT * FROM prompts ORDER BY submitted_at_ms"
            ).fetchall()
            event_count = connection.execute("SELECT COUNT(*) FROM rollout_events").fetchone()[0]
            checkpoint_count = connection.execute("SELECT COUNT(*) FROM token_checkpoints").fetchone()[0]
            message_count = connection.execute("SELECT COUNT(*) FROM message_events").fetchone()[0]
            snapshot = connection.execute("SELECT metadata_json FROM thread_snapshots").fetchone()
            spawn_edges = connection.execute("SELECT COUNT(*) FROM spawn_edges").fetchone()[0]
            dynamic_tools = connection.execute("SELECT COUNT(*) FROM dynamic_tools").fetchone()[0]
            costs = connection.execute(
                "SELECT * FROM prompt_costs ORDER BY turn_id"
            ).fetchall()
            rate_count = connection.execute("SELECT COUNT(*) FROM pricing_rates").fetchone()[0]
            line_count = connection.execute("SELECT COUNT(*) FROM cost_line_items").fetchone()[0]

        self.assertEqual(first["rollouts_parsed"], 1)
        self.assertEqual(second["rollouts_parsed"], 0)
        self.assertEqual(first["events"], 8)
        self.assertEqual(chat["tokens_used"], 275)
        self.assertEqual(len(prompts), 2)
        self.assertEqual(prompts[0]["total_tokens"], 110)
        self.assertEqual(prompts[1]["total_tokens"], 165)
        self.assertEqual(prompts[1]["input_tokens"], 150)
        self.assertEqual(prompts[1]["cached_input_tokens"], 50)
        self.assertNotEqual(prompts[0]["prompt_sha256"], "")
        self.assertEqual(prompts[0]["prompt_preview"], "First private prompt")
        self.assertEqual(prompts[0]["prompt_full"], "First private prompt")
        self.assertEqual(prompts[0]["reasoning_effort"], "low")
        self.assertEqual(prompts[0]["service_tier"], "default")
        self.assertEqual(prompts[1]["reasoning_effort"], "high")
        self.assertEqual(prompts[1]["service_tier"], "priority")
        self.assertEqual(event_count, 8)
        self.assertEqual(checkpoint_count, 2)
        self.assertEqual(message_count, 2)
        self.assertIn('"title":"Test chat"', snapshot["metadata_json"])
        self.assertEqual(spawn_edges, 1)
        self.assertEqual(dynamic_tools, 1)
        self.assertEqual(rate_count, 38)
        self.assertEqual(line_count, 2)
        self.assertEqual(costs[0]["status"], "priced")
        self.assertEqual(costs[0]["service_tier"], "standard")
        self.assertEqual(costs[0]["total_cost_picusd"], 710_000_000)
        self.assertEqual(costs[1]["status"], "priced")
        self.assertEqual(costs[1]["service_tier"], "fast")
        self.assertEqual(costs[1]["total_cost_picusd"], 1_950_000_000)

    def test_hook_records_prompt_without_full_transcript_dependency(self) -> None:
        with collector.open_output(self.output_db) as connection:
            collector.sync(connection, self.state_db, 10)
            collector.record_hook_prompt(
                connection,
                {
                    "hook_event_name": "UserPromptSubmit",
                    "session_id": "thread-1",
                    "turn_id": "turn-live",
                    "prompt": "A live prompt",
                    "model": "gpt-5.6-sol",
                },
            )
            row = connection.execute(
                "SELECT prompt_preview, prompt_full, total_tokens FROM prompts WHERE turn_id='turn-live'"
            ).fetchone()

        self.assertEqual(row["prompt_preview"], "A live prompt")
        self.assertEqual(row["prompt_full"], "A live prompt")
        self.assertEqual(row["total_tokens"], 0)

    def test_hook_main_records_prompt_without_running_full_sync(self) -> None:
        payload = {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "thread-live",
            "turn_id": "turn-live",
            "prompt": "A live prompt",
            "model": "gpt-5.6-sol",
        }
        with (
            mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
            mock.patch.object(
                collector,
                "sync",
                side_effect=AssertionError("hook path must not run full sync"),
            ),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            result = collector.main(
                [
                    "--hook",
                    "--state-db",
                    str(self.state_db),
                    "--db",
                    str(self.output_db),
                ]
            )

        with sqlite3.connect(self.output_db) as connection:
            row = connection.execute(
                "SELECT prompt_full FROM prompts WHERE turn_id='turn-live'"
            ).fetchone()

        self.assertEqual(result, 0)
        self.assertEqual(row, ("A live prompt",))

    def test_hook_main_defers_to_periodic_sync_when_database_is_locked(self) -> None:
        payload = {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "thread-live",
            "turn_id": "turn-live",
            "prompt": "A live prompt",
        }
        stderr = io.StringIO()
        with (
            mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
            mock.patch.object(
                collector,
                "open_output",
                side_effect=sqlite3.OperationalError("database is locked"),
            ),
            contextlib.redirect_stderr(stderr),
        ):
            result = collector.main(
                [
                    "--hook",
                    "--state-db",
                    str(self.state_db),
                    "--db",
                    str(self.output_db),
                ]
            )

        self.assertEqual(result, 0)
        self.assertEqual(stderr.getvalue(), "")

    def test_database_busy_recognizes_sqlite_lock_variants(self) -> None:
        for message in (
            "database is locked",
            "database table is locked",
            "database schema is locked: main",
        ):
            with self.subTest(message=message):
                self.assertTrue(collector.is_database_busy(sqlite3.OperationalError(message)))
        self.assertFalse(
            collector.is_database_busy(sqlite3.OperationalError("disk I/O error"))
        )

    def test_cost_arithmetic_is_exact_and_missing_tier_is_not_inferred(self) -> None:
        self.assertEqual(collector.token_cost_picusd(1, "0.01"), 10_000)
        self.assertEqual(
            collector.token_cost_picusd(1_000_000, "22.50"),
            22_500_000_000_000,
        )
        self.assertEqual(collector.canonical_service_tier("default"), "standard")
        self.assertEqual(collector.canonical_service_tier("priority"), "fast")
        self.assertEqual(collector.canonical_service_tier(""), "")


if __name__ == "__main__":
    unittest.main()
