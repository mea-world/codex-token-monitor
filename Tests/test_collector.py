from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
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
        with contextlib.closing(sqlite3.connect(self.state_db)) as connection, connection:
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

        with contextlib.closing(sqlite3.connect(self.output_db)) as connection:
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

    def test_schema_v4_migrates_in_place_without_losing_rows(self) -> None:
        legacy_db = self.root / "legacy-v4.sqlite3"
        with contextlib.closing(sqlite3.connect(legacy_db)) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO metadata VALUES('schema_version', '4');

                CREATE TABLE chats(
                    thread_id TEXT PRIMARY KEY, title TEXT NOT NULL, cwd TEXT NOT NULL,
                    surface TEXT NOT NULL, source_kind TEXT NOT NULL, model TEXT NOT NULL,
                    rollout_path TEXT NOT NULL, created_at_ms INTEGER NOT NULL,
                    updated_at_ms INTEGER NOT NULL, tokens_used INTEGER NOT NULL,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_input_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_write_input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    reasoning_output_tokens INTEGER NOT NULL DEFAULT 0,
                    archived INTEGER NOT NULL DEFAULT 0, last_seen_ms INTEGER NOT NULL
                );
                INSERT INTO chats VALUES(
                    'legacy-thread', 'Legacy chat', '/tmp', 'cli', 'user', 'gpt-5',
                    '/tmp/legacy.jsonl', 1, 2, 30, 20, 5, 0, 10, 0, 0, 3
                );

                CREATE TABLE prompts(
                    turn_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL REFERENCES chats(thread_id) ON DELETE CASCADE,
                    submitted_at_ms INTEGER NOT NULL, updated_at_ms INTEGER NOT NULL,
                    prompt_preview TEXT NOT NULL, prompt_sha256 TEXT NOT NULL,
                    prompt_characters INTEGER NOT NULL, model TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_input_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_write_input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    reasoning_output_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    context_window INTEGER NOT NULL DEFAULT 0,
                    prompt_full TEXT NOT NULL DEFAULT '',
                    turn_context_json TEXT NOT NULL DEFAULT '{}',
                    reasoning_effort TEXT NOT NULL DEFAULT '',
                    service_tier TEXT NOT NULL DEFAULT ''
                );
                INSERT INTO prompts VALUES(
                    'legacy-turn', 'legacy-thread', 1, 2, 'Legacy prompt', 'hash', 13,
                    'gpt-5', 20, 5, 0, 10, 0, 30, 200000,
                    'Legacy prompt', '{}', 'high', 'default'
                );
                """
            )

        with collector.open_output(legacy_db) as connection:
            version = connection.execute(
                "SELECT value FROM metadata WHERE key='schema_version'"
            ).fetchone()[0]
            chat = connection.execute(
                "SELECT title, provider, usage_available FROM chats "
                "WHERE thread_id='legacy-thread'"
            ).fetchone()
            prompt = connection.execute(
                "SELECT prompt_full, usage_available, timestamp_source FROM prompts "
                "WHERE turn_id='legacy-turn'"
            ).fetchone()

        self.assertEqual(version, "5")
        self.assertEqual(tuple(chat), ("Legacy chat", "codex", 1))
        self.assertEqual(tuple(prompt), ("Legacy prompt", 1, "provider"))

    def test_incomplete_jsonl_tail_waits_for_the_next_sync(self) -> None:
        path = self.root / "growing.jsonl"
        path.write_text('\n{"type":"user"}\n{"type":"assistant"', encoding="utf-8")

        records, parse_errors = collector.read_jsonl_records(path)

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["record"], {"type": "user"})
        self.assertEqual(records[0]["source_line"], 2)
        self.assertEqual(parse_errors, 0)

    def test_cursor_legacy_prompt_strips_internal_timestamp_wrapper(self) -> None:
        prompt, available = collector.cursor_prompt_text(
            [
                {
                    "type": "text",
                    "text": "<timestamp>2026-08-07</timestamp>\nLegacy prompt",
                }
            ]
        )

        self.assertTrue(available)
        self.assertEqual(prompt, "Legacy prompt")

    def test_cost_arithmetic_is_exact_and_missing_tier_is_not_inferred(self) -> None:
        self.assertEqual(collector.token_cost_picusd(1, "0.01"), 10_000)
        self.assertEqual(
            collector.token_cost_picusd(1_000_000, "22.50"),
            22_500_000_000_000,
        )
        self.assertEqual(collector.canonical_service_tier("default"), "standard")
        self.assertEqual(collector.canonical_service_tier("priority"), "fast")
        self.assertEqual(collector.canonical_service_tier(""), "")

    def test_claude_final_chunk_replaces_partial_checkpoint_across_syncs(self) -> None:
        claude_home = self.root / ".claude"
        rollout = claude_home / "projects" / "project" / "incremental.jsonl"
        rollout.parent.mkdir(parents=True)
        records = [
            {
                "type": "user",
                "uuid": "user-incremental",
                "promptId": "prompt-incremental",
                "sessionId": "incremental",
                "timestamp": "2026-08-07T10:00:00Z",
                "message": {"role": "user", "content": "Incremental prompt"},
            },
            {
                "type": "assistant",
                "uuid": "assistant-partial",
                "parentUuid": "user-incremental",
                "sessionId": "incremental",
                "timestamp": "2026-08-07T10:00:01Z",
                "message": {
                    "id": "message-incremental",
                    "role": "assistant",
                    "model": "claude-sonnet-4-6",
                    "content": [{"type": "thinking", "thinking": "partial"}],
                    "usage": {
                        "input_tokens": 10,
                        "cache_creation_input_tokens": 30,
                        "cache_read_input_tokens": 20,
                        "output_tokens": 1,
                    },
                },
            },
        ]

        def write_records() -> None:
            rollout.write_text(
                "".join(json.dumps(record) + "\n" for record in records),
                encoding="utf-8",
            )

        write_records()
        with collector.open_output(self.output_db) as connection:
            collector.sync_external(
                connection, claude_home, self.root / "missing-cursor", 100
            )
            partial = connection.execute(
                "SELECT total_tokens FROM prompts "
                "WHERE turn_id='claude:incremental:prompt-incremental'"
            ).fetchone()[0]

            records.append(
                {
                    "type": "assistant",
                    "uuid": "assistant-final",
                    "parentUuid": "assistant-partial",
                    "sessionId": "incremental",
                    "timestamp": "2026-08-07T10:00:02Z",
                    "message": {
                        "id": "message-incremental",
                        "role": "assistant",
                        "model": "claude-sonnet-4-6",
                        "content": [{"type": "text", "text": "Final"}],
                        "usage": {
                            "input_tokens": 10,
                            "cache_creation_input_tokens": 30,
                            "cache_read_input_tokens": 20,
                            "output_tokens": 7,
                        },
                    },
                }
            )
            write_records()
            collector.sync_external(
                connection, claude_home, self.root / "missing-cursor", 100
            )
            final = connection.execute(
                "SELECT total_tokens FROM prompts "
                "WHERE turn_id='claude:incremental:prompt-incremental'"
            ).fetchone()[0]
            checkpoints = connection.execute(
                "SELECT COUNT(*), MAX(last_total_tokens) FROM token_checkpoints "
                "WHERE thread_id='claude:incremental'"
            ).fetchone()
            cost = connection.execute(
                "SELECT status, request_count FROM prompt_costs "
                "WHERE turn_id='claude:incremental:prompt-incremental'"
            ).fetchone()

        self.assertEqual(partial, 61)
        self.assertEqual(final, 67)
        self.assertEqual(tuple(checkpoints), (1, 67))
        self.assertEqual(tuple(cost), ("provider_pricing_unavailable", 1))

    def test_external_sync_imports_claude_exactly_and_cursor_without_estimates(self) -> None:
        claude_home = self.root / ".claude"
        claude_rollout = (
            claude_home
            / "projects"
            / "-tmp-project"
            / "claude-session.jsonl"
        )
        claude_rollout.parent.mkdir(parents=True)
        claude_records = [
            {
                "type": "user",
                "uuid": "user-1",
                "parentUuid": None,
                "promptId": "prompt-1",
                "sessionId": "claude-session",
                "timestamp": "2026-08-07T10:00:00Z",
                "cwd": "/tmp/project",
                "entrypoint": "cli",
                "origin": {"kind": "human"},
                "message": {"role": "user", "content": "Claude prompt one"},
            },
            {
                "type": "user",
                "uuid": "user-1-replay",
                "parentUuid": None,
                "promptId": "prompt-1",
                "sessionId": "claude-session",
                "timestamp": "2026-08-07T10:00:00Z",
                "message": {"role": "user", "content": "Replay copy"},
            },
            {
                "type": "user",
                "uuid": "user-2",
                "parentUuid": None,
                "promptId": "prompt-2",
                "sessionId": "claude-session",
                "timestamp": "2026-08-07T10:00:01Z",
                "message": {"role": "user", "content": [{"type": "text", "text": "Claude prompt two"}]},
            },
            {
                "type": "assistant",
                "uuid": "assistant-1-partial",
                "parentUuid": "user-1",
                "sessionId": "claude-session",
                "timestamp": "2026-08-07T10:00:02Z",
                "message": {
                    "id": "message-1",
                    "role": "assistant",
                    "model": "claude-sonnet-4-6",
                    "content": [{"type": "thinking", "thinking": "partial"}],
                    "usage": {
                        "input_tokens": 10,
                        "cache_creation_input_tokens": 20,
                        "cache_read_input_tokens": 30,
                        "output_tokens": 1,
                        "service_tier": "standard",
                        "iterations": [{
                            "type": "initial",
                            "input_tokens": 10,
                            "cache_creation_input_tokens": 20,
                            "cache_read_input_tokens": 30,
                            "output_tokens": 1,
                        }],
                    },
                },
            },
            {
                "type": "assistant",
                "uuid": "assistant-1-final",
                "parentUuid": "assistant-1-partial",
                "sessionId": "claude-session",
                "timestamp": "2026-08-07T10:00:03Z",
                "message": {
                    "id": "message-1",
                    "role": "assistant",
                    "model": "claude-sonnet-4-6",
                    "content": [{"type": "text", "text": "Final"}],
                    "usage": {
                        "input_tokens": 10,
                        "cache_creation_input_tokens": 20,
                        "cache_read_input_tokens": 30,
                        "output_tokens": 7,
                        "service_tier": "standard",
                        "iterations": [{
                            "type": "initial",
                            "input_tokens": 10,
                            "cache_creation_input_tokens": 20,
                            "cache_read_input_tokens": 30,
                            "output_tokens": 7,
                        }],
                    },
                },
            },
            {
                "type": "user",
                "uuid": "tool-result-1",
                "parentUuid": "assistant-1-final",
                "promptId": "tool-result-prompt",
                "sessionId": "claude-session",
                "timestamp": "2026-08-07T10:00:04Z",
                "toolUseResult": {"stdout": "private"},
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "tool-1", "content": "private"}],
                },
            },
            {
                "type": "assistant",
                "uuid": "assistant-2",
                "parentUuid": "tool-result-1",
                "sessionId": "claude-session",
                "timestamp": "2026-08-07T10:00:05Z",
                "message": {
                    "id": "message-2",
                    "role": "assistant",
                    "model": "claude-sonnet-4-6",
                    "content": [{"type": "text", "text": "Tool follow-up"}],
                    "usage": {
                        "input_tokens": 4,
                        "cache_creation_input_tokens": 0,
                        "cache_read_input_tokens": 40,
                        "output_tokens": 6,
                        "service_tier": "standard",
                    },
                },
            },
            {
                "type": "assistant",
                "uuid": "assistant-3",
                "parentUuid": "user-2",
                "sessionId": "claude-session",
                "timestamp": "2026-08-07T10:00:06Z",
                "message": {
                    "id": "message-3",
                    "role": "assistant",
                    "model": "claude-opus-4-8",
                    "content": [{"type": "text", "text": "Fallback result"}],
                    "usage": {
                        "input_tokens": 999,
                        "cache_creation_input_tokens": 999,
                        "cache_read_input_tokens": 999,
                        "output_tokens": 999,
                        "service_tier": "standard",
                        "iterations": [
                            {
                                "type": "message",
                                "model": "claude-opus-4-8",
                                "input_tokens": 2,
                                "cache_creation_input_tokens": 5,
                                "cache_read_input_tokens": 3,
                                "output_tokens": 1,
                            },
                            {
                                "type": "fallback_message",
                                "model": "claude-sonnet-4-6",
                                "input_tokens": 1,
                                "cache_creation_input_tokens": 0,
                                "cache_read_input_tokens": 2,
                                "output_tokens": 2,
                            },
                        ],
                    },
                },
            },
            {
                "type": "custom-title",
                "sessionId": "claude-session",
                "timestamp": "2026-08-07T10:00:07Z",
                "content": "Claude fixture title",
            },
        ]
        claude_rollout.write_text(
            "".join(json.dumps(record) + "\n" for record in claude_records),
            encoding="utf-8",
        )

        cursor_home = self.root / ".cursor"
        cursor_rollout = (
            cursor_home
            / "projects"
            / "Users-test-project"
            / "agent-transcripts"
            / "cursor-session"
            / "cursor-session.jsonl"
        )
        cursor_rollout.parent.mkdir(parents=True)
        cursor_records = [
            {
                "role": "user",
                "message": {
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "<user_query>"
                                "<timestamp>2026-08-07T10:00:00Z</timestamp>"
                                "<user_query>Cursor prompt one</user_query>"
                                "</user_query>"
                            ),
                        }
                    ]
                },
            },
            {"role": "assistant", "message": {"content": [{"type": "text", "text": "Cursor answer"}]}},
            {
                "role": "assistant",
                "message": {
                    "content": [
                        {"type": "tool-call", "name": "read_file", "id": "tool-1"},
                        {"type": "tool-call", "name": "search", "id": "tool-2"},
                    ]
                },
            },
            {"role": "tool", "message": {"content": [{"type": "tool-result", "name": "shell", "text": "result"}]}},
            {
                "role": "user",
                "message": {
                    "content": [
                        {
                            "type": "text",
                            "text": "<mcp_server_catalog>internal only</mcp_server_catalog>",
                        }
                    ]
                },
            },
            {
                "role": "user",
                "message": {
                    "content": [
                        {"type": "text", "text": "<user_query>Cursor prompt two</user_query>"}
                    ]
                },
            },
        ]
        cursor_rollout.write_text(
            "".join(json.dumps(record) + "\n" for record in cursor_records),
            encoding="utf-8",
        )
        os.utime(cursor_rollout, (1_786_086_000, 1_786_086_000))

        with collector.open_output(self.output_db) as connection:
            first = collector.sync_external(connection, claude_home, cursor_home, 100)
            second = collector.sync_external(connection, claude_home, cursor_home, 100)
            chats = {
                row["provider"]: row
                for row in connection.execute(
                    "SELECT * FROM chats WHERE source_kind='user'"
                )
            }
            claude_prompts = connection.execute(
                "SELECT * FROM prompts WHERE thread_id='claude:claude-session' ORDER BY submitted_at_ms"
            ).fetchall()
            cursor_prompts = connection.execute(
                "SELECT * FROM prompts WHERE thread_id='cursor:cursor-session' ORDER BY submitted_at_ms"
            ).fetchall()
            claude_costs = connection.execute(
                "SELECT status, request_count FROM prompt_costs WHERE turn_id LIKE 'claude:%' ORDER BY turn_id"
            ).fetchall()
            cursor_costs = connection.execute(
                "SELECT status FROM prompt_costs WHERE turn_id LIKE 'cursor:%'"
            ).fetchall()
            checkpoint_count = connection.execute(
                "SELECT COUNT(*) FROM token_checkpoints WHERE thread_id='claude:claude-session'"
            ).fetchone()[0]
            cursor_tool_events = connection.execute(
                "SELECT COUNT(DISTINCT event_id) FROM tool_events "
                "WHERE thread_id='cursor:cursor-session'"
            ).fetchone()[0]
            iteration_event_ids = [
                row[0]
                for row in connection.execute(
                    "SELECT event_id FROM rollout_events "
                    "WHERE thread_id='claude:claude-session' "
                    "AND record_type='usage_iteration' ORDER BY event_id"
                )
            ]

        self.assertEqual(first["claude_chats"], 1)
        self.assertEqual(first["cursor_chats"], 1)
        self.assertEqual(second["rollouts_parsed"], 0)
        self.assertEqual(chats["claude"]["title"], "Claude fixture title")
        self.assertEqual(chats["claude"]["tokens_used"], 133)
        self.assertEqual(chats["claude"]["usage_available"], 1)
        self.assertEqual(len(claude_prompts), 2)
        self.assertEqual(claude_prompts[0]["prompt_full"], "Claude prompt one")
        self.assertEqual(claude_prompts[0]["input_tokens"], 104)
        self.assertEqual(claude_prompts[0]["cached_input_tokens"], 70)
        self.assertEqual(claude_prompts[0]["cache_write_input_tokens"], 20)
        self.assertEqual(claude_prompts[0]["output_tokens"], 13)
        self.assertEqual(claude_prompts[0]["total_tokens"], 117)
        self.assertEqual(claude_prompts[1]["total_tokens"], 16)
        self.assertEqual(claude_prompts[1]["model"], "claude-sonnet-4-6")
        self.assertEqual(checkpoint_count, 4)
        self.assertEqual(
            [event_id.rsplit(":", 1)[-1] for event_id in iteration_event_ids],
            ["000000", "000001"],
        )
        self.assertEqual(
            [(row["status"], row["request_count"]) for row in claude_costs],
            [
                ("provider_pricing_unavailable", 2),
                ("provider_pricing_unavailable", 2),
            ],
        )
        self.assertEqual(chats["cursor"]["tokens_used"], 0)
        self.assertEqual(chats["cursor"]["usage_available"], 0)
        self.assertEqual(chats["cursor"]["title"], "Cursor prompt one")
        self.assertEqual(len(cursor_prompts), 2)
        self.assertEqual(
            [row["prompt_full"] for row in cursor_prompts],
            ["Cursor prompt one", "Cursor prompt two"],
        )
        self.assertEqual(cursor_tool_events, 3)
        self.assertTrue(all(row["usage_available"] == 0 for row in cursor_prompts))
        self.assertEqual([row["status"] for row in cursor_costs], ["usage_unavailable"] * 2)

    def test_main_collects_external_sources_when_codex_is_not_installed(self) -> None:
        claude_home = self.root / "claude-only"
        rollout = claude_home / "projects" / "project" / "session-only.jsonl"
        rollout.parent.mkdir(parents=True)
        rollout.write_text(
            json.dumps(
                {
                    "type": "user",
                    "uuid": "user-only",
                    "promptId": "prompt-only",
                    "sessionId": "session-only",
                    "timestamp": "2026-08-07T12:00:00Z",
                    "message": {"role": "user", "content": "Only Claude"},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            result = collector.main(
                [
                    "--codex-home",
                    str(self.root / "missing-codex"),
                    "--claude-home",
                    str(claude_home),
                    "--cursor-home",
                    str(self.root / "missing-cursor"),
                    "--db",
                    str(self.output_db),
                    "--json",
                ]
            )
        payload = json.loads(stdout.getvalue())
        with contextlib.closing(sqlite3.connect(self.output_db)) as connection:
            provider = connection.execute(
                "SELECT provider FROM chats WHERE thread_id='claude:session-only'"
            ).fetchone()[0]

        self.assertEqual(result, 0)
        self.assertIsNone(payload["state_db"])
        self.assertEqual(payload["claude_chats"], 1)
        self.assertEqual(provider, "claude")

    def test_invalid_codex_source_does_not_block_valid_claude(self) -> None:
        invalid_state = self.root / "invalid-state.sqlite"
        with contextlib.closing(sqlite3.connect(invalid_state)) as connection, connection:
            connection.execute("CREATE TABLE threads(id TEXT PRIMARY KEY)")
        claude_home = self.root / "claude-valid"
        rollout = claude_home / "projects" / "project" / "session-valid.jsonl"
        rollout.parent.mkdir(parents=True)
        rollout.write_text(
            json.dumps(
                {
                    "type": "user",
                    "uuid": "user-valid",
                    "promptId": "prompt-valid",
                    "sessionId": "session-valid",
                    "timestamp": "2026-08-07T12:00:00Z",
                    "message": {"role": "user", "content": "Valid Claude"},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            result = collector.main(
                [
                    "--state-db",
                    str(invalid_state),
                    "--claude-home",
                    str(claude_home),
                    "--cursor-home",
                    str(self.root / "missing-cursor"),
                    "--db",
                    str(self.output_db),
                    "--json",
                ]
            )
        payload = json.loads(stdout.getvalue())
        with contextlib.closing(sqlite3.connect(self.output_db)) as connection:
            provider = connection.execute(
                "SELECT provider FROM chats WHERE thread_id='claude:session-valid'"
            ).fetchone()[0]

        self.assertEqual(result, 0)
        self.assertEqual(payload["source_errors"], 1)
        self.assertEqual(provider, "claude")
        self.assertIn("continuing with other providers", stderr.getvalue())

    def test_broken_claude_file_does_not_block_cursor(self) -> None:
        claude_home = self.root / "claude-broken"
        claude_rollout = claude_home / "projects" / "project" / "broken.jsonl"
        claude_rollout.parent.mkdir(parents=True)
        claude_rollout.write_text("{}\n", encoding="utf-8")
        cursor_home = self.root / "cursor-valid"
        cursor_rollout = (
            cursor_home
            / "projects"
            / "project"
            / "agent-transcripts"
            / "cursor-valid"
            / "cursor-valid.jsonl"
        )
        cursor_rollout.parent.mkdir(parents=True)
        cursor_rollout.write_text(
            json.dumps(
                {
                    "role": "user",
                    "message": {
                        "content": [
                            {
                                "type": "text",
                                "text": "<user_query>Valid Cursor</user_query>",
                            }
                        ]
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )

        with (
            collector.open_output(self.output_db) as connection,
            mock.patch.object(
                collector,
                "parse_claude_file",
                side_effect=OSError("fixture became unreadable"),
            ),
        ):
            stats = collector.sync_external(connection, claude_home, cursor_home, 100)
            cursor_chat = connection.execute(
                "SELECT title FROM chats WHERE thread_id='cursor:cursor-valid'"
            ).fetchone()

        self.assertEqual(stats["source_errors"], 1)
        self.assertEqual(stats["cursor_chats"], 1)
        self.assertEqual(cursor_chat["title"], "Valid Cursor")

    def test_cursor_active_transcript_path_switches_both_directions(self) -> None:
        cursor_home = self.root / "cursor-switch"

        def transcript(project: str) -> Path:
            return (
                cursor_home
                / "projects"
                / project
                / "agent-transcripts"
                / "shared-session"
                / "shared-session.jsonl"
            )

        def write_query(path: Path, query: str, mtime: int) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(
                    {
                        "role": "user",
                        "message": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": f"<user_query>{query}</user_query>",
                                }
                            ]
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            os.utime(path, (mtime, mtime))

        path_a = transcript("empty-window")
        path_b = transcript("Users-project")
        write_query(path_a, "Prompt A", 1_786_086_000)
        with collector.open_output(self.output_db) as connection:
            collector.sync_external(
                connection, self.root / "missing-claude", cursor_home, 100
            )
            first = connection.execute(
                "SELECT p.prompt_full, c.rollout_path FROM prompts p "
                "JOIN chats c ON c.thread_id=p.thread_id "
                "WHERE c.thread_id='cursor:shared-session'"
            ).fetchone()

            write_query(path_b, "Prompt B", 1_786_086_100)
            collector.sync_external(
                connection, self.root / "missing-claude", cursor_home, 100
            )
            second = connection.execute(
                "SELECT p.prompt_full, c.rollout_path FROM prompts p "
                "JOIN chats c ON c.thread_id=p.thread_id "
                "WHERE c.thread_id='cursor:shared-session'"
            ).fetchone()

            path_b.unlink()
            collector.sync_external(
                connection, self.root / "missing-claude", cursor_home, 100
            )
            third = connection.execute(
                "SELECT p.prompt_full, c.rollout_path FROM prompts p "
                "JOIN chats c ON c.thread_id=p.thread_id "
                "WHERE c.thread_id='cursor:shared-session'"
            ).fetchone()
            prompt_count = connection.execute(
                "SELECT COUNT(*) FROM prompts WHERE thread_id='cursor:shared-session'"
            ).fetchone()[0]

        self.assertEqual(tuple(first), ("Prompt A", str(path_a)))
        self.assertEqual(tuple(second), ("Prompt B", str(path_b)))
        self.assertEqual(tuple(third), ("Prompt A", str(path_a)))
        self.assertEqual(prompt_count, 1)

    def test_cursor_discovery_prefers_main_then_freshest_transcript(self) -> None:
        cursor_home = self.root / "cursor-priority"
        empty_main = (
            cursor_home
            / "projects"
            / "empty-window"
            / "agent-transcripts"
            / "duplicate"
            / "duplicate.jsonl"
        )
        concrete_main = (
            cursor_home
            / "projects"
            / "Users-project"
            / "agent-transcripts"
            / "duplicate"
            / "duplicate.jsonl"
        )
        subagent = (
            cursor_home
            / "projects"
            / "Users-project"
            / "agent-transcripts"
            / "parent"
            / "subagents"
            / "duplicate.jsonl"
        )
        for path, mtime in (
            (empty_main, 1_786_086_300),
            (concrete_main, 1_786_086_100),
            (subagent, 1_786_086_400),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}\n", encoding="utf-8")
            os.utime(path, (mtime, mtime))

        selected = collector.cursor_transcript_paths(cursor_home, 100)

        self.assertEqual(selected, [empty_main])


if __name__ == "__main__":
    unittest.main()
