# Codex Token Monitor

> This project was lovingly conceived by [kappu72@gmail.com](mailto:kappu72@gmail.com) and built by Codex.

A local SQLite archive of Codex, Claude Code, and Cursor chats with a macOS menu
bar widget. The widget shows the five most recent active chats and per-prompt
details, always distinguishing the provider and the availability of telemetry.
When a transcript exposes reliable counters, the app shows measured token usage;
when it does not, the app shows `N/D` instead of inventing an estimate. For
Codex, it also calculates the verifiable OpenAI API cost of each model call.

## How it works

- Reads Codex (`~/.codex/state_5.sqlite` and rollout JSONL) **in read-only mode**
  and preserves metadata, main chats, subagents, events, and token checkpoints.
- Reads Claude Code from `~/.claude/projects/*/*.jsonl` and subagent transcripts.
  It deduplicates partial rows by response ID, attributes calls to prompts through
  the `uuid`/`parentUuid` hierarchy, and imports exact token counters, including
  cache reads, cache writes, and fallback iterations.
- Reads Cursor from `~/.cursor/projects/*/agent-transcripts/*/*.jsonl` and
  archives `<user_query>` messages, responses, and tools. The count includes
  prompts preserved in historical transcript branches, not only the active
  branch. Current transcripts do not expose reliable token counters, model, or
  timestamps, so the monitor shows token usage and cost as `N/D` instead of
  estimating them. Billing details remain available in the
  [Cursor dashboard](https://docs.cursor.com/account/pricing).
- Archives every imported source record in `rollout_events.raw_json` and builds
  normalized projections for messages, tools, prompts, and checkpoints.
- Normalizes messages, tools, token checkpoints, full prompts, dynamic tools,
  and parent/child relationships into indexed tables.
- Detects parent history replicated at the beginning of Codex subagent and fork
  rollouts. It keeps that history in the raw archive without projecting it again
  as child prompts, messages, tools, or usage.
- Identifies semantically identical checkpoints found in different rollouts and
  uses only one for token and cost totals; copies remain traceable for auditing.
- Calculates a prompt's usage as the difference between cumulative checkpoints.
- For Codex, reconciles every model call with `last_token_usage` and calculates
  its USD cost using the versioned OpenAI price list. Uncached input, cache reads,
  cache writes, and output remain separate line items; reasoning tokens, already
  included in output, are not charged twice.
- Applies the long-context surcharge to each individual call above 272,000 input
  tokens and preserves every calculation row with its rate and context class.
- Uses integer arithmetic in pico-dollars (`1 USD = 10^12 pico-USD`), so no
  rounding occurs during calculation or aggregation. The UI preserves up to
  twelve decimal places, matching the database's pico-USD precision.
- If a model, speed, price, or telemetry cannot be reconciled, records `N/D`
  without assuming a value. A chat total is marked `Parziale` when only part of
  its usage or cost is rigorously available.
- Writes exclusively to its own local database without modifying any provider:
  `~/Library/Application Support/Codex Token Monitor/usage.sqlite3`.
- Preserves the history of different versions of a thread's metadata.
- Protects the directory with `0700` permissions and the database/WAL with
  `0600`.

Local transcript formats are not stable public APIs. The collector therefore
isolates compatibility logic in a single file, applies schema guards, and keeps
the widget on the app's stable SQLite schema. The current schema version is `5`.

## Archived data

- `chats`: compact widget index with provider and token-availability metadata.
- `prompts`: full prompt, turn context, model, reasoning effort, service tier,
  timestamp source, and derived usage when available.
- `rollout_events`: complete copy of every imported JSONL record, with common
  indexes and replicated-parent markers where applicable.
- `message_events`, `tool_events`, `token_checkpoints`: normalized projections
  that reference the complete raw record; checkpoints preserve fingerprints and
  canonical cross-file references.
- `thread_snapshots`, `thread_state_history`: current and historical metadata
  from the Codex database.
- `spawn_edges`, `dynamic_tools`: agent hierarchy and dynamic tools.
- `pricing_rates`: versioned snapshot of the official price list in USD per
  million tokens, with source URL and acquisition date.
- `prompt_costs`: rigorous per-prompt calculation result and integer costs in
  pico-dollars, including the reason when a cost is `N/D`.
- `cost_line_items`: one verifiable row for every model call, with tokens,
  short/long context class, applied rates, and per-component costs.
- `rollout_imports`, `source_state`: incremental import audit and state.

The database can contain full prompts, responses, tool outputs, and local paths.
It may therefore include confidential data or secrets that appeared in chats:
do not sync it to the cloud, attach it to tickets, or include it in unencrypted
backups.

## Prerequisites

Codex Token Monitor builds and runs entirely locally. Before installing it, you
need:

- **macOS 14 Sonoma or later**. The app does not support Windows or Linux.
- **At least one provider already used locally**:
  - Codex, with `~/.codex/state_5.sqlite` or
    `~/.codex/sqlite/state_5.sqlite`;
  - Claude Code, with transcripts under `~/.claude/projects/`;
  - Cursor, with transcripts under `~/.cursor/projects/`.
- **Xcode Command Line Tools**, which provide the Swift compiler, macOS SDKs,
  and the Python 3 interpreter used by the collector. To install them:

  ```bash
  xcode-select --install
  ```

  If macOS reports that they are already installed, no further action is
  required. You can check the environment with:

  ```bash
  xcode-select -p
  swift --version
  /usr/bin/python3 --version
  ```

You do not need API keys, Homebrew, a SQL server, or separately downloaded
dependencies. When run manually, the collector respects `CODEX_HOME`,
`CLAUDE_CONFIG_DIR`, and `CURSOR_HOME`; the installed LaunchAgent uses the
standard paths for the macOS account.

> **Privacy:** the local database archives full prompts, responses, and tool
> outputs. Install it only on a Mac and user account you trust, and do not sync
> the database to unencrypted cloud services.

## Quick installation

Open Terminal and clone the repository:

```bash
git clone https://github.com/mea-world/codex-token-monitor.git
cd codex-token-monitor
```

Then run the installer:

```bash
./install-local.sh
```

You do not need to run the script with `sudo`. The installer builds and signs
the app directly on your Mac, then:

1. installs the widget at `~/Applications/Codex Token Monitor.app`;
2. installs the collector at
   `~/Library/Application Support/Codex Token Monitor/collector.py`;
3. creates a LaunchAgent that refreshes data every 30 seconds;
4. when Codex is present, adds the global `UserPromptSubmit`, `Stop`, and
   `SessionEnd` hooks to `~/.codex/hooks.json` without removing existing hooks;
5. creates a `hooks.json.backup-<date>` copy when the Codex hooks file already
   exists;
6. opens the app, which appears as a meter in the menu bar.

The database is created during the first refresh at:

```text
~/Library/Application Support/Codex Token Monitor/usage.sqlite3
```

The first indexing pass may take longer when many local tasks already exist.
Claude Code and Cursor are refreshed by the periodic scan and do not require
hooks or configuration changes. Database size grows with the number and size of
the transcripts retained by the providers.

### Authorizing Codex hooks (only when Codex is installed)

The hooks added by the installer do not run until they have been reviewed and
authorized. After installation:

1. open Codex;
2. follow the hook review notification or, in the Codex CLI, run `/hooks`;
3. verify that all three hooks run the collector installed at
   `~/Library/Application Support/Codex Token Monitor/collector.py`;
4. authorize the hooks if the definition matches.

Codex binds authorization to the exact hook definition, so it may request a new
review after an update. If you do not authorize the hooks, the monitor still
works through periodic scanning, but updates can be less immediate.

For more information about reviewing and trusting hooks, see the
[official Codex documentation](https://learn.chatgpt.com/docs/hooks.md).

### Verifying the installation

The widget should appear in the menu bar. From Terminal, you can also verify the
app, LaunchAgent, and database with:

```bash
test -d "$HOME/Applications/Codex Token Monitor.app" && echo "App installed"
launchctl print "gui/$(id -u)/com.kappu.codex-token-monitor.collector"
ls -lh "$HOME/Library/Application Support/Codex Token Monitor/usage.sqlite3"
```

The widget shows the five most recent local chats with a provider badge for
each one. `N/D` means that the local transcript does not contain a rigorous
measurement; `Parziale` means that only part of the total can be measured or
priced. Cursor message times are also `N/D` because its JSONL preserves order
without exposing a reliable timestamp.

## Building and testing without installation

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s Tests -v
./build-app.sh
```

The built app is located at `dist/Codex Token Monitor.app`. When launched, its
embedded collector automatically indexes local chats every 12 seconds.

## Useful queries

Five most recent chats:

```sql
SELECT provider, title, updated_at_ms, model, tokens_used, usage_available
FROM chats
WHERE archived = 0 AND source_kind = 'user'
ORDER BY updated_at_ms DESC
LIMIT 5;
```

Prompts from a chat:

```sql
SELECT prompt_preview, model, reasoning_effort, service_tier,
       usage_available, timestamp_source,
       input_tokens, cached_input_tokens,
       output_tokens, reasoning_output_tokens, total_tokens
FROM prompts
WHERE thread_id = ?
ORDER BY submitted_at_ms DESC;
```

API token cost per prompt:

```sql
SELECT p.prompt_preview, pc.model, pc.service_tier, pc.status,
       pc.status_detail, pc.request_count,
       pc.total_cost_picusd,
       printf('$%.12f', pc.total_cost_picusd / 1000000000000.0) AS cost_usd
FROM prompts p
JOIN prompt_costs pc ON pc.turn_id = p.turn_id
WHERE p.thread_id = ?
  AND pc.pricing_version = (
      SELECT value FROM metadata WHERE key = 'pricing_version'
  )
ORDER BY p.submitted_at_ms DESC;
```

Original events from a turn:

```sql
SELECT timestamp_ms, record_type, event_type, role, tool_name, raw_json
FROM rollout_events
WHERE thread_id = ? AND turn_id = ?
ORDER BY timestamp_ms, source_line;
```

## Cost scope

- For Codex, the displayed value is the exact token cost according to the
  recorded OpenAI API price list, not an estimate. It is not equivalent to
  ChatGPT or Codex workspace credit usage, which local transcripts do not
  expose.
- Claude Code token counters are imported from the transcript, but cost remains
  `N/D`: a rigorous calculation needs the model/iteration rate, cache duration,
  and other dimensions that the monitor must not assume. The reasoning-token
  breakdown is also `N/D` when Claude does not expose it separately from output.
- Current Cursor transcripts do not contain reliable billable counters, so
  token usage and cost remain `N/D`. The monitor does not treat context-window
  occupancy as cumulative consumption.
- Per-call costs for tools such as web search, containers, or storage are not
  included because the transcript does not provide complete billable matching.
  They are not estimated.
- Rates come from the version specified in `metadata.pricing_version`; updating
  the price list creates a new version and allows recalculation without losing
  the previous audit trail.
- Input tokens include the context resent with every model call; a single prompt
  that uses many tools can therefore consume much more than its text length.
- A future version of Codex, Claude Code, or Cursor may change its schema or
  JSONL format. The collector reports the error without modifying source files.

## Credits

This project was lovingly conceived by
[kappu72@gmail.com](mailto:kappu72@gmail.com) and built by Codex.

## License

Codex Token Monitor is distributed under the [MIT license](LICENSE).
