#!/usr/bin/env python3
"""Archive all locally available Codex chat data in an extensible SQLite DB.

Codex-owned databases and JSONL files are always opened read-only. The archive
keeps both normalized metrics and every original JSONL record so future widget
versions can derive new views without having to re-read old source files.
"""

from __future__ import annotations

import argparse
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
from typing import Any, Iterable


APP_SUPPORT_NAME = "Codex Token Monitor"
SCHEMA_VERSION = 4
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


def default_output_db() -> Path:
    return (
        Path.home()
        / "Library"
        / "Application Support"
        / APP_SUPPORT_NAME
        / "usage.sqlite3"
    )


def readonly_connection(path: Path) -> sqlite3.Connection:
    uri = f"file:{path.resolve()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=2.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA busy_timeout = 2000")
    return connection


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


def open_output(path: Path, timeout_seconds: float = 5.0) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    connection = sqlite3.connect(path, timeout=timeout_seconds)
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
    return connection


def ensure_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chats (
            thread_id TEXT PRIMARY KEY,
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
            archived INTEGER NOT NULL DEFAULT 0,
            last_seen_ms INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS chats_recent_idx
        ON chats(archived, updated_at_ms DESC);

        CREATE TABLE IF NOT EXISTS prompts (
            turn_id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL REFERENCES chats(thread_id) ON DELETE CASCADE,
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
        SELECT p.*, COALESCE(NULLIF(p.model, ''), c.model) AS effective_model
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
        raw_model = str(prompt["effective_model"] or "")
        raw_tier = str(prompt["service_tier"] or "")
        model = canonical_pricing_model(raw_model)
        service_tier = canonical_service_tier(raw_tier)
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
        if int(prompt["total_tokens"]) == 0:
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
    title = str(row["title"] or "").strip() or "Untitled Codex task"
    connection.execute(
        """
        INSERT INTO chats(
            thread_id, title, cwd, surface, source_kind, model, rollout_path,
            created_at_ms, updated_at_ms, tokens_used, archived, last_seen_ms
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(thread_id) DO UPDATE SET
            title=excluded.title,
            cwd=excluded.cwd,
            surface=excluded.surface,
            source_kind=excluded.source_kind,
            model=excluded.model,
            rollout_path=excluded.rollout_path,
            created_at_ms=excluded.created_at_ms,
            updated_at_ms=excluded.updated_at_ms,
            tokens_used=excluded.tokens_used,
            archived=excluded.archived,
            last_seen_ms=excluded.last_seen_ms
        """,
        (
            str(row["id"]),
            title,
            str(row["cwd"] or ""),
            str(row["surface"] or ""),
            str(row["source_kind"] or "user"),
            str(row["model"] or ""),
            str(row["rollout_path"] or ""),
            int(row["created_at_ms"] or 0),
            int(row["updated_at_ms"] or 0),
            int(row["tokens_used"] or 0),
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
            turn_id, thread_id, submitted_at_ms, updated_at_ms,
            prompt_preview, prompt_sha256, prompt_characters, prompt_full,
            turn_context_json, model, reasoning_effort, service_tier,
            input_tokens, cached_input_tokens, cache_write_input_tokens,
            output_tokens, reasoning_output_tokens, total_tokens, context_window
        ) VALUES(
            :turn_id, :thread_id, :submitted_at_ms, :updated_at_ms,
            :prompt_preview, :prompt_sha256, :prompt_characters, :prompt_full,
            :turn_context_json, :model, :reasoning_effort, :service_tier,
            :input_tokens, :cached_input_tokens, :cache_write_input_tokens,
            :output_tokens, :reasoning_output_tokens, :total_tokens, :context_window
        )
        ON CONFLICT(turn_id) DO UPDATE SET
            thread_id=excluded.thread_id,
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
                thread_id, title, cwd, surface, source_kind, model, rollout_path,
                created_at_ms, updated_at_ms, tokens_used, archived, last_seen_ms
            ) VALUES(?, ?, ?, ?, 'user', ?, ?, ?, ?, 0, 0, ?)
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
    parser = argparse.ArgumentParser(description="Collect local Codex token usage")
    parser.add_argument("--codex-home", type=Path, default=default_codex_home())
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
        state_db = choose_state_db(args.codex_home, args.state_db)
        with open_output(args.db) as connection:
            stats = sync(connection, state_db, max(1, args.limit))
        if args.json:
            print(json.dumps({"state_db": str(state_db), "output_db": str(args.db), **stats}))
        return 0
    except Exception as error:  # Hooks must fail closed without printing invalid JSON to stdout.
        print(f"Codex Token Monitor collector: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
