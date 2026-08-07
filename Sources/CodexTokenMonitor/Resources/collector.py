#!/usr/bin/env python3
"""Archive locally available coding-agent chat data in an extensible SQLite DB.

Provider-owned databases and JSONL files are always opened read-only. The
archive keeps both normalized metrics and every original JSONL record so future
widget versions can derive new views without having to re-read old source files.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import datetime as dt
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any, Iterable, Iterator


APP_SUPPORT_NAME = "Codex Token Monitor"
SCHEMA_VERSION = 5
PRICING_VERSION = "openai-api-pricing-2026-08-07"
PRICING_SOURCE_URL = "https://developers.openai.com/api/docs/pricing"
PRICING_CAPTURED_AT_MS = 1786053600000
LONG_CONTEXT_INPUT_THRESHOLD = 272_000
PICOUSD_PER_USD = Decimal(1_000_000_000_000)

# USD per 1M tokens, transcribed from PRICING_SOURCE_URL on 2026-08-07.
# None means that the official table does not publish that component/tier.
PRICING_RATES: tuple[dict[str, str | None], ...] = (
    # Standard
    {"model": "gpt-5.6-sol", "tier": "standard", "context": "short", "input": "5.00", "cached": "0.50", "write": "6.25", "output": "30.00"},
    {"model": "gpt-5.6-sol", "tier": "standard", "context": "long", "input": "10.00", "cached": "1.00", "write": "12.50", "output": "45.00"},
    {"model": "gpt-5.6-terra", "tier": "standard", "context": "short", "input": "2.00", "cached": "0.20", "write": "2.50", "output": "12.00"},
    {"model": "gpt-5.6-terra", "tier": "standard", "context": "long", "input": "4.00", "cached": "0.40", "write": "5.00", "output": "18.00"},
    {"model": "gpt-5.6-luna", "tier": "standard", "context": "short", "input": "0.20", "cached": "0.02", "write": "0.25", "output": "1.20"},
    {"model": "gpt-5.6-luna", "tier": "standard", "context": "long", "input": "0.40", "cached": "0.04", "write": "0.50", "output": "1.80"},
    {"model": "gpt-5.5", "tier": "standard", "context": "short", "input": "5.00", "cached": "0.50", "write": None, "output": "30.00"},
    {"model": "gpt-5.5", "tier": "standard", "context": "long", "input": "10.00", "cached": "1.00", "write": None, "output": "45.00"},
    {"model": "gpt-5.4", "tier": "standard", "context": "short", "input": "2.50", "cached": "0.25", "write": None, "output": "15.00"},
    {"model": "gpt-5.4", "tier": "standard", "context": "long", "input": "5.00", "cached": "0.50", "write": None, "output": "22.50"},
    # Fast mode (the transcript value "priority" maps here).
    {"model": "gpt-5.6-sol", "tier": "fast", "context": "short", "input": "10.00", "cached": "1.00", "write": "12.50", "output": "60.00"},
    {"model": "gpt-5.6-sol", "tier": "fast", "context": "long", "input": "20.00", "cached": "2.00", "write": "25.00", "output": "90.00"},
    {"model": "gpt-5.6-terra", "tier": "fast", "context": "short", "input": "4.00", "cached": "0.40", "write": "5.00", "output": "24.00"},
    {"model": "gpt-5.6-terra", "tier": "fast", "context": "long", "input": "8.00", "cached": "0.80", "write": "10.00", "output": "36.00"},
    {"model": "gpt-5.6-luna", "tier": "fast", "context": "short", "input": "0.40", "cached": "0.04", "write": "0.50", "output": "2.40"},
    {"model": "gpt-5.6-luna", "tier": "fast", "context": "long", "input": "0.80", "cached": "0.08", "write": "1.00", "output": "3.60"},
    {"model": "gpt-5.5", "tier": "fast", "context": "short", "input": "12.50", "cached": "1.25", "write": None, "output": "75.00"},
    {"model": "gpt-5.4", "tier": "fast", "context": "short", "input": "5.00", "cached": "0.50", "write": None, "output": "30.00"},
    # Batch and Flex are retained for future imports even though Codex currently
    # records only default/priority service tiers locally.
    {"model": "gpt-5.6-sol", "tier": "batch", "context": "short", "input": "2.50", "cached": "0.25", "write": "3.125", "output": "15.00"},
    {"model": "gpt-5.6-sol", "tier": "batch", "context": "long", "input": "5.00", "cached": "0.50", "write": "6.25", "output": "22.50"},
    {"model": "gpt-5.6-terra", "tier": "batch", "context": "short", "input": "1.00", "cached": "0.10", "write": "1.25", "output": "6.00"},
    {"model": "gpt-5.6-terra", "tier": "batch", "context": "long", "input": "2.00", "cached": "0.20", "write": "2.50", "output": "9.00"},
    {"model": "gpt-5.6-luna", "tier": "batch", "context": "short", "input": "0.10", "cached": "0.01", "write": "0.125", "output": "0.60"},
    {"model": "gpt-5.6-luna", "tier": "batch", "context": "long", "input": "0.20", "cached": "0.02", "write": "0.25", "output": "0.90"},
    {"model": "gpt-5.5", "tier": "batch", "context": "short", "input": "2.50", "cached": "0.25", "write": None, "output": "15.00"},
    {"model": "gpt-5.5", "tier": "batch", "context": "long", "input": "5.00", "cached": "0.50", "write": None, "output": "22.50"},
    {"model": "gpt-5.4", "tier": "batch", "context": "short", "input": "1.25", "cached": "0.13", "write": None, "output": "7.50"},
    {"model": "gpt-5.4", "tier": "batch", "context": "long", "input": "2.50", "cached": "0.25", "write": None, "output": "11.25"},
    {"model": "gpt-5.6-sol", "tier": "flex", "context": "short", "input": "2.50", "cached": "0.25", "write": "3.125", "output": "15.00"},
    {"model": "gpt-5.6-sol", "tier": "flex", "context": "long", "input": "5.00", "cached": "0.50", "write": "6.25", "output": "22.50"},
    {"model": "gpt-5.6-terra", "tier": "flex", "context": "short", "input": "1.00", "cached": "0.10", "write": "1.25", "output": "6.00"},
    {"model": "gpt-5.6-terra", "tier": "flex", "context": "long", "input": "2.00", "cached": "0.20", "write": "2.50", "output": "9.00"},
    {"model": "gpt-5.6-luna", "tier": "flex", "context": "short", "input": "0.10", "cached": "0.01", "write": "0.125", "output": "0.60"},
    {"model": "gpt-5.6-luna", "tier": "flex", "context": "long", "input": "0.20", "cached": "0.02", "write": "0.25", "output": "0.90"},
    {"model": "gpt-5.5", "tier": "flex", "context": "short", "input": "2.50", "cached": "0.25", "write": None, "output": "15.00"},
    {"model": "gpt-5.5", "tier": "flex", "context": "long", "input": "5.00", "cached": "0.50", "write": None, "output": "22.50"},
    {"model": "gpt-5.4", "tier": "flex", "context": "short", "input": "1.25", "cached": "0.13", "write": None, "output": "7.50"},
    {"model": "gpt-5.4", "tier": "flex", "context": "long", "input": "2.50", "cached": "0.25", "write": None, "output": "11.25"},
)
TOKEN_FIELDS = (
    "input_tokens",
    "cached_input_tokens",
    "cache_write_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
    "total_tokens",
)


def default_codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()


def default_claude_home() -> Path:
    return Path(
        os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")
    ).expanduser()


def default_cursor_home() -> Path:
    return Path(os.environ.get("CURSOR_HOME", Path.home() / ".cursor")).expanduser()


def default_output_db() -> Path:
    return (
        Path.home()
        / "Library"
        / "Application Support"
        / APP_SUPPORT_NAME
        / "usage.sqlite3"
    )


@contextmanager
def readonly_connection(path: Path) -> Iterator[sqlite3.Connection]:
    uri = f"file:{path.resolve()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=2.0)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        connection.execute("PRAGMA busy_timeout = 2000")
        yield connection
    finally:
        connection.close()


def choose_state_db(codex_home: Path, explicit: Path | None) -> Path:
    if explicit:
        if not explicit.exists():
            raise FileNotFoundError(f"Codex state database not found: {explicit}")
        return explicit

    candidates = [
        codex_home / "state_5.sqlite",
        codex_home / "sqlite" / "state_5.sqlite",
    ]
    scored: list[tuple[int, float, Path]] = []
    for candidate in candidates:
        if not candidate.exists():
            continue
        latest = 0
        try:
            with readonly_connection(candidate) as connection:
                row = connection.execute(
                    "SELECT COALESCE(MAX(updated_at), 0) AS latest FROM threads"
                ).fetchone()
                latest = int(row["latest"] if row else 0)
        except sqlite3.Error:
            pass
        scored.append((latest, candidate.stat().st_mtime, candidate))
    if not scored:
        raise FileNotFoundError(f"No state_5.sqlite found below {codex_home}")
    return max(scored)[2]


@contextmanager
def open_output(
    path: Path,
    timeout_seconds: float = 5.0,
) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    connection = sqlite3.connect(path, timeout=timeout_seconds)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("PRAGMA foreign_keys = ON")
        busy_timeout_ms = max(0, int(timeout_seconds * 1_000))
        connection.execute(f"PRAGMA busy_timeout = {busy_timeout_ms}")
        for sqlite_file in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
            if sqlite_file.exists():
                os.chmod(sqlite_file, 0o600)
        ensure_schema(connection)
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def ensure_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chats (
            thread_id TEXT PRIMARY KEY,
            provider TEXT NOT NULL DEFAULT 'codex',
            title TEXT NOT NULL,
            cwd TEXT NOT NULL,
            surface TEXT NOT NULL,
            source_kind TEXT NOT NULL,
            model TEXT NOT NULL,
            rollout_path TEXT NOT NULL,
            created_at_ms INTEGER NOT NULL,
            updated_at_ms INTEGER NOT NULL,
            tokens_used INTEGER NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            cached_input_tokens INTEGER NOT NULL DEFAULT 0,
            cache_write_input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            reasoning_output_tokens INTEGER NOT NULL DEFAULT 0,
            usage_available INTEGER NOT NULL DEFAULT 1,
            archived INTEGER NOT NULL DEFAULT 0,
            last_seen_ms INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS chats_recent_idx
        ON chats(archived, updated_at_ms DESC);

        CREATE TABLE IF NOT EXISTS prompts (
            turn_id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL REFERENCES chats(thread_id) ON DELETE CASCADE,
            usage_available INTEGER NOT NULL DEFAULT 1,
            timestamp_source TEXT NOT NULL DEFAULT 'provider',
            submitted_at_ms INTEGER NOT NULL,
            updated_at_ms INTEGER NOT NULL,
            prompt_preview TEXT NOT NULL,
            prompt_sha256 TEXT NOT NULL,
            prompt_characters INTEGER NOT NULL,
            model TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            cached_input_tokens INTEGER NOT NULL DEFAULT 0,
            cache_write_input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            reasoning_output_tokens INTEGER NOT NULL DEFAULT 0,
            total_tokens INTEGER NOT NULL DEFAULT 0,
            context_window INTEGER NOT NULL DEFAULT 0
        );

        CREATE INDEX IF NOT EXISTS prompts_thread_recent_idx
        ON prompts(thread_id, submitted_at_ms DESC);

        CREATE TABLE IF NOT EXISTS source_state (
            thread_id TEXT PRIMARY KEY,
            rollout_size INTEGER NOT NULL,
            rollout_mtime_ns INTEGER NOT NULL,
            parsed_at_ms INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS thread_snapshots (
            thread_id TEXT PRIMARY KEY,
            metadata_json TEXT NOT NULL,
            metadata_sha256 TEXT NOT NULL,
            source_db_path TEXT NOT NULL,
            collected_at_ms INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS thread_state_history (
            thread_id TEXT NOT NULL,
            metadata_sha256 TEXT NOT NULL,
            metadata_json TEXT NOT NULL,
            source_db_path TEXT NOT NULL,
            first_seen_ms INTEGER NOT NULL,
            last_seen_ms INTEGER NOT NULL,
            PRIMARY KEY(thread_id, metadata_sha256)
        );

        CREATE TABLE IF NOT EXISTS spawn_edges (
            parent_thread_id TEXT NOT NULL,
            child_thread_id TEXT NOT NULL,
            status TEXT NOT NULL,
            raw_json TEXT NOT NULL,
            collected_at_ms INTEGER NOT NULL,
            PRIMARY KEY(parent_thread_id, child_thread_id)
        );

        CREATE TABLE IF NOT EXISTS dynamic_tools (
            thread_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            input_schema TEXT NOT NULL,
            defer_loading INTEGER NOT NULL,
            namespace TEXT,
            raw_json TEXT NOT NULL,
            collected_at_ms INTEGER NOT NULL,
            PRIMARY KEY(thread_id, position)
        );

        CREATE TABLE IF NOT EXISTS rollout_events (
            event_id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL REFERENCES chats(thread_id) ON DELETE CASCADE,
            source_line INTEGER NOT NULL,
            timestamp_ms INTEGER NOT NULL,
            record_type TEXT NOT NULL,
            event_type TEXT NOT NULL,
            role TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            raw_json TEXT NOT NULL,
            raw_bytes INTEGER NOT NULL,
            first_seen_ms INTEGER NOT NULL,
            last_seen_ms INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS rollout_events_thread_time_idx
        ON rollout_events(thread_id, timestamp_ms, source_line);

        CREATE INDEX IF NOT EXISTS rollout_events_kind_idx
        ON rollout_events(record_type, event_type, timestamp_ms);

        CREATE INDEX IF NOT EXISTS rollout_events_turn_idx
        ON rollout_events(thread_id, turn_id, timestamp_ms);

        CREATE TABLE IF NOT EXISTS message_events (
            event_id TEXT PRIMARY KEY REFERENCES rollout_events(event_id) ON DELETE CASCADE,
            thread_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            timestamp_ms INTEGER NOT NULL,
            role TEXT NOT NULL,
            message_kind TEXT NOT NULL,
            phase TEXT NOT NULL,
            text_preview TEXT NOT NULL,
            text_characters INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS message_events_thread_time_idx
        ON message_events(thread_id, timestamp_ms);

        CREATE TABLE IF NOT EXISTS tool_events (
            event_id TEXT PRIMARY KEY REFERENCES rollout_events(event_id) ON DELETE CASCADE,
            thread_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            timestamp_ms INTEGER NOT NULL,
            record_type TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            call_id TEXT NOT NULL,
            status TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS tool_events_thread_time_idx
        ON tool_events(thread_id, timestamp_ms);

        CREATE TABLE IF NOT EXISTS token_checkpoints (
            event_id TEXT PRIMARY KEY REFERENCES rollout_events(event_id) ON DELETE CASCADE,
            thread_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            timestamp_ms INTEGER NOT NULL,
            input_tokens INTEGER NOT NULL,
            cached_input_tokens INTEGER NOT NULL,
            cache_write_input_tokens INTEGER NOT NULL,
            output_tokens INTEGER NOT NULL,
            reasoning_output_tokens INTEGER NOT NULL,
            total_tokens INTEGER NOT NULL,
            last_input_tokens INTEGER NOT NULL,
            last_cached_input_tokens INTEGER NOT NULL,
            last_cache_write_input_tokens INTEGER NOT NULL,
            last_output_tokens INTEGER NOT NULL,
            last_reasoning_output_tokens INTEGER NOT NULL,
            last_total_tokens INTEGER NOT NULL,
            context_window INTEGER NOT NULL,
            rate_limits_json TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS token_checkpoints_thread_time_idx
        ON token_checkpoints(thread_id, timestamp_ms);

        CREATE TABLE IF NOT EXISTS pricing_rates (
            pricing_version TEXT NOT NULL,
            model TEXT NOT NULL,
            service_tier TEXT NOT NULL,
            context_class TEXT NOT NULL,
            input_usd_per_million TEXT NOT NULL,
            cached_input_usd_per_million TEXT NOT NULL,
            cache_write_usd_per_million TEXT,
            output_usd_per_million TEXT NOT NULL,
            source_url TEXT NOT NULL,
            captured_at_ms INTEGER NOT NULL,
            PRIMARY KEY(pricing_version, model, service_tier, context_class)
        );

        CREATE TABLE IF NOT EXISTS prompt_costs (
            turn_id TEXT NOT NULL REFERENCES prompts(turn_id) ON DELETE CASCADE,
            pricing_version TEXT NOT NULL,
            model TEXT NOT NULL,
            service_tier TEXT NOT NULL,
            status TEXT NOT NULL,
            status_detail TEXT NOT NULL,
            currency TEXT NOT NULL,
            request_count INTEGER NOT NULL,
            short_request_count INTEGER NOT NULL,
            long_request_count INTEGER NOT NULL,
            uncached_input_tokens INTEGER NOT NULL,
            cached_input_tokens INTEGER NOT NULL,
            cache_write_input_tokens INTEGER NOT NULL,
            output_tokens INTEGER NOT NULL,
            reasoning_output_tokens INTEGER NOT NULL,
            input_cost_picusd INTEGER,
            cached_input_cost_picusd INTEGER,
            cache_write_cost_picusd INTEGER,
            output_cost_picusd INTEGER,
            total_cost_picusd INTEGER,
            calculated_at_ms INTEGER NOT NULL,
            calculation_json TEXT NOT NULL,
            PRIMARY KEY(turn_id, pricing_version)
        );

        CREATE INDEX IF NOT EXISTS prompt_costs_status_idx
        ON prompt_costs(pricing_version, status, turn_id);

        CREATE TABLE IF NOT EXISTS cost_line_items (
            event_id TEXT NOT NULL REFERENCES token_checkpoints(event_id) ON DELETE CASCADE,
            turn_id TEXT NOT NULL REFERENCES prompts(turn_id) ON DELETE CASCADE,
            pricing_version TEXT NOT NULL,
            request_index INTEGER NOT NULL,
            model TEXT NOT NULL,
            service_tier TEXT NOT NULL,
            context_class TEXT NOT NULL,
            uncached_input_tokens INTEGER NOT NULL,
            cached_input_tokens INTEGER NOT NULL,
            cache_write_input_tokens INTEGER NOT NULL,
            output_tokens INTEGER NOT NULL,
            reasoning_output_tokens INTEGER NOT NULL,
            input_rate TEXT NOT NULL,
            cached_input_rate TEXT NOT NULL,
            cache_write_rate TEXT,
            output_rate TEXT NOT NULL,
            input_cost_picusd INTEGER NOT NULL,
            cached_input_cost_picusd INTEGER NOT NULL,
            cache_write_cost_picusd INTEGER NOT NULL,
            output_cost_picusd INTEGER NOT NULL,
            total_cost_picusd INTEGER NOT NULL,
            PRIMARY KEY(event_id, pricing_version)
        );

        CREATE INDEX IF NOT EXISTS cost_line_items_turn_idx
        ON cost_line_items(turn_id, pricing_version, request_index);

        CREATE TABLE IF NOT EXISTS rollout_imports (
            import_id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id TEXT NOT NULL,
            rollout_path TEXT NOT NULL,
            rollout_size INTEGER NOT NULL,
            rollout_mtime_ns INTEGER NOT NULL,
            event_count INTEGER NOT NULL,
            parse_error_count INTEGER NOT NULL,
            imported_at_ms INTEGER NOT NULL
        );
        """
    )
    ensure_column(connection, "prompts", "prompt_full", "TEXT NOT NULL DEFAULT ''")
    ensure_column(connection, "prompts", "turn_context_json", "TEXT NOT NULL DEFAULT '{}'")
    ensure_column(connection, "prompts", "reasoning_effort", "TEXT NOT NULL DEFAULT ''")
    ensure_column(connection, "prompts", "service_tier", "TEXT NOT NULL DEFAULT ''")
    ensure_column(connection, "chats", "provider", "TEXT NOT NULL DEFAULT 'codex'")
    ensure_column(connection, "chats", "usage_available", "INTEGER NOT NULL DEFAULT 1")
    ensure_column(connection, "prompts", "usage_available", "INTEGER NOT NULL DEFAULT 1")
    ensure_column(
        connection,
        "prompts",
        "timestamp_source",
        "TEXT NOT NULL DEFAULT 'provider'",
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS chats_provider_recent_idx "
        "ON chats(provider, archived, updated_at_ms DESC)"
    )
    previous = connection.execute(
        "SELECT value FROM metadata WHERE key='schema_version'"
    ).fetchone()
    previous_version = int(previous["value"]) if previous else 0
    if previous_version < 3:
        # Force one complete reparse so the raw archive tables are backfilled.
        connection.execute("DELETE FROM source_state")
    connection.execute(
        "INSERT INTO metadata(key, value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(SCHEMA_VERSION),),
    )
    connection.commit()


def ensure_column(
    connection: sqlite3.Connection,
    table: str,
    column: str,
    definition: str,
) -> None:
    if column not in table_columns(connection, table):
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def table_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})")}


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def row_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def install_pricing_catalog(connection: sqlite3.Connection) -> bool:
    previous = connection.execute(
        "SELECT value FROM metadata WHERE key='pricing_version'"
    ).fetchone()
    previous_version = str(previous["value"]) if previous else ""
    connection.executemany(
        """
        INSERT INTO pricing_rates(
            pricing_version, model, service_tier, context_class,
            input_usd_per_million, cached_input_usd_per_million,
            cache_write_usd_per_million, output_usd_per_million,
            source_url, captured_at_ms
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(pricing_version, model, service_tier, context_class) DO UPDATE SET
            input_usd_per_million=excluded.input_usd_per_million,
            cached_input_usd_per_million=excluded.cached_input_usd_per_million,
            cache_write_usd_per_million=excluded.cache_write_usd_per_million,
            output_usd_per_million=excluded.output_usd_per_million,
            source_url=excluded.source_url,
            captured_at_ms=excluded.captured_at_ms
        """,
        [
            (
                PRICING_VERSION,
                rate["model"],
                rate["tier"],
                rate["context"],
                rate["input"],
                rate["cached"],
                rate["write"],
                rate["output"],
                PRICING_SOURCE_URL,
                PRICING_CAPTURED_AT_MS,
            )
            for rate in PRICING_RATES
        ],
    )
    for key, value in (
        ("pricing_version", PRICING_VERSION),
        ("pricing_source_url", PRICING_SOURCE_URL),
        ("pricing_captured_at_ms", str(PRICING_CAPTURED_AT_MS)),
    ):
        connection.execute(
            "INSERT INTO metadata(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
    return previous_version != PRICING_VERSION


def canonical_pricing_model(raw_model: str) -> str:
    value = raw_model.strip().lower()
    if value == "gpt-5.6":
        return "gpt-5.6-sol"
    for model in ("gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna", "gpt-5.5", "gpt-5.4"):
        if value == model or value.startswith(f"{model}-20"):
            return model
    return ""


def canonical_service_tier(raw_tier: str) -> str:
    value = raw_tier.strip().lower()
    return {
        "default": "standard",
        "standard": "standard",
        "priority": "fast",
        "fast": "fast",
        "batch": "batch",
        "flex": "flex",
    }.get(value, "")


def counter_delta(current: int, previous: int) -> int:
    return current - previous if current >= previous else current


def token_cost_picusd(tokens: int, usd_per_million: str) -> int:
    value = (
        Decimal(tokens)
        * Decimal(usd_per_million)
        * PICOUSD_PER_USD
        / Decimal(1_000_000)
    )
    integral = value.to_integral_exact()
    if value != integral:
        raise ArithmeticError(f"Non-integral pico-USD result: {value}")
    return int(integral)


def refresh_prompt_costs(
    connection: sqlite3.Connection,
    now_ms: int,
    turn_ids: set[str] | None = None,
) -> dict[str, int]:
    if turn_ids is not None and not turn_ids:
        return {"costs_priced": 0, "costs_unpriced": 0}

    prompt_parameters: list[Any] = []
    prompt_filter = ""
    if turn_ids is not None:
        prompt_filter = f"WHERE p.turn_id IN ({','.join('?' for _ in turn_ids)})"
        prompt_parameters.extend(sorted(turn_ids))
    prompts = connection.execute(
        f"""
        SELECT p.*, c.provider,
               COALESCE(NULLIF(p.model, ''), c.model) AS effective_model
        FROM prompts p
        JOIN chats c ON c.thread_id = p.thread_id
        {prompt_filter}
        ORDER BY p.thread_id, p.submitted_at_ms, p.turn_id
        """,
        prompt_parameters,
    ).fetchall()
    if not prompts:
        return {"costs_priced": 0, "costs_unpriced": 0}

    prompt_by_turn = {str(prompt["turn_id"]): prompt for prompt in prompts}
    thread_ids = sorted({str(prompt["thread_id"]) for prompt in prompts})
    checkpoint_placeholders = ",".join("?" for _ in thread_ids)
    checkpoints = connection.execute(
        f"""
        SELECT tc.*, re.source_line
        FROM token_checkpoints tc
        JOIN rollout_events re ON re.event_id = tc.event_id
        WHERE tc.thread_id IN ({checkpoint_placeholders})
        ORDER BY tc.thread_id, tc.timestamp_ms, re.source_line, tc.event_id
        """,
        thread_ids,
    ).fetchall()

    usage_fields = (
        "input_tokens",
        "cached_input_tokens",
        "cache_write_input_tokens",
        "output_tokens",
        "reasoning_output_tokens",
    )
    previous_by_thread: dict[str, dict[str, int]] = {}
    requests_by_turn: dict[str, list[dict[str, Any]]] = {
        turn_id: [] for turn_id in prompt_by_turn
    }
    for checkpoint in checkpoints:
        thread_id = str(checkpoint["thread_id"])
        previous = previous_by_thread.get(thread_id, {field: 0 for field in usage_fields})
        current = {field: int(checkpoint[field]) for field in usage_fields}
        delta = {
            field: counter_delta(current[field], previous[field])
            for field in usage_fields
        }
        previous_by_thread[thread_id] = current
        turn_id = str(checkpoint["turn_id"])
        if turn_id not in requests_by_turn:
            continue
        requests_by_turn[turn_id].append(
            {
                "event_id": str(checkpoint["event_id"]),
                **delta,
                "last_input_tokens": int(checkpoint["last_input_tokens"]),
                "last_cached_input_tokens": int(checkpoint["last_cached_input_tokens"]),
                "last_cache_write_input_tokens": int(checkpoint["last_cache_write_input_tokens"]),
                "last_output_tokens": int(checkpoint["last_output_tokens"]),
                "last_reasoning_output_tokens": int(checkpoint["last_reasoning_output_tokens"]),
            }
        )

    rate_map = {
        (str(rate["model"]), str(rate["tier"]), str(rate["context"])): rate
        for rate in PRICING_RATES
    }
    status_counts: dict[str, int] = {}
    cost_upsert = """
        INSERT INTO prompt_costs(
            turn_id, pricing_version, model, service_tier, status, status_detail,
            currency, request_count, short_request_count, long_request_count,
            uncached_input_tokens, cached_input_tokens, cache_write_input_tokens,
            output_tokens, reasoning_output_tokens,
            input_cost_picusd, cached_input_cost_picusd,
            cache_write_cost_picusd, output_cost_picusd, total_cost_picusd,
            calculated_at_ms, calculation_json
        ) VALUES(
            :turn_id, :pricing_version, :model, :service_tier, :status, :status_detail,
            'USD', :request_count, :short_request_count, :long_request_count,
            :uncached_input_tokens, :cached_input_tokens, :cache_write_input_tokens,
            :output_tokens, :reasoning_output_tokens,
            :input_cost_picusd, :cached_input_cost_picusd,
            :cache_write_cost_picusd, :output_cost_picusd, :total_cost_picusd,
            :calculated_at_ms, :calculation_json
        )
        ON CONFLICT(turn_id, pricing_version) DO UPDATE SET
            model=excluded.model,
            service_tier=excluded.service_tier,
            status=excluded.status,
            status_detail=excluded.status_detail,
            request_count=excluded.request_count,
            short_request_count=excluded.short_request_count,
            long_request_count=excluded.long_request_count,
            uncached_input_tokens=excluded.uncached_input_tokens,
            cached_input_tokens=excluded.cached_input_tokens,
            cache_write_input_tokens=excluded.cache_write_input_tokens,
            output_tokens=excluded.output_tokens,
            reasoning_output_tokens=excluded.reasoning_output_tokens,
            input_cost_picusd=excluded.input_cost_picusd,
            cached_input_cost_picusd=excluded.cached_input_cost_picusd,
            cache_write_cost_picusd=excluded.cache_write_cost_picusd,
            output_cost_picusd=excluded.output_cost_picusd,
            total_cost_picusd=excluded.total_cost_picusd,
            calculated_at_ms=excluded.calculated_at_ms,
            calculation_json=excluded.calculation_json
    """

    for turn_id, prompt in prompt_by_turn.items():
        provider = str(prompt["provider"] or "codex")
        raw_model = str(prompt["effective_model"] or "")
        raw_tier = str(prompt["service_tier"] or "")
        model = canonical_pricing_model(raw_model) if provider == "codex" else ""
        service_tier = (
            canonical_service_tier(raw_tier) if provider == "codex" else raw_tier
        )
        requests = requests_by_turn.get(turn_id, [])
        nonzero_requests = [
            request
            for request in requests
            if any(int(request[field]) != 0 for field in usage_fields)
        ]
        sums = {
            field: sum(int(request[field]) for request in requests)
            for field in usage_fields
        }
        reconciled = all(sums[field] == int(prompt[field]) for field in usage_fields)
        request_details_match = all(
            int(request[field]) == int(request[f"last_{field}"])
            for request in nonzero_requests
            for field in usage_fields
        )
        valid_components = all(
            int(request["cached_input_tokens"])
            + int(request["cache_write_input_tokens"])
            <= int(request["input_tokens"])
            for request in nonzero_requests
        )

        status = "priced"
        detail = "Costo token API calcolato da richieste riconciliate e tariffe versionate."
        if not int(prompt["usage_available"]):
            status = "usage_unavailable"
            detail = (
                "Il transcript locale del provider non espone contatori token "
                "affidabili; il consumo non viene stimato."
            )
        elif int(prompt["total_tokens"]) == 0:
            status = "pending"
            detail = "Il turno non ha ancora token finali."
        elif not requests:
            status = "no_checkpoints"
            detail = "Il transcript non contiene checkpoint token per il turno."
        elif not reconciled:
            status = "usage_not_reconciled"
            detail = "I delta dei checkpoint non coincidono con i totali del turno."
        elif not request_details_match:
            status = "request_usage_ambiguous"
            detail = "Il consumo della singola richiesta non coincide con last_token_usage."
        elif not valid_components:
            status = "invalid_usage_components"
            detail = "Cache read/write supera i token input della richiesta."
        elif provider != "codex":
            status = "provider_pricing_unavailable"
            detail = (
                f"Il catalogo rigoroso dei costi {provider} non è ancora disponibile; "
                "il consumo token resta misurato senza stimare il prezzo."
            )
        elif not model:
            status = "unpriced_model"
            detail = f"Nessuna tariffa ufficiale registrata per {raw_model or 'modello non rilevato'}."
        elif not service_tier:
            status = "missing_service_tier"
            detail = "Il transcript non registra il service tier; nessuna tariffa viene presunta."

        line_items: list[dict[str, Any]] = []
        short_count = 0
        long_count = 0
        component_costs = {
            "input_cost_picusd": 0,
            "cached_input_cost_picusd": 0,
            "cache_write_cost_picusd": 0,
            "output_cost_picusd": 0,
        }
        if status == "priced":
            for request_index, request in enumerate(nonzero_requests, start=1):
                context_class = (
                    "long"
                    if int(request["input_tokens"]) > LONG_CONTEXT_INPUT_THRESHOLD
                    else "short"
                )
                rate = rate_map.get((model, service_tier, context_class))
                cache_write_tokens = int(request["cache_write_input_tokens"])
                if not rate or (cache_write_tokens and rate["write"] is None):
                    status = "unsupported_rate"
                    detail = (
                        f"Tariffa {model}/{service_tier}/{context_class} non pubblicata "
                        "per tutti i componenti usati."
                    )
                    line_items = []
                    break
                uncached_input_tokens = (
                    int(request["input_tokens"])
                    - int(request["cached_input_tokens"])
                    - cache_write_tokens
                )
                item_costs = {
                    "input_cost_picusd": token_cost_picusd(uncached_input_tokens, str(rate["input"])),
                    "cached_input_cost_picusd": token_cost_picusd(
                        int(request["cached_input_tokens"]), str(rate["cached"])
                    ),
                    "cache_write_cost_picusd": (
                        token_cost_picusd(cache_write_tokens, str(rate["write"]))
                        if cache_write_tokens
                        else 0
                    ),
                    "output_cost_picusd": token_cost_picusd(
                        int(request["output_tokens"]), str(rate["output"])
                    ),
                }
                for key, value in item_costs.items():
                    component_costs[key] += value
                if context_class == "long":
                    long_count += 1
                else:
                    short_count += 1
                line_items.append(
                    {
                        "event_id": request["event_id"],
                        "turn_id": turn_id,
                        "pricing_version": PRICING_VERSION,
                        "request_index": request_index,
                        "model": model,
                        "service_tier": service_tier,
                        "context_class": context_class,
                        "uncached_input_tokens": uncached_input_tokens,
                        "cached_input_tokens": int(request["cached_input_tokens"]),
                        "cache_write_input_tokens": cache_write_tokens,
                        "output_tokens": int(request["output_tokens"]),
                        "reasoning_output_tokens": int(request["reasoning_output_tokens"]),
                        "input_rate": str(rate["input"]),
                        "cached_input_rate": str(rate["cached"]),
                        "cache_write_rate": rate["write"],
                        "output_rate": str(rate["output"]),
                        **item_costs,
                        "total_cost_picusd": sum(item_costs.values()),
                    }
                )

        connection.execute(
            "DELETE FROM cost_line_items WHERE turn_id=? AND pricing_version=?",
            (turn_id, PRICING_VERSION),
        )
        if status == "priced":
            connection.executemany(
                """
                INSERT INTO cost_line_items(
                    event_id, turn_id, pricing_version, request_index, model,
                    service_tier, context_class, uncached_input_tokens,
                    cached_input_tokens, cache_write_input_tokens, output_tokens,
                    reasoning_output_tokens, input_rate, cached_input_rate,
                    cache_write_rate, output_rate, input_cost_picusd,
                    cached_input_cost_picusd, cache_write_cost_picusd,
                    output_cost_picusd, total_cost_picusd
                ) VALUES(
                    :event_id, :turn_id, :pricing_version, :request_index, :model,
                    :service_tier, :context_class, :uncached_input_tokens,
                    :cached_input_tokens, :cache_write_input_tokens, :output_tokens,
                    :reasoning_output_tokens, :input_rate, :cached_input_rate,
                    :cache_write_rate, :output_rate, :input_cost_picusd,
                    :cached_input_cost_picusd, :cache_write_cost_picusd,
                    :output_cost_picusd, :total_cost_picusd
                )
                """,
                line_items,
            )

        total_cost = sum(component_costs.values()) if status == "priced" else None
        calculation = {
            "formula": "uncached_input*input_rate + cached_input*cached_rate + cache_write*write_rate + output*output_rate",
            "model_raw": raw_model,
            "model_priced": model,
            "provider": provider,
            "service_tier_raw": raw_tier,
            "service_tier_priced": service_tier,
            "pricing_source_url": PRICING_SOURCE_URL,
            "pricing_version": PRICING_VERSION,
            "long_context_threshold_input_tokens": LONG_CONTEXT_INPUT_THRESHOLD,
            "reasoning_note": "reasoning_output_tokens is a subset of output_tokens and is not charged twice",
            "status": status,
            "status_detail": detail,
        }
        uncached_total = max(
            0,
            int(prompt["input_tokens"])
            - int(prompt["cached_input_tokens"])
            - int(prompt["cache_write_input_tokens"]),
        )
        connection.execute(
            cost_upsert,
            {
                "turn_id": turn_id,
                "pricing_version": PRICING_VERSION,
                "model": model or raw_model,
                "service_tier": service_tier or raw_tier,
                "status": status,
                "status_detail": detail,
                "request_count": len(nonzero_requests),
                "short_request_count": short_count,
                "long_request_count": long_count,
                "uncached_input_tokens": uncached_total,
                "cached_input_tokens": int(prompt["cached_input_tokens"]),
                "cache_write_input_tokens": int(prompt["cache_write_input_tokens"]),
                "output_tokens": int(prompt["output_tokens"]),
                "reasoning_output_tokens": int(prompt["reasoning_output_tokens"]),
                "input_cost_picusd": component_costs["input_cost_picusd"] if status == "priced" else None,
                "cached_input_cost_picusd": component_costs["cached_input_cost_picusd"] if status == "priced" else None,
                "cache_write_cost_picusd": component_costs["cache_write_cost_picusd"] if status == "priced" else None,
                "output_cost_picusd": component_costs["output_cost_picusd"] if status == "priced" else None,
                "total_cost_picusd": total_cost,
                "calculated_at_ms": now_ms,
                "calculation_json": json_text(calculation),
            },
        )
        status_counts[status] = status_counts.get(status, 0) + 1

    return {
        "costs_priced": status_counts.get("priced", 0),
        "costs_unpriced": sum(
            count for status, count in status_counts.items() if status != "priced"
        ),
    }


def thread_rows(state_db: Path, limit: int) -> Iterable[dict[str, Any]]:
    with readonly_connection(state_db) as connection:
        columns = table_columns(connection, "threads")
        required = {"id", "title", "rollout_path", "created_at", "updated_at"}
        missing = required - columns
        if missing:
            raise RuntimeError(f"Unsupported Codex threads schema; missing {sorted(missing)}")

        order_column = "updated_at_ms" if "updated_at_ms" in columns else "updated_at"
        raw_rows = connection.execute(
            f"SELECT * FROM threads ORDER BY COALESCE({order_column}, updated_at) DESC LIMIT ?",
            (limit,),
        ).fetchall()
    result: list[dict[str, Any]] = []
    for raw_row in raw_rows:
        metadata = row_dict(raw_row)
        created_at_ms = metadata.get("created_at_ms")
        if not created_at_ms:
            created_at_ms = int(metadata.get("created_at") or 0) * 1000
        updated_at_ms = metadata.get("updated_at_ms")
        if not updated_at_ms:
            updated_at_ms = int(metadata.get("updated_at") or 0) * 1000
        result.append(
            {
                **metadata,
                "created_at_ms": int(created_at_ms or 0),
                "updated_at_ms": int(updated_at_ms or 0),
                "cwd": str(metadata.get("cwd") or ""),
                "surface": str(metadata.get("source") or ""),
                "source_kind": str(metadata.get("thread_source") or "unknown"),
                "model": str(metadata.get("model") or ""),
                "tokens_used": int(metadata.get("tokens_used") or 0),
                "archived": int(metadata.get("archived") or 0),
                "provider": "codex",
                "usage_available": 1,
                "metadata_json": json_text(metadata),
            }
        )
    return result


def timestamp_ms(value: str | None) -> int:
    if not value:
        return int(time.time() * 1000)
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return int(parsed.timestamp() * 1000)
    except (ValueError, TypeError):
        return int(time.time() * 1000)


def clean_preview(prompt: str, limit: int = 240) -> str:
    cleaned = re.sub(r"\s+", " ", prompt).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def empty_usage() -> dict[str, int]:
    return {field: 0 for field in TOKEN_FIELDS}


def normalized_usage(raw: Any) -> dict[str, int]:
    usage = empty_usage()
    if not isinstance(raw, dict):
        return usage
    for field in TOKEN_FIELDS:
        try:
            usage[field] = max(0, int(raw.get(field, 0)))
        except (TypeError, ValueError):
            usage[field] = 0
    return usage


def usage_delta(end: dict[str, int], start: dict[str, int]) -> dict[str, int]:
    result: dict[str, int] = {}
    for field in TOKEN_FIELDS:
        delta = end[field] - start[field]
        # A counter reset is unusual but possible after a format/client change.
        result[field] = delta if delta >= 0 else end[field]
    return result


def extract_message_text(payload: dict[str, Any]) -> str:
    direct = payload.get("message")
    if isinstance(direct, str):
        return direct
    content = payload.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if isinstance(item, str):
            parts.append(item)
            continue
        if not isinstance(item, dict):
            continue
        for key in ("text", "input_text", "output_text"):
            value = item.get(key)
            if isinstance(value, str):
                parts.append(value)
                break
    return "\n".join(parts)


def provider_timestamp_ms(value: Any, fallback_ms: int) -> int:
    if not isinstance(value, str) or not value:
        return fallback_ms
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return int(parsed.timestamp() * 1000)
    except (ValueError, TypeError):
        return fallback_ms


def content_text(content: Any, *, include_images: bool = False) -> tuple[str, bool]:
    if isinstance(content, str):
        return content, bool(content.strip())
    if not isinstance(content, list):
        return "", False
    text_parts: list[str] = []
    has_user_content = False
    for item in content:
        if isinstance(item, str):
            text_parts.append(item)
            has_user_content = has_user_content or bool(item.strip())
            continue
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("type") or "")
        if item_type in ("text", "input_text", "output_text"):
            value = item.get("text")
            if isinstance(value, str):
                text_parts.append(value)
                has_user_content = has_user_content or bool(value.strip())
        elif include_images and item_type in ("image", "document"):
            has_user_content = True
    return "\n".join(text_parts), has_user_content


def file_created_at_ms(path: Path) -> int:
    file_stat = path.stat()
    birth_seconds = getattr(file_stat, "st_birthtime", file_stat.st_mtime)
    return int(min(birth_seconds, file_stat.st_mtime) * 1000)


def source_state_key(provider: str, path: Path) -> str:
    digest = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()
    return f"source:{provider}:{digest}"


def source_is_unchanged(
    connection: sqlite3.Connection,
    key: str,
    file_stat: os.stat_result,
) -> bool:
    source = connection.execute(
        "SELECT rollout_size, rollout_mtime_ns FROM source_state WHERE thread_id = ?",
        (key,),
    ).fetchone()
    return bool(
        source
        and int(source["rollout_size"]) == file_stat.st_size
        and int(source["rollout_mtime_ns"]) == file_stat.st_mtime_ns
    )


def record_source_state(
    connection: sqlite3.Connection,
    key: str,
    file_stat: os.stat_result,
    now_ms: int,
) -> None:
    connection.execute(
        """
        INSERT INTO source_state(thread_id, rollout_size, rollout_mtime_ns, parsed_at_ms)
        VALUES(?, ?, ?, ?)
        ON CONFLICT(thread_id) DO UPDATE SET
            rollout_size=excluded.rollout_size,
            rollout_mtime_ns=excluded.rollout_mtime_ns,
            parsed_at_ms=excluded.parsed_at_ms
        """,
        (key, file_stat.st_size, file_stat.st_mtime_ns, now_ms),
    )


def read_jsonl_records(path: Path) -> tuple[list[dict[str, Any]], int]:
    records: list[dict[str, Any]] = []
    parse_errors = 0
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        lines = handle.readlines()
    for index, line in enumerate(lines):
        source_line = index + 1
        raw_json = line.rstrip("\r\n")
        if not raw_json.strip():
            continue
        try:
            record = json.loads(raw_json)
            if not isinstance(record, dict):
                raise TypeError("JSONL record is not an object")
        except (json.JSONDecodeError, TypeError):
            # A provider can be writing the final line while the collector runs.
            # Leave an incomplete tail for the next sync instead of persisting a
            # permanent parse error for a transient state.
            if index == len(lines) - 1 and not line.endswith(("\n", "\r")):
                continue
            record = {"type": "parse_error"}
            parse_errors += 1
        records.append(
            {
                "source_line": source_line,
                "raw_json": raw_json,
                "record": record,
            }
        )
    return records, parse_errors


def stable_external_event_id(
    thread_id: str,
    raw_json: str,
    occurrence: int,
) -> str:
    content_hash = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
    return hashlib.sha256(
        f"{thread_id}\n{content_hash}\n{occurrence}".encode("utf-8")
    ).hexdigest()


def claude_request_usages(raw_usage: Any) -> list[dict[str, int]]:
    if not isinstance(raw_usage, dict):
        return []
    iterations = raw_usage.get("iterations")
    sources = (
        [item for item in iterations if isinstance(item, dict)]
        if isinstance(iterations, list) and iterations
        else [raw_usage]
    )
    result: list[dict[str, int]] = []
    for source in sources:
        try:
            uncached = max(0, int(source.get("input_tokens") or 0))
            cache_read = max(0, int(source.get("cache_read_input_tokens") or 0))
            cache_write = max(0, int(source.get("cache_creation_input_tokens") or 0))
            output = max(0, int(source.get("output_tokens") or 0))
            output_details = source.get("output_tokens_details")
            reasoning = (
                max(0, int(output_details.get("thinking_tokens") or 0))
                if isinstance(output_details, dict)
                else 0
            )
        except (TypeError, ValueError):
            continue
        total_input = uncached + cache_read + cache_write
        result.append(
            {
                "input_tokens": total_input,
                "cached_input_tokens": cache_read,
                "cache_write_input_tokens": cache_write,
                "output_tokens": output,
                "reasoning_output_tokens": min(reasoning, output),
                "total_tokens": total_input + output,
            }
        )
    return result


def is_claude_human_prompt(record: dict[str, Any]) -> bool:
    if record.get("type") != "user" or record.get("isMeta"):
        return False
    if any(
        record.get(key) is not None
        for key in ("toolUseResult", "sourceToolAssistantUUID", "sourceToolUseID")
    ):
        return False
    origin = record.get("origin")
    if isinstance(origin, dict) and origin.get("kind") == "task-notification":
        return False
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    _, has_user_content = content_text(content, include_images=True)
    return has_user_content


def parse_claude_session(
    entries: list[dict[str, Any]],
    session_id: str,
    path: Path,
    parse_errors: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    thread_id = f"claude:{session_id}"
    fallback_ms = int(path.stat().st_mtime * 1000)
    by_uuid: dict[str, dict[str, Any]] = {}
    prompt_key_by_uuid: dict[str, str] = {}
    prompt_candidates: dict[str, list[dict[str, Any]]] = {}

    for entry in entries:
        record = entry["record"]
        record_uuid = str(record.get("uuid") or "")
        if record_uuid:
            by_uuid[record_uuid] = entry
        if not is_claude_human_prompt(record):
            continue
        prompt_key = str(record.get("promptId") or record_uuid or entry["source_line"])
        prompt_candidates.setdefault(prompt_key, []).append(entry)
        if record_uuid:
            prompt_key_by_uuid[record_uuid] = prompt_key

    canonical_prompts: dict[str, dict[str, Any]] = {}
    for prompt_key, candidates in prompt_candidates.items():
        def prompt_score(entry: dict[str, Any]) -> tuple[int, int, int]:
            record = entry["record"]
            origin = record.get("origin")
            human_origin = int(
                isinstance(origin, dict) and origin.get("kind") == "human"
            )
            sdk_prompt = int(record.get("promptSource") == "sdk")
            return (-human_origin, -sdk_prompt, int(entry["source_line"]))

        canonical_prompts[prompt_key] = min(candidates, key=prompt_score)

    ancestry_cache: dict[str, str] = {}

    def prompt_key_for(entry: dict[str, Any]) -> str:
        record = entry["record"]
        record_uuid = str(record.get("uuid") or "")
        if record_uuid in prompt_key_by_uuid:
            return prompt_key_by_uuid[record_uuid]
        if record_uuid in ancestry_cache:
            return ancestry_cache[record_uuid]
        current_uuid = str(record.get("parentUuid") or "")
        visited: list[str] = []
        result = ""
        while current_uuid and current_uuid not in visited:
            if current_uuid in prompt_key_by_uuid:
                result = prompt_key_by_uuid[current_uuid]
                break
            if current_uuid in ancestry_cache:
                result = ancestry_cache[current_uuid]
                break
            visited.append(current_uuid)
            parent_entry = by_uuid.get(current_uuid)
            if not parent_entry:
                break
            current_uuid = str(parent_entry["record"].get("parentUuid") or "")
        for visited_uuid in visited:
            ancestry_cache[visited_uuid] = result
        if record_uuid:
            ancestry_cache[record_uuid] = result
        return result

    prompts_by_key: dict[str, dict[str, Any]] = {}
    for prompt_key, entry in canonical_prompts.items():
        record = entry["record"]
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        prompt_text, _ = content_text(content, include_images=True)
        when = provider_timestamp_ms(
            record.get("timestamp"), fallback_ms + int(entry["source_line"])
        )
        prompts_by_key[prompt_key] = {
            "turn_id": f"{thread_id}:{prompt_key}",
            "thread_id": thread_id,
            "usage_available": 1,
            "timestamp_source": "provider",
            "submitted_at_ms": when,
            "updated_at_ms": when,
            "prompt_preview": clean_preview(prompt_text),
            "prompt_sha256": (
                hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()
                if prompt_text
                else ""
            ),
            "prompt_characters": len(prompt_text),
            "prompt_full": prompt_text,
            "turn_context_json": json_text(
                {
                    "provider": "claude",
                    "prompt_id": prompt_key,
                    "permission_mode": record.get("permissionMode"),
                    "entrypoint": record.get("entrypoint"),
                }
            ),
            "model": "",
            "reasoning_effort": "",
            "service_tier": "",
            **empty_usage(),
            "context_window": 0,
        }

    occurrences: dict[str, int] = {}
    events: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    tools: list[dict[str, Any]] = []
    event_by_line: dict[int, dict[str, Any]] = {}
    chat_model = ""
    chat_cwd = ""
    surface = "claude-code"
    custom_title = ""
    timestamps: list[int] = []

    for entry in entries:
        source_line = int(entry["source_line"])
        raw_json = str(entry["raw_json"])
        record = entry["record"]
        raw_hash = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
        occurrence = occurrences.get(raw_hash, 0)
        occurrences[raw_hash] = occurrence + 1
        event_id = stable_external_event_id(thread_id, raw_json, occurrence)
        kind = str(record.get("type") or "")
        when = provider_timestamp_ms(record.get("timestamp"), fallback_ms + source_line)
        timestamps.append(when)
        prompt_key = prompt_key_for(entry)
        turn_id = f"{thread_id}:{prompt_key}" if prompt_key else ""
        message = record.get("message")
        message_value = message if isinstance(message, dict) else {}
        role = str(message_value.get("role") or "")
        if not role and kind in ("user", "assistant"):
            role = kind
        content = message_value.get("content")
        text_value, _ = content_text(content)

        tool_name = ""
        call_id = ""
        tool_status = ""
        if isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                item_type = str(item.get("type") or "")
                if item_type == "tool_use":
                    tool_name = str(item.get("name") or "")
                    call_id = str(item.get("id") or "")
                    break
                if item_type == "tool_result":
                    call_id = str(item.get("tool_use_id") or "")
                    tool_status = "error" if item.get("is_error") else "completed"
                    break

        event = {
            "event_id": event_id,
            "thread_id": thread_id,
            "source_line": source_line,
            "timestamp_ms": when,
            "record_type": kind,
            "event_type": kind,
            "role": role,
            "tool_name": tool_name,
            "turn_id": turn_id,
            "raw_json": raw_json,
            "raw_bytes": len((raw_json + "\n").encode("utf-8")),
        }
        events.append(event)
        event_by_line[source_line] = event
        if role:
            messages.append(
                {
                    "event_id": event_id,
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "timestamp_ms": when,
                    "role": role,
                    "message_kind": kind,
                    "phase": "",
                    "text_preview": clean_preview(text_value, 500),
                    "text_characters": len(text_value),
                }
            )
        if tool_name or call_id:
            tools.append(
                {
                    "event_id": event_id,
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "timestamp_ms": when,
                    "record_type": kind,
                    "tool_name": tool_name,
                    "call_id": call_id,
                    "status": tool_status,
                }
            )

        model = str(message_value.get("model") or "")
        if model:
            chat_model = model
        if record.get("cwd"):
            chat_cwd = str(record.get("cwd"))
        if record.get("entrypoint"):
            surface = str(record.get("entrypoint"))
        if kind == "custom-title":
            title_value = (
                record.get("customTitle")
                or record.get("title")
                or record.get("content")
            )
            if isinstance(title_value, str) and title_value.strip():
                custom_title = title_value.strip()

    # Claude emits one assistant row per content block and repeats usage. Keep
    # the final row for each provider message ID, which is the reconciled usage.
    assistant_by_message_id: dict[str, dict[str, Any]] = {}
    for entry in entries:
        record = entry["record"]
        if record.get("type") != "assistant":
            continue
        message = record.get("message")
        message_value = message if isinstance(message, dict) else {}
        message_id = str(message_value.get("id") or record.get("uuid") or "")
        if not message_id:
            continue
        assistant_by_message_id[message_id] = entry

    requests: list[dict[str, Any]] = []
    for message_id, entry in assistant_by_message_id.items():
        record = entry["record"]
        message = record.get("message")
        message_value = message if isinstance(message, dict) else {}
        raw_usage = message_value.get("usage")
        usages = claude_request_usages(raw_usage)
        if not usages:
            continue
        usage_value = raw_usage if isinstance(raw_usage, dict) else {}
        iterations = usage_value.get("iterations")
        iteration_values = (
            [item for item in iterations if isinstance(item, dict)]
            if isinstance(iterations, list) and iterations
            else [usage_value]
        )
        prompt_key = prompt_key_for(entry)
        source_line = int(entry["source_line"])
        when = provider_timestamp_ms(record.get("timestamp"), fallback_ms + source_line)
        for index, usage in enumerate(usages):
            iteration = iteration_values[index] if index < len(iteration_values) else {}
            fallback_message = iteration.get("fallback_message")
            fallback_value = (
                fallback_message if isinstance(fallback_message, dict) else {}
            )
            request_model = str(
                iteration.get("model")
                or fallback_value.get("model")
                or message_value.get("model")
                or ""
            )
            requests.append(
                {
                    "message_id": message_id,
                    "iteration_index": index,
                    "entry": entry,
                    "prompt_key": prompt_key,
                    "timestamp_ms": when,
                    "model": request_model,
                    "service_tier": str(
                        iteration.get("service_tier")
                        or usage_value.get("service_tier")
                        or ""
                    ),
                    "usage": usage,
                }
            )

    requests.sort(
        key=lambda request: (
            int(request["timestamp_ms"]),
            int(request["entry"]["source_line"]),
            int(request["iteration_index"]),
        )
    )
    cumulative = empty_usage()
    checkpoints: list[dict[str, Any]] = []
    for request in requests:
        usage = request["usage"]
        for field in TOKEN_FIELDS:
            cumulative[field] += int(usage[field])
        prompt_key = str(request["prompt_key"] or "")
        turn_id = f"{thread_id}:{prompt_key}" if prompt_key else ""
        prompt = prompts_by_key.get(prompt_key)
        if prompt:
            for field in TOKEN_FIELDS:
                prompt[field] += int(usage[field])
            prompt["updated_at_ms"] = max(
                int(prompt["updated_at_ms"]), int(request["timestamp_ms"])
            )
            if request["model"]:
                prompt["model"] = str(request["model"])
            if request["service_tier"]:
                prompt["service_tier"] = str(request["service_tier"])

        entry = request["entry"]
        raw_event = event_by_line[int(entry["source_line"])]
        usage_count = len(
            claude_request_usages(
                (entry["record"].get("message") or {}).get("usage")
                if isinstance(entry["record"].get("message"), dict)
                else None
            )
        )
        if usage_count > 1:
            # token_checkpoints are ordered by source line and event ID during
            # cost reconciliation. Keep the iteration suffix lexical so a
            # fallback request can never sort before the request it follows.
            iteration_event_id = (
                f"{raw_event['event_id']}:usage:"
                f"{int(request['iteration_index']):06d}"
            )
            iteration_raw = json_text(
                {
                    "message_id": request["message_id"],
                    "iteration_index": request["iteration_index"],
                    "usage": usage,
                }
            )
            events.append(
                {
                    **raw_event,
                    "event_id": iteration_event_id,
                    "record_type": "usage_iteration",
                    "event_type": "token_usage",
                    "raw_json": iteration_raw,
                    "raw_bytes": len(iteration_raw.encode("utf-8")),
                    "turn_id": turn_id,
                }
            )
            checkpoint_event_id = iteration_event_id
        else:
            checkpoint_event_id = str(raw_event["event_id"])
        checkpoints.append(
            {
                "event_id": checkpoint_event_id,
                "thread_id": thread_id,
                "turn_id": turn_id,
                "timestamp_ms": int(request["timestamp_ms"]),
                **cumulative,
                "last_input_tokens": int(usage["input_tokens"]),
                "last_cached_input_tokens": int(usage["cached_input_tokens"]),
                "last_cache_write_input_tokens": int(
                    usage["cache_write_input_tokens"]
                ),
                "last_output_tokens": int(usage["output_tokens"]),
                "last_reasoning_output_tokens": int(
                    usage["reasoning_output_tokens"]
                ),
                "last_total_tokens": int(usage["total_tokens"]),
                "context_window": 0,
                "rate_limits_json": "{}",
            }
        )

    prompts = sorted(
        prompts_by_key.values(),
        key=lambda prompt: (int(prompt["submitted_at_ms"]), str(prompt["turn_id"])),
    )
    first_prompt = prompts[0]["prompt_preview"] if prompts else ""
    title = custom_title or clean_preview(str(first_prompt), 80)
    created_at_ms = min(timestamps) if timestamps else file_created_at_ms(path)
    updated_at_ms = max(timestamps) if timestamps else int(path.stat().st_mtime * 1000)
    source_kind = (
        "user"
        if session_id == path.stem
        and not any(bool(entry["record"].get("isSidechain")) for entry in entries)
        else "subagent"
    )
    row = {
        "id": thread_id,
        "provider": "claude",
        "title": title,
        "cwd": chat_cwd,
        "surface": surface,
        "source_kind": source_kind,
        "model": chat_model,
        "rollout_path": str(path),
        "created_at_ms": created_at_ms,
        "updated_at_ms": updated_at_ms,
        "tokens_used": int(cumulative["total_tokens"]),
        "usage_available": 1,
        "archived": 0,
        "metadata_json": json_text(
            {
                "provider": "claude",
                "session_id": session_id,
                "source_kind": source_kind,
                "surface": surface,
                "rollout_path": str(path),
            }
        ),
    }
    archive = {
        "prompts": prompts,
        "cumulative": cumulative,
        "events": events,
        "messages": messages,
        "tools": tools,
        "checkpoints": checkpoints,
        "parse_errors": parse_errors,
    }
    return row, archive


def parse_claude_file(
    path: Path,
    explicit_session_ids: set[str],
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    records, parse_errors = read_jsonl_records(path)
    grouped: dict[str, list[dict[str, Any]]] = {}
    is_subagent_file = "subagents" in path.parts
    parent_session_id = path.parent.parent.name if is_subagent_file else ""
    for entry in records:
        record = entry["record"]
        if is_subagent_file:
            session_id = f"{parent_session_id}:subagent:{path.stem}"
        elif record.get("isSidechain"):
            base_session_id = str(record.get("sessionId") or path.stem)
            agent_id = str(record.get("agentId") or "unknown")
            agent_file_stem = agent_id if agent_id.startswith("agent-") else f"agent-{agent_id}"
            session_id = f"{base_session_id}:subagent:{agent_file_stem}"
            if session_id in explicit_session_ids:
                # Claude mirrors sidechain rows into some main transcripts. A
                # dedicated subagent JSONL is the canonical, non-duplicated copy.
                continue
        else:
            session_id = str(record.get("sessionId") or path.stem)
        grouped.setdefault(session_id, []).append(entry)
    result: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for session_id, entries in grouped.items():
        result.append(
            parse_claude_session(
                entries,
                session_id,
                path,
                parse_errors
                if session_id == path.stem or is_subagent_file
                else 0,
            )
        )
    return result


def cursor_model(record: dict[str, Any]) -> str:
    message = record.get("message")
    message_value = message if isinstance(message, dict) else {}
    direct = record.get("model") or message_value.get("model")
    if isinstance(direct, str) and direct:
        return direct
    content = message_value.get("content")
    if not isinstance(content, list):
        return ""
    for item in content:
        if not isinstance(item, dict):
            continue
        provider_options = item.get("providerOptions")
        if not isinstance(provider_options, dict):
            continue
        cursor_options = provider_options.get("cursor")
        if isinstance(cursor_options, dict) and cursor_options.get("modelName"):
            return str(cursor_options["modelName"])
    return ""


def cursor_query_bodies(transcript_text: str) -> list[str]:
    stack: list[dict[str, Any]] = []
    captures: list[tuple[int, str]] = []
    for match in re.finditer(
        r"<(/?)user_query\b[^>]*>",
        transcript_text,
        flags=re.IGNORECASE,
    ):
        if not match.group(1):
            if stack:
                stack[-1]["has_child"] = True
            stack.append({"content_start": match.end(), "has_child": False})
            continue
        if not stack:
            continue
        query = stack.pop()
        if query["has_child"]:
            continue
        body = transcript_text[int(query["content_start"]):match.start()].strip()
        if body:
            captures.append((int(query["content_start"]), body))
    return [body for _, body in sorted(captures)]


def cursor_prompt_text(
    content: Any,
    *,
    require_envelope: bool = False,
) -> tuple[str, bool]:
    transcript_text, has_text = content_text(content)
    if not has_text:
        return "", False
    queries = cursor_query_bodies(transcript_text)
    if queries:
        return "\n\n".join(queries), True
    if require_envelope:
        return "", False

    # Cursor also serializes internal context as role=user records. Keep those
    # records in the raw archive, but do not present them as human prompts.
    remainder = transcript_text.strip()
    for tag in (
        "timestamp",
        "mcp_server_catalog",
        "system_reminder",
        "available_skills",
        "cursor_rules",
        "hooks_context",
        "git_status",
        "mcp_meta_tools",
        "agent_transcripts",
    ):
        remainder = re.sub(
            rf"<{tag}\b[^>]*>.*?</{tag}>",
            "",
            remainder,
            flags=re.IGNORECASE | re.DOTALL,
        ).strip()
    if not remainder:
        return "", False
    return remainder, True


def parse_cursor_file(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    records, parse_errors = read_jsonl_records(path)
    thread_id = f"cursor:{path.stem}"
    file_stat = path.stat()
    created_at_ms = file_created_at_ms(path)
    updated_at_ms = int(file_stat.st_mtime * 1000)
    project_slug = ""
    try:
        transcript_index = path.parts.index("agent-transcripts")
        project_slug = path.parts[transcript_index - 1]
    except (ValueError, IndexError):
        pass
    source_kind = "subagent" if "subagents" in path.parts else "user"
    occurrences: dict[str, int] = {}
    events: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    tools: list[dict[str, Any]] = []
    prompts: list[dict[str, Any]] = []
    active_turn_id = ""
    model = ""
    uses_query_envelopes = any(
        record.get("role") == "user"
        and "<user_query" in content_text(
            (record.get("message") or {}).get("content")
            if isinstance(record.get("message"), dict)
            else None
        )[0].lower()
        for record in (entry["record"] for entry in records)
    )

    for entry in records:
        source_line = int(entry["source_line"])
        raw_json = str(entry["raw_json"])
        record = entry["record"]
        raw_hash = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
        occurrence = occurrences.get(raw_hash, 0)
        occurrences[raw_hash] = occurrence + 1
        event_id = stable_external_event_id(thread_id, raw_json, occurrence)
        role = str(record.get("role") or "")
        message = record.get("message")
        message_value = message if isinstance(message, dict) else {}
        content_value = message_value.get("content")
        text_value, _ = content_text(content_value)
        prompt_text, has_prompt = cursor_prompt_text(
            content_value,
            require_envelope=uses_query_envelopes,
        )
        when = created_at_ms + source_line
        if role == "user" and has_prompt:
            prompt_key = hashlib.sha256(
                f"{source_line}\n{raw_json}".encode("utf-8")
            ).hexdigest()[:24]
            active_turn_id = f"{thread_id}:{prompt_key}"
            prompts.append(
                {
                    "turn_id": active_turn_id,
                    "thread_id": thread_id,
                    "usage_available": 0,
                    "timestamp_source": "file_order",
                    "submitted_at_ms": when,
                    "updated_at_ms": when,
                    "prompt_preview": clean_preview(prompt_text),
                    "prompt_sha256": hashlib.sha256(
                        prompt_text.encode("utf-8")
                    ).hexdigest(),
                    "prompt_characters": len(prompt_text),
                    "prompt_full": prompt_text,
                    "turn_context_json": json_text(
                        {"provider": "cursor", "source_line": source_line}
                    ),
                    "model": "",
                    "reasoning_effort": "",
                    "service_tier": "",
                    **empty_usage(),
                    "context_window": 0,
                }
            )

        detected_model = cursor_model(record)
        if detected_model:
            model = detected_model
            if prompts:
                prompts[-1]["model"] = detected_model

        tool_items: list[dict[str, Any]] = []
        content = message_value.get("content")
        if isinstance(content, list):
            for content_index, item in enumerate(content):
                if not isinstance(item, dict):
                    continue
                item_type = str(item.get("type") or "")
                if "tool" not in item_type:
                    continue
                tool_items.append(
                    {
                        "content_index": content_index,
                        "item_type": item_type,
                        "tool_name": str(item.get("name") or ""),
                        "call_id": str(
                            item.get("id") or item.get("toolCallId") or ""
                        ),
                        "status": str(item.get("status") or ""),
                    }
                )
        tool_name = str(tool_items[0]["tool_name"]) if tool_items else ""
        record_type = str(record.get("type") or "message")
        source_event = {
            "event_id": event_id,
            "thread_id": thread_id,
            "source_line": source_line,
            "timestamp_ms": when,
            "record_type": record_type,
            "event_type": role or record_type,
            "role": role,
            "tool_name": tool_name,
            "turn_id": active_turn_id,
            "raw_json": raw_json,
            "raw_bytes": len((raw_json + "\n").encode("utf-8")),
        }
        events.append(source_event)
        if role:
            messages.append(
                {
                    "event_id": event_id,
                    "thread_id": thread_id,
                    "turn_id": active_turn_id,
                    "timestamp_ms": when,
                    "role": role,
                    "message_kind": role,
                    "phase": "",
                    "text_preview": clean_preview(text_value, 500),
                    "text_characters": len(text_value),
                }
            )
        for tool_item in tool_items:
            tool_event_id = (
                f"{event_id}:tool:{int(tool_item['content_index']):06d}"
            )
            tool_raw = json_text(
                {
                    "provider": "cursor",
                    "source_event_id": event_id,
                    "content_index": int(tool_item["content_index"]),
                    "item_type": str(tool_item["item_type"]),
                }
            )
            events.append(
                {
                    **source_event,
                    "event_id": tool_event_id,
                    "record_type": "tool_content_item",
                    "event_type": str(tool_item["item_type"]),
                    "tool_name": str(tool_item["tool_name"]),
                    "raw_json": tool_raw,
                    "raw_bytes": len(tool_raw.encode("utf-8")),
                }
            )
            tools.append(
                {
                    "event_id": tool_event_id,
                    "thread_id": thread_id,
                    "turn_id": active_turn_id,
                    "timestamp_ms": when,
                    "record_type": str(tool_item["item_type"]),
                    "tool_name": str(tool_item["tool_name"]),
                    "call_id": str(tool_item["call_id"]),
                    "status": str(tool_item["status"]),
                }
            )

    title = prompts[0]["prompt_preview"] if prompts else ""
    row = {
        "id": thread_id,
        "provider": "cursor",
        "title": clean_preview(str(title), 80),
        "cwd": "" if project_slug == "empty-window" else project_slug,
        "surface": "cursor-agent",
        "source_kind": source_kind,
        "model": model,
        "rollout_path": str(path),
        "created_at_ms": created_at_ms,
        "updated_at_ms": updated_at_ms,
        "tokens_used": 0,
        "usage_available": 0,
        "archived": 0,
        "metadata_json": json_text(
            {
                "provider": "cursor",
                "session_id": path.stem,
                "project_slug": project_slug,
                "source_kind": source_kind,
                "rollout_path": str(path),
                "timestamp_note": "message_order_derived_from_file",
                "usage_note": "local_transcript_has_no_token_counters",
            }
        ),
    }
    archive = {
        "prompts": prompts,
        "cumulative": empty_usage(),
        "events": events,
        "messages": messages,
        "tools": tools,
        "checkpoints": [],
        "parse_errors": parse_errors,
    }
    return row, archive


def parse_rollout(path: Path, thread_id: str) -> dict[str, Any]:
    prompts: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    tools: list[dict[str, Any]] = []
    checkpoints: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    cumulative = empty_usage()
    current_turn_id = ""
    active_service_tier = ""
    active_reasoning_effort = ""
    active_model = ""
    occurrences: dict[str, int] = {}
    call_tools: dict[str, str] = {}
    parse_errors = 0

    def finalize() -> None:
        nonlocal current
        if not current:
            return
        end = current.get("end_usage") or current["start_usage"]
        delta = usage_delta(end, current["start_usage"])
        prompt = current.get("prompt", "")
        prompts.append(
            {
                "turn_id": current["turn_id"],
                "thread_id": thread_id,
                "usage_available": 1,
                "timestamp_source": "provider",
                "submitted_at_ms": current["submitted_at_ms"],
                "updated_at_ms": current.get("updated_at_ms", current["submitted_at_ms"]),
                "prompt_preview": clean_preview(prompt),
                "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest() if prompt else "",
                "prompt_characters": len(prompt),
                "prompt_full": prompt,
                "turn_context_json": current.get("turn_context_json", "{}"),
                "model": current.get("model", ""),
                "reasoning_effort": current.get("reasoning_effort", ""),
                "service_tier": current.get("service_tier", ""),
                **delta,
                "context_window": int(current.get("context_window", 0)),
            }
        )
        current = None

    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for source_line, line in enumerate(handle, start=1):
            raw_json = line.rstrip("\r\n")
            content_hash = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
            occurrence = occurrences.get(content_hash, 0)
            occurrences[content_hash] = occurrence + 1
            event_id = hashlib.sha256(
                f"{thread_id}\n{content_hash}\n{occurrence}".encode("utf-8")
            ).hexdigest()
            try:
                record = json.loads(raw_json)
            except (json.JSONDecodeError, TypeError):
                record = {"type": "parse_error", "payload": {}}
                parse_errors += 1
            kind = str(record.get("type") or "")
            payload_value = record.get("payload")
            payload = payload_value if isinstance(payload_value, dict) else {}
            when = timestamp_ms(record.get("timestamp"))
            event_type = str(payload.get("type") or kind)

            if kind == "turn_context":
                current_turn_id = str(payload.get("turn_id") or current_turn_id)
            elif payload.get("turn_id"):
                current_turn_id = str(payload["turn_id"])

            role = str(payload.get("role") or "")
            if not role and event_type == "user_message":
                role = "user"
            elif not role and event_type in ("agent_message", "assistant_message"):
                role = "assistant"
            tool_name = str(payload.get("name") or payload.get("tool_name") or "")
            call_id = str(payload.get("call_id") or "")
            if tool_name and call_id:
                call_tools[call_id] = tool_name
            elif call_id:
                tool_name = call_tools.get(call_id, "")
            status = str(payload.get("status") or "")
            phase = str(payload.get("phase") or "")

            events.append(
                {
                    "event_id": event_id,
                    "thread_id": thread_id,
                    "source_line": source_line,
                    "timestamp_ms": when,
                    "record_type": kind,
                    "event_type": event_type,
                    "role": role,
                    "tool_name": tool_name,
                    "turn_id": current_turn_id,
                    "raw_json": raw_json,
                    "raw_bytes": len(line.encode("utf-8")),
                }
            )

            message_text = extract_message_text(payload)
            if role or event_type in ("user_message", "agent_message", "assistant_message"):
                messages.append(
                    {
                        "event_id": event_id,
                        "thread_id": thread_id,
                        "turn_id": current_turn_id,
                        "timestamp_ms": when,
                        "role": role,
                        "message_kind": event_type,
                        "phase": phase,
                        "text_preview": clean_preview(message_text, 500),
                        "text_characters": len(message_text),
                    }
                )

            is_tool_event = bool(
                tool_name
                or call_id
                or "tool_call" in event_type
                or event_type in ("function_call", "function_call_output")
            )
            if is_tool_event:
                tools.append(
                    {
                        "event_id": event_id,
                        "thread_id": thread_id,
                        "turn_id": current_turn_id,
                        "timestamp_ms": when,
                        "record_type": event_type,
                        "tool_name": tool_name,
                        "call_id": call_id,
                        "status": status,
                    }
                )

            if kind == "turn_context":
                turn_id = str(payload.get("turn_id") or "")
                context_model = str(payload.get("model") or active_model)
                context_effort = str(
                    payload.get("effort")
                    or payload.get("reasoning_effort")
                    or active_reasoning_effort
                )
                if context_model:
                    active_model = context_model
                if context_effort:
                    active_reasoning_effort = context_effort
                if current and current["turn_id"] != turn_id:
                    finalize()
                if not current:
                    current = {
                        "turn_id": turn_id or f"{thread_id}:{when}",
                        "submitted_at_ms": when,
                        "updated_at_ms": when,
                        "model": context_model,
                        "reasoning_effort": context_effort,
                        "service_tier": active_service_tier,
                        "prompt": "",
                        "turn_context_json": json_text(payload),
                        "start_usage": dict(cumulative),
                    }
                else:
                    if context_model:
                        current["model"] = context_model
                    if context_effort:
                        current["reasoning_effort"] = context_effort
                    if active_service_tier:
                        current["service_tier"] = active_service_tier
                    current["turn_context_json"] = json_text(payload)
                continue

            if kind != "event_msg":
                continue

            event_type = payload.get("type")
            if event_type == "thread_settings_applied":
                settings_value = payload.get("thread_settings")
                settings = settings_value if isinstance(settings_value, dict) else {}
                if settings.get("service_tier") is not None:
                    active_service_tier = str(settings.get("service_tier") or "")
                if settings.get("reasoning_effort") is not None:
                    active_reasoning_effort = str(settings.get("reasoning_effort") or "")
                if settings.get("model") is not None:
                    active_model = str(settings.get("model") or "")
                continue

            if event_type == "user_message":
                if not current:
                    current = {
                        "turn_id": f"{thread_id}:{when}",
                        "submitted_at_ms": when,
                        "updated_at_ms": when,
                        "model": active_model,
                        "reasoning_effort": active_reasoning_effort,
                        "service_tier": active_service_tier,
                        "prompt": "",
                        "turn_context_json": "{}",
                        "start_usage": dict(cumulative),
                    }
                prompt = payload.get("message")
                if isinstance(prompt, str):
                    current["prompt"] = prompt
                    current["submitted_at_ms"] = when
                continue

            if event_type == "token_count":
                info = payload.get("info") or {}
                total = normalized_usage(info.get("total_token_usage"))
                last = normalized_usage(info.get("last_token_usage"))
                cumulative = total
                try:
                    context_window = int(info.get("model_context_window") or 0)
                except (TypeError, ValueError):
                    context_window = 0
                checkpoints.append(
                    {
                        "event_id": event_id,
                        "thread_id": thread_id,
                        "turn_id": current_turn_id,
                        "timestamp_ms": when,
                        **total,
                        "last_input_tokens": last["input_tokens"],
                        "last_cached_input_tokens": last["cached_input_tokens"],
                        "last_cache_write_input_tokens": last["cache_write_input_tokens"],
                        "last_output_tokens": last["output_tokens"],
                        "last_reasoning_output_tokens": last["reasoning_output_tokens"],
                        "last_total_tokens": last["total_tokens"],
                        "context_window": context_window,
                        "rate_limits_json": json_text(payload.get("rate_limits")),
                    }
                )
                if current:
                    current["end_usage"] = dict(total)
                    current["updated_at_ms"] = when
                    current["context_window"] = context_window

    finalize()
    return {
        "prompts": prompts,
        "cumulative": cumulative,
        "events": events,
        "messages": messages,
        "tools": tools,
        "checkpoints": checkpoints,
        "parse_errors": parse_errors,
    }


def upsert_chat(connection: sqlite3.Connection, row: dict[str, Any], now_ms: int, state_db: Path) -> None:
    provider = str(row.get("provider") or "codex")
    fallback_titles = {
        "claude": "Chat Claude Code senza titolo",
        "cursor": "Chat Cursor senza titolo",
    }
    title = str(row["title"] or "").strip() or fallback_titles.get(
        provider, "Task Codex senza titolo"
    )
    connection.execute(
        """
        INSERT INTO chats(
            thread_id, provider, title, cwd, surface, source_kind, model, rollout_path,
            created_at_ms, updated_at_ms, tokens_used, usage_available,
            archived, last_seen_ms
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(thread_id) DO UPDATE SET
            provider=excluded.provider,
            title=excluded.title,
            cwd=excluded.cwd,
            surface=excluded.surface,
            source_kind=excluded.source_kind,
            model=excluded.model,
            rollout_path=excluded.rollout_path,
            created_at_ms=excluded.created_at_ms,
            updated_at_ms=excluded.updated_at_ms,
            tokens_used=excluded.tokens_used,
            usage_available=excluded.usage_available,
            archived=excluded.archived,
            last_seen_ms=excluded.last_seen_ms
        """,
        (
            str(row["id"]),
            provider,
            title,
            str(row["cwd"] or ""),
            str(row["surface"] or ""),
            str(row["source_kind"] or "user"),
            str(row["model"] or ""),
            str(row["rollout_path"] or ""),
            int(row["created_at_ms"] or 0),
            int(row["updated_at_ms"] or 0),
            int(row["tokens_used"] or 0),
            int(row.get("usage_available", 1)),
            int(row["archived"] or 0),
            now_ms,
        ),
    )
    metadata_json = str(row["metadata_json"])
    metadata_sha256 = hashlib.sha256(metadata_json.encode("utf-8")).hexdigest()
    connection.execute(
        """
        INSERT INTO thread_snapshots(
            thread_id, metadata_json, metadata_sha256, source_db_path, collected_at_ms
        ) VALUES(?, ?, ?, ?, ?)
        ON CONFLICT(thread_id) DO UPDATE SET
            metadata_json=excluded.metadata_json,
            metadata_sha256=excluded.metadata_sha256,
            source_db_path=excluded.source_db_path,
            collected_at_ms=excluded.collected_at_ms
        """,
        (str(row["id"]), metadata_json, metadata_sha256, str(state_db), now_ms),
    )
    connection.execute(
        """
        INSERT INTO thread_state_history(
            thread_id, metadata_sha256, metadata_json, source_db_path,
            first_seen_ms, last_seen_ms
        ) VALUES(?, ?, ?, ?, ?, ?)
        ON CONFLICT(thread_id, metadata_sha256) DO UPDATE SET
            last_seen_ms=excluded.last_seen_ms
        """,
        (str(row["id"]), metadata_sha256, metadata_json, str(state_db), now_ms, now_ms),
    )


def upsert_prompts(connection: sqlite3.Connection, prompts: list[dict[str, Any]]) -> None:
    statement = """
        INSERT INTO prompts(
            turn_id, thread_id, usage_available, timestamp_source,
            submitted_at_ms, updated_at_ms,
            prompt_preview, prompt_sha256, prompt_characters, prompt_full,
            turn_context_json, model, reasoning_effort, service_tier,
            input_tokens, cached_input_tokens, cache_write_input_tokens,
            output_tokens, reasoning_output_tokens, total_tokens, context_window
        ) VALUES(
            :turn_id, :thread_id, :usage_available, :timestamp_source,
            :submitted_at_ms, :updated_at_ms,
            :prompt_preview, :prompt_sha256, :prompt_characters, :prompt_full,
            :turn_context_json, :model, :reasoning_effort, :service_tier,
            :input_tokens, :cached_input_tokens, :cache_write_input_tokens,
            :output_tokens, :reasoning_output_tokens, :total_tokens, :context_window
        )
        ON CONFLICT(turn_id) DO UPDATE SET
            thread_id=excluded.thread_id,
            usage_available=excluded.usage_available,
            timestamp_source=excluded.timestamp_source,
            submitted_at_ms=excluded.submitted_at_ms,
            updated_at_ms=excluded.updated_at_ms,
            prompt_preview=CASE
                WHEN excluded.prompt_preview = '' THEN prompts.prompt_preview
                ELSE excluded.prompt_preview
            END,
            prompt_sha256=CASE
                WHEN excluded.prompt_sha256 = '' THEN prompts.prompt_sha256
                ELSE excluded.prompt_sha256
            END,
            prompt_characters=MAX(prompts.prompt_characters, excluded.prompt_characters),
            prompt_full=CASE
                WHEN excluded.prompt_full = '' THEN prompts.prompt_full
                ELSE excluded.prompt_full
            END,
            turn_context_json=CASE
                WHEN excluded.turn_context_json = '{}' THEN prompts.turn_context_json
                ELSE excluded.turn_context_json
            END,
            model=CASE WHEN excluded.model = '' THEN prompts.model ELSE excluded.model END,
            reasoning_effort=CASE
                WHEN excluded.reasoning_effort = '' THEN prompts.reasoning_effort
                ELSE excluded.reasoning_effort
            END,
            service_tier=CASE
                WHEN excluded.service_tier = '' THEN prompts.service_tier
                ELSE excluded.service_tier
            END,
            input_tokens=excluded.input_tokens,
            cached_input_tokens=excluded.cached_input_tokens,
            cache_write_input_tokens=excluded.cache_write_input_tokens,
            output_tokens=excluded.output_tokens,
            reasoning_output_tokens=excluded.reasoning_output_tokens,
            total_tokens=excluded.total_tokens,
            context_window=excluded.context_window
    """
    connection.executemany(statement, prompts)


def sync_state_auxiliary(connection: sqlite3.Connection, state_db: Path, now_ms: int) -> dict[str, int]:
    stats = {"spawn_edges": 0, "dynamic_tools": 0}
    with readonly_connection(state_db) as source:
        tables = {
            str(row["name"])
            for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "thread_spawn_edges" in tables:
            edges = source.execute("SELECT * FROM thread_spawn_edges").fetchall()
            connection.execute("DELETE FROM spawn_edges")
            for edge in edges:
                raw = row_dict(edge)
                connection.execute(
                    """
                    INSERT INTO spawn_edges(
                        parent_thread_id, child_thread_id, status, raw_json, collected_at_ms
                    ) VALUES(?, ?, ?, ?, ?)
                    """,
                    (
                        str(raw.get("parent_thread_id") or ""),
                        str(raw.get("child_thread_id") or ""),
                        str(raw.get("status") or ""),
                        json_text(raw),
                        now_ms,
                    ),
                )
            stats["spawn_edges"] = len(edges)
        if "thread_dynamic_tools" in tables:
            dynamic_tools = source.execute("SELECT * FROM thread_dynamic_tools").fetchall()
            connection.execute("DELETE FROM dynamic_tools")
            for dynamic_tool in dynamic_tools:
                raw = row_dict(dynamic_tool)
                connection.execute(
                    """
                    INSERT INTO dynamic_tools(
                        thread_id, position, name, description, input_schema,
                        defer_loading, namespace, raw_json, collected_at_ms
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(raw.get("thread_id") or ""),
                        int(raw.get("position") or 0),
                        str(raw.get("name") or ""),
                        str(raw.get("description") or ""),
                        str(raw.get("input_schema") or ""),
                        int(raw.get("defer_loading") or 0),
                        raw.get("namespace"),
                        json_text(raw),
                        now_ms,
                    ),
                )
            stats["dynamic_tools"] = len(dynamic_tools)
    return stats


def upsert_rollout_archive(
    connection: sqlite3.Connection,
    archive: dict[str, Any],
    now_ms: int,
) -> None:
    connection.executemany(
        """
        INSERT INTO rollout_events(
            event_id, thread_id, source_line, timestamp_ms, record_type,
            event_type, role, tool_name, turn_id, raw_json, raw_bytes,
            first_seen_ms, last_seen_ms
        ) VALUES(
            :event_id, :thread_id, :source_line, :timestamp_ms, :record_type,
            :event_type, :role, :tool_name, :turn_id, :raw_json, :raw_bytes,
            :first_seen_ms, :last_seen_ms
        )
        ON CONFLICT(event_id) DO UPDATE SET
            source_line=excluded.source_line,
            turn_id=excluded.turn_id,
            last_seen_ms=excluded.last_seen_ms
        """,
        [
            {**event, "first_seen_ms": now_ms, "last_seen_ms": now_ms}
            for event in archive["events"]
        ],
    )
    connection.executemany(
        """
        INSERT INTO message_events(
            event_id, thread_id, turn_id, timestamp_ms, role, message_kind,
            phase, text_preview, text_characters
        ) VALUES(
            :event_id, :thread_id, :turn_id, :timestamp_ms, :role, :message_kind,
            :phase, :text_preview, :text_characters
        )
        ON CONFLICT(event_id) DO UPDATE SET
            turn_id=excluded.turn_id,
            role=excluded.role,
            message_kind=excluded.message_kind,
            phase=excluded.phase,
            text_preview=excluded.text_preview,
            text_characters=excluded.text_characters
        """,
        archive["messages"],
    )
    connection.executemany(
        """
        INSERT INTO tool_events(
            event_id, thread_id, turn_id, timestamp_ms, record_type,
            tool_name, call_id, status
        ) VALUES(
            :event_id, :thread_id, :turn_id, :timestamp_ms, :record_type,
            :tool_name, :call_id, :status
        )
        ON CONFLICT(event_id) DO UPDATE SET
            turn_id=excluded.turn_id,
            tool_name=excluded.tool_name,
            call_id=excluded.call_id,
            status=excluded.status
        """,
        archive["tools"],
    )
    connection.executemany(
        """
        INSERT INTO token_checkpoints(
            event_id, thread_id, turn_id, timestamp_ms,
            input_tokens, cached_input_tokens, cache_write_input_tokens,
            output_tokens, reasoning_output_tokens, total_tokens,
            last_input_tokens, last_cached_input_tokens,
            last_cache_write_input_tokens, last_output_tokens,
            last_reasoning_output_tokens, last_total_tokens,
            context_window, rate_limits_json
        ) VALUES(
            :event_id, :thread_id, :turn_id, :timestamp_ms,
            :input_tokens, :cached_input_tokens, :cache_write_input_tokens,
            :output_tokens, :reasoning_output_tokens, :total_tokens,
            :last_input_tokens, :last_cached_input_tokens,
            :last_cache_write_input_tokens, :last_output_tokens,
            :last_reasoning_output_tokens, :last_total_tokens,
            :context_window, :rate_limits_json
        )
        ON CONFLICT(event_id) DO UPDATE SET
            turn_id=excluded.turn_id,
            input_tokens=excluded.input_tokens,
            cached_input_tokens=excluded.cached_input_tokens,
            cache_write_input_tokens=excluded.cache_write_input_tokens,
            output_tokens=excluded.output_tokens,
            reasoning_output_tokens=excluded.reasoning_output_tokens,
            total_tokens=excluded.total_tokens,
            last_input_tokens=excluded.last_input_tokens,
            last_cached_input_tokens=excluded.last_cached_input_tokens,
            last_cache_write_input_tokens=excluded.last_cache_write_input_tokens,
            last_output_tokens=excluded.last_output_tokens,
            last_reasoning_output_tokens=excluded.last_reasoning_output_tokens,
            last_total_tokens=excluded.last_total_tokens,
            context_window=excluded.context_window,
            rate_limits_json=excluded.rate_limits_json
        """,
        archive["checkpoints"],
    )


def claude_transcript_paths(claude_home: Path, limit: int) -> list[Path]:
    projects = claude_home.expanduser() / "projects"
    if not projects.is_dir():
        return []
    candidates = set(projects.glob("*/*.jsonl"))
    candidates.update(projects.glob("*/*/subagents/*.jsonl"))
    files: list[tuple[int, Path]] = []
    for path in candidates:
        try:
            if path.is_file():
                files.append((path.stat().st_mtime_ns, path))
        except OSError:
            continue
    return [
        path
        for _, path in sorted(files, key=lambda item: item[0], reverse=True)[:limit]
    ]


def cursor_transcript_paths(cursor_home: Path, limit: int) -> list[Path]:
    projects = cursor_home.expanduser() / "projects"
    if not projects.is_dir():
        return []
    candidates = set(projects.glob("*/agent-transcripts/*/*.jsonl"))
    candidates.update(projects.glob("*/agent-transcripts/*/subagents/*.jsonl"))
    # A conversation can move from empty-window to a concrete project. Prefer
    # one source per provider session ID so the same transcript is not imported
    # twice under a shared logical chat. Main chats outrank colliding subagents;
    # within that class the newest/largest copy wins, with a concrete project
    # used only as a final tie-breaker.
    by_session: dict[str, tuple[tuple[int, int, int, int], Path]] = {}
    for path in candidates:
        try:
            if not path.is_file():
                continue
            path_stat = path.stat()
        except OSError:
            continue
        score = (
            int("subagents" not in path.parts),
            path_stat.st_mtime_ns,
            path_stat.st_size,
            int("empty-window" not in path.parts),
        )
        existing = by_session.get(path.stem)
        if existing and score <= existing[0]:
            continue
        by_session[path.stem] = (score, path)
    ranked = sorted(
        by_session.values(),
        key=lambda item: item[0][1],
        reverse=True,
    )
    return [path for _, path in ranked[:limit]]


def update_chat_usage(
    connection: sqlite3.Connection,
    thread_id: str,
    cumulative: dict[str, int],
    usage_available: int,
) -> None:
    connection.execute(
        """
        UPDATE chats SET
            tokens_used=?, input_tokens=?, cached_input_tokens=?,
            cache_write_input_tokens=?, output_tokens=?,
            reasoning_output_tokens=?, usage_available=?
        WHERE thread_id=?
        """,
        (
            int(cumulative["total_tokens"]),
            int(cumulative["input_tokens"]),
            int(cumulative["cached_input_tokens"]),
            int(cumulative["cache_write_input_tokens"]),
            int(cumulative["output_tokens"]),
            int(cumulative["reasoning_output_tokens"]),
            int(usage_available),
            thread_id,
        ),
    )


def import_external_archive(
    connection: sqlite3.Connection,
    row: dict[str, Any],
    archive: dict[str, Any],
    path: Path,
    file_stat: os.stat_result,
    now_ms: int,
    stats: dict[str, int],
    dirty_turn_ids: set[str],
) -> None:
    upsert_chat(connection, row, now_ms, path)
    thread_id = str(row["id"])
    # External transcript files are reparsed in full whenever their size or
    # mtime changes. Replace only their normalized projections atomically so
    # superseded provider rows cannot remain current, while raw provider events
    # keep their original first_seen history in the append-only archive.
    connection.execute("DELETE FROM prompts WHERE thread_id=?", (thread_id,))
    connection.execute("DELETE FROM message_events WHERE thread_id=?", (thread_id,))
    connection.execute("DELETE FROM tool_events WHERE thread_id=?", (thread_id,))
    connection.execute("DELETE FROM token_checkpoints WHERE thread_id=?", (thread_id,))
    connection.execute(
        "DELETE FROM rollout_events WHERE thread_id=? "
        "AND record_type IN ('usage_iteration', 'tool_content_item')",
        (thread_id,),
    )
    prompts = archive["prompts"]
    upsert_prompts(connection, prompts)
    upsert_rollout_archive(connection, archive, now_ms)
    update_chat_usage(
        connection,
        thread_id,
        archive["cumulative"],
        int(row.get("usage_available", 1)),
    )
    dirty_turn_ids.update(str(prompt["turn_id"]) for prompt in prompts)
    connection.execute(
        """
        INSERT INTO rollout_imports(
            thread_id, rollout_path, rollout_size, rollout_mtime_ns,
            event_count, parse_error_count, imported_at_ms
        ) VALUES(?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(row["id"]),
            str(path),
            file_stat.st_size,
            file_stat.st_mtime_ns,
            len(archive["events"]),
            int(archive["parse_errors"]),
            now_ms,
        ),
    )
    stats["chats"] += 1
    stats["prompts"] += len(prompts)
    stats["events"] += len(archive["events"])
    stats["messages"] += len(archive["messages"])
    stats["tool_events"] += len(archive["tools"])
    stats["token_checkpoints"] += len(archive["checkpoints"])
    stats["parse_errors"] += int(archive["parse_errors"])
    provider_key = f"{row['provider']}_chats"
    stats[provider_key] = stats.get(provider_key, 0) + 1
    if not int(row.get("usage_available", 1)):
        stats["usage_unavailable_chats"] += 1


def sync_external(
    connection: sqlite3.Connection,
    claude_home: Path,
    cursor_home: Path,
    limit: int,
) -> dict[str, int]:
    now_ms = int(time.time() * 1000)
    pricing_changed = install_pricing_catalog(connection)
    missing_current_costs = connection.execute(
        """
        SELECT EXISTS(
            SELECT 1 FROM prompts p
            WHERE NOT EXISTS(
                SELECT 1 FROM prompt_costs pc
                WHERE pc.turn_id=p.turn_id AND pc.pricing_version=?
            )
        )
        """,
        (PRICING_VERSION,),
    ).fetchone()[0]
    refresh_all_costs = pricing_changed or bool(missing_current_costs)
    dirty_turn_ids: set[str] = set()
    stats = {
        "chats": 0,
        "claude_chats": 0,
        "cursor_chats": 0,
        "usage_unavailable_chats": 0,
        "rollouts_parsed": 0,
        "prompts": 0,
        "events": 0,
        "messages": 0,
        "tool_events": 0,
        "token_checkpoints": 0,
        "parse_errors": 0,
        "source_errors": 0,
        "spawn_edges": 0,
        "dynamic_tools": 0,
        "costs_priced": 0,
        "costs_unpriced": 0,
    }

    savepoint_sequence = 0

    def process_path(
        provider: str,
        path: Path,
        parse_sessions: Any,
    ) -> None:
        nonlocal savepoint_sequence
        savepoint_sequence += 1
        savepoint = f"external_file_{savepoint_sequence}"
        stats_before = dict(stats)
        dirty_before = set(dirty_turn_ids)
        savepoint_started = False
        try:
            connection.execute(f"SAVEPOINT {savepoint}")
            savepoint_started = True
            file_stat = path.stat()
            key = source_state_key(provider, path)
            source_changed = False
            if provider == "cursor":
                current = connection.execute(
                    "SELECT rollout_path FROM chats WHERE thread_id=?",
                    (f"cursor:{path.stem}",),
                ).fetchone()
                source_changed = current is None or (
                    Path(str(current["rollout_path"])).resolve() != path.resolve()
                )
            if not source_changed and source_is_unchanged(connection, key, file_stat):
                connection.execute(f"RELEASE {savepoint}")
                return
            for row, archive in parse_sessions():
                import_external_archive(
                    connection,
                    row,
                    archive,
                    path,
                    file_stat,
                    now_ms,
                    stats,
                    dirty_turn_ids,
                )
            record_source_state(connection, key, file_stat, now_ms)
            stats["rollouts_parsed"] += 1
            connection.execute(f"RELEASE {savepoint}")
        except Exception:
            if savepoint_started:
                try:
                    connection.execute(f"ROLLBACK TO {savepoint}")
                    connection.execute(f"RELEASE {savepoint}")
                except sqlite3.Error:
                    raise
            stats.clear()
            stats.update(stats_before)
            dirty_turn_ids.clear()
            dirty_turn_ids.update(dirty_before)
            stats["source_errors"] += 1

    try:
        claude_paths = claude_transcript_paths(claude_home, limit)
    except Exception:
        claude_paths = []
        stats["source_errors"] += 1
    explicit_claude_sessions = {
        (
            f"{path.parent.parent.name}:subagent:{path.stem}"
            if "subagents" in path.parts
            else path.stem
        )
        for path in claude_paths
    }
    for path in claude_paths:
        process_path(
            "claude",
            path,
            lambda path=path: parse_claude_file(path, explicit_claude_sessions),
        )

    try:
        cursor_paths = cursor_transcript_paths(cursor_home, limit)
    except Exception:
        cursor_paths = []
        stats["source_errors"] += 1
    for path in cursor_paths:
        process_path(
            "cursor",
            path,
            lambda path=path: [parse_cursor_file(path)],
        )

    stats.update(
        refresh_prompt_costs(
            connection,
            now_ms,
            None if refresh_all_costs else dirty_turn_ids,
        )
    )
    connection.execute(
        "INSERT INTO metadata(key, value) VALUES('last_sync_ms', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(now_ms),),
    )
    connection.commit()
    return stats


def merge_stats(*collections: dict[str, int]) -> dict[str, int]:
    merged: dict[str, int] = {}
    for collection in collections:
        for key, value in collection.items():
            merged[key] = merged.get(key, 0) + int(value)
    return merged


def sync(
    connection: sqlite3.Connection,
    state_db: Path,
    limit: int,
) -> dict[str, int]:
    now_ms = int(time.time() * 1000)
    pricing_changed = install_pricing_catalog(connection)
    missing_current_costs = connection.execute(
        """
        SELECT EXISTS(
            SELECT 1 FROM prompts p
            WHERE NOT EXISTS(
                SELECT 1 FROM prompt_costs pc
                WHERE pc.turn_id=p.turn_id AND pc.pricing_version=?
            )
        )
        """,
        (PRICING_VERSION,),
    ).fetchone()[0]
    refresh_all_costs = pricing_changed or bool(missing_current_costs)
    dirty_turn_ids: set[str] = set()
    stats = {
        "chats": 0,
        "rollouts_parsed": 0,
        "prompts": 0,
        "events": 0,
        "messages": 0,
        "tool_events": 0,
        "token_checkpoints": 0,
        "parse_errors": 0,
        "spawn_edges": 0,
        "dynamic_tools": 0,
        "costs_priced": 0,
        "costs_unpriced": 0,
    }
    for row in thread_rows(state_db, limit):
        upsert_chat(connection, row, now_ms, state_db)
        stats["chats"] += 1
        rollout_text = str(row["rollout_path"] or "")
        if not rollout_text:
            continue
        rollout = Path(rollout_text).expanduser()
        if not rollout.is_file():
            continue
        file_stat = rollout.stat()
        source = connection.execute(
            "SELECT rollout_size, rollout_mtime_ns FROM source_state WHERE thread_id = ?",
            (str(row["id"]),),
        ).fetchone()
        unchanged = (
            source
            and int(source["rollout_size"]) == file_stat.st_size
            and int(source["rollout_mtime_ns"]) == file_stat.st_mtime_ns
        )
        if unchanged:
            continue
        archive = parse_rollout(rollout, str(row["id"]))
        prompts = archive["prompts"]
        dirty_turn_ids.update(str(prompt["turn_id"]) for prompt in prompts)
        cumulative = archive["cumulative"]
        upsert_prompts(connection, prompts)
        upsert_rollout_archive(connection, archive, now_ms)
        connection.execute(
            """
            UPDATE chats SET
                input_tokens=?, cached_input_tokens=?, cache_write_input_tokens=?,
                output_tokens=?, reasoning_output_tokens=?
            WHERE thread_id=?
            """,
            (
                cumulative["input_tokens"],
                cumulative["cached_input_tokens"],
                cumulative["cache_write_input_tokens"],
                cumulative["output_tokens"],
                cumulative["reasoning_output_tokens"],
                str(row["id"]),
            ),
        )
        connection.execute(
            """
            INSERT INTO source_state(thread_id, rollout_size, rollout_mtime_ns, parsed_at_ms)
            VALUES(?, ?, ?, ?)
            ON CONFLICT(thread_id) DO UPDATE SET
                rollout_size=excluded.rollout_size,
                rollout_mtime_ns=excluded.rollout_mtime_ns,
                parsed_at_ms=excluded.parsed_at_ms
            """,
            (str(row["id"]), file_stat.st_size, file_stat.st_mtime_ns, now_ms),
        )
        connection.execute(
            """
            INSERT INTO rollout_imports(
                thread_id, rollout_path, rollout_size, rollout_mtime_ns,
                event_count, parse_error_count, imported_at_ms
            ) VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(row["id"]),
                str(rollout),
                file_stat.st_size,
                file_stat.st_mtime_ns,
                len(archive["events"]),
                int(archive["parse_errors"]),
                now_ms,
            ),
        )
        stats["rollouts_parsed"] += 1
        stats["prompts"] += len(prompts)
        stats["events"] += len(archive["events"])
        stats["messages"] += len(archive["messages"])
        stats["tool_events"] += len(archive["tools"])
        stats["token_checkpoints"] += len(archive["checkpoints"])
        stats["parse_errors"] += int(archive["parse_errors"])

    stats.update(sync_state_auxiliary(connection, state_db, now_ms))
    stats.update(
        refresh_prompt_costs(
            connection,
            now_ms,
            None if refresh_all_costs else dirty_turn_ids,
        )
    )

    connection.execute(
        "INSERT INTO metadata(key, value) VALUES('last_sync_ms', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(now_ms),),
    )
    connection.commit()
    return stats


def record_hook_prompt(connection: sqlite3.Connection, payload: dict[str, Any]) -> None:
    if payload.get("hook_event_name") != "UserPromptSubmit":
        return
    thread_id = str(payload.get("session_id") or "")
    turn_id = str(payload.get("turn_id") or "")
    prompt = payload.get("prompt")
    if not thread_id or not turn_id or not isinstance(prompt, str):
        return
    now_ms = int(time.time() * 1000)
    existing_chat = connection.execute(
        "SELECT 1 FROM chats WHERE thread_id=?", (thread_id,)
    ).fetchone()
    if not existing_chat:
        connection.execute(
            """
            INSERT INTO chats(
                thread_id, provider, title, cwd, surface, source_kind, model,
                rollout_path, created_at_ms, updated_at_ms, tokens_used,
                usage_available, archived, last_seen_ms
            ) VALUES(?, 'codex', ?, ?, ?, 'user', ?, ?, ?, ?, 0, 1, 0, ?)
            """,
            (
                thread_id,
                clean_preview(prompt, 80) or "Untitled Codex task",
                str(payload.get("cwd") or ""),
                "hook",
                str(payload.get("model") or ""),
                str(payload.get("transcript_path") or ""),
                now_ms,
                now_ms,
                now_ms,
            ),
        )
    usage = empty_usage()
    upsert_prompts(
        connection,
        [
            {
                "turn_id": turn_id,
                "thread_id": thread_id,
                "usage_available": 1,
                "timestamp_source": "provider",
                "submitted_at_ms": now_ms,
                "updated_at_ms": now_ms,
                "prompt_preview": clean_preview(prompt),
                "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                "prompt_characters": len(prompt),
                "prompt_full": prompt,
                "turn_context_json": "{}",
                "model": str(payload.get("model") or ""),
                "reasoning_effort": str(payload.get("reasoning_effort") or payload.get("effort") or ""),
                "service_tier": str(payload.get("service_tier") or ""),
                **usage,
                "context_window": 0,
            }
        ],
    )
    install_pricing_catalog(connection)
    refresh_prompt_costs(connection, now_ms, {turn_id})
    connection.commit()


def is_database_busy(error: sqlite3.OperationalError) -> bool:
    error_code = getattr(error, "sqlite_errorcode", None)
    busy_codes = {
        getattr(sqlite3, "SQLITE_BUSY", 5),
        getattr(sqlite3, "SQLITE_LOCKED", 6),
    }
    if isinstance(error_code, int) and error_code & 0xFF in busy_codes:
        return True
    message = str(error).lower()
    return "database" in message and "locked" in message


def run_hook(output_db: Path, payload: dict[str, Any]) -> int:
    if payload.get("hook_event_name") != "UserPromptSubmit":
        return 0
    try:
        with open_output(output_db, timeout_seconds=0.25) as connection:
            record_hook_prompt(connection, payload)
    except sqlite3.OperationalError as error:
        if is_database_busy(error):
            return 0
        raise
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Collect local Codex, Claude Code, and Cursor usage"
    )
    parser.add_argument("--codex-home", type=Path, default=default_codex_home())
    parser.add_argument("--claude-home", type=Path, default=default_claude_home())
    parser.add_argument("--cursor-home", type=Path, default=default_cursor_home())
    parser.add_argument("--state-db", type=Path)
    parser.add_argument("--db", type=Path, default=default_output_db())
    parser.add_argument("--limit", type=int, default=5000)
    parser.add_argument("--hook", action="store_true", help="Read a Codex hook payload from stdin")
    parser.add_argument("--json", action="store_true", help="Print collection statistics")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    try:
        if args.hook:
            raw = sys.stdin.read()
            hook_payload = json.loads(raw) if raw.strip() else {}
            return run_hook(args.db, hook_payload)
        state_db: Path | None = None
        try:
            state_db = choose_state_db(args.codex_home, args.state_db)
        except FileNotFoundError:
            if args.state_db is not None:
                raise
        with open_output(args.db) as connection:
            limit = max(1, args.limit)
            codex_stats: dict[str, int] = {}
            if state_db:
                try:
                    codex_stats = sync(connection, state_db, limit)
                except Exception as error:
                    connection.rollback()
                    codex_stats = {"source_errors": 1}
                    print(
                        "Codex Token Monitor collector: Codex sync skipped "
                        f"({type(error).__name__}); continuing with other providers.",
                        file=sys.stderr,
                    )
            external_stats = sync_external(
                connection,
                args.claude_home,
                args.cursor_home,
                limit,
            )
            stats = merge_stats(codex_stats, external_stats)
        if args.json:
            print(
                json.dumps(
                    {
                        "state_db": str(state_db) if state_db else None,
                        "claude_home": str(args.claude_home),
                        "cursor_home": str(args.cursor_home),
                        "output_db": str(args.db),
                        **stats,
                    }
                )
            )
        return 0
    except Exception as error:  # Hooks must fail closed without printing invalid JSON to stdout.
        print(f"Codex Token Monitor collector: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
