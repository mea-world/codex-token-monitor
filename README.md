# Codex Token Monitor

> This project was lovingly conceived by [kappu72@gmail.com](mailto:kappu72@gmail.com) and built by Codex.

A comprehensive SQLite archive of local Codex chats with a macOS menu bar
widget. The widget shows the API token usage and cost of the five most recent
active chats, with per-prompt details including the model, reasoning effort, and
speed used for each question; the database also preserves the data needed for
future views. The interface uses a wide window, large fonts, high contrast, and
full numbers with thousands separators to make it easier to read.

## How it works

- Reads `~/.codex/state_5.sqlite` **in read-only mode** and preserves the entire
  metadata row for each thread, including main chats and subagents.
- Archives every original JSONL rollout record in `rollout_events.raw_json`:
  messages, contexts, tool calls/outputs, encrypted reasoning, attachments,
  compaction, application events, and token checkpoints.
- Normalizes messages, tools, token checkpoints, full prompts, dynamic tools,
  and parent/child relationships into indexed tables.
- Calculates a prompt's usage as the difference between two cumulative
  checkpoints.
- Detects parent history replicated at the beginning of subagent and fork
  rollouts: it preserves that history in the raw archive, but does not project
  it again as child prompts, messages, tools, or usage.
- Identifies semantically identical checkpoints found in different rollouts and
  uses only one for tokens and costs; copies remain traceable for auditing.
- Reconciles every model call with `last_token_usage` and calculates its USD
  cost using the versioned OpenAI price list. Uncached input, cache reads, cache
  writes, and output remain separate line items; reasoning tokens, which are
  already included in the output, are not charged twice.
- Applies the long-context surcharge to each individual call above 272,000 input
  tokens and preserves every calculation row with its rate and context class.
- Uses integer arithmetic in pico-dollars (`1 USD = 10^12 pico-USD`): no
  rounding occurs during calculation or aggregation. The UI preserves up to
  twelve decimal places, matching the database's pico-USD precision.
- If the model, speed, or telemetry cannot be reconciled, records `N/D` and does
  not assume a rate. The chat total is marked `Parziale` until every question
  has an exact cost.
- Writes exclusively to its own local database without modifying Codex:
  `~/Library/Application Support/Codex Token Monitor/usage.sqlite3`.
- Also preserves the history of different versions of a thread's metadata.
- Protects the directory with `0700` permissions and the database/WAL with
  `0600`.

OpenAI declares the transcript format unstable. The collector therefore
isolates compatibility logic in a single file, while the widget relies solely
on our stable SQLite schema. The current schema version is `5`.

## Archived data

- `chats`: compact index used by the widget.
- `prompts`: full prompt, turn context, model, reasoning effort, service tier,
  and derived usage.
- `rollout_events`: complete copy of every JSONL record, with common indexes and
  an indication of rows replicated from the parent.
- `message_events`, `tool_events`, `token_checkpoints`: normalized projections
  that point to the complete record; checkpoints preserve fingerprints and a
  reference to the canonical cross-file event, if any.
- `thread_snapshots`, `thread_state_history`: complete current and historical
  metadata from the Codex database.
- `spawn_edges`, `dynamic_tools`: agent hierarchy and dynamic tools.
- `pricing_rates`: versioned snapshot of the official price list in USD per
  million tokens, with source URL and acquisition date.
- `prompt_costs`: rigorous per-question calculation result and integer costs in
  pico-dollars; also preserves the reason when the cost is `N/D`.
- `cost_line_items`: one verifiable row for every model call, with tokens,
  short/long context class, applied rates, and per-component costs.
- `rollout_imports`, `source_state`: incremental import audit and state.

The database therefore also contains full prompts, responses, tool outputs, and
local paths. It may include confidential data or secrets that appeared in
chats: do not sync it to the cloud, attach it to tickets, or include it in
unencrypted backups.

## Prerequisites

Codex Token Monitor builds and runs entirely locally. Before installing it, you
need:

- **macOS 14 Sonoma or later**. The app does not support Windows or Linux.
- **Codex installed and used locally at least once**. Before installation, open
  Codex and complete at least one task: the monitor must be able to find
  `~/.codex/state_5.sqlite` or `~/.codex/sqlite/state_5.sqlite`.
- **Xcode Command Line Tools**, which provide the Swift compiler, macOS SDKs,
  and the Python 3 interpreter used by the collector. To install them:

  ```bash
  xcode-select --install
  ```

  If macOS reports that they are already installed, no further action is
  required. You can check your environment with:

  ```bash
  xcode-select -p
  swift --version
  /usr/bin/python3 --version
  ```

You do not need an OpenAI API key, Homebrew, a SQL server, or any dependencies
downloaded separately. The standard configuration uses the Codex directory
`~/.codex`; a custom `CODEX_HOME` is not yet supported across the entire
app/LaunchAgent lifecycle.

> **Privacy:** the local database also archives full prompts, responses, and
> tool outputs. Install it only on a Mac and user account you trust, and do not
> sync the database to unencrypted cloud services.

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
3. creates a LaunchAgent that refreshes the data every 30 seconds;
4. adds the global `UserPromptSubmit`, `Stop`, and `SessionEnd` hooks to
   `~/.codex/hooks.json` without removing existing hooks;
5. creates a `hooks.json.backup-<date>` copy if the hooks file already exists;
6. automatically opens the app, which appears as a meter in the menu bar.

The database is created during the first refresh at:

```text
~/Library/Application Support/Codex Token Monitor/usage.sqlite3
```

The first indexing pass may take longer than subsequent passes if Codex already
has many local tasks. The database grows with the number and size of the
preserved transcripts.

### Authorizing the hooks in Codex

The hooks added by the installer do not run until they have been reviewed and
authorized. After installation:

1. open Codex;
2. follow the hook review notification or, in the Codex CLI, run `/hooks`;
3. verify that all three hooks run the collector installed at
   `~/Library/Application Support/Codex Token Monitor/collector.py`;
4. authorize the hooks if the definition matches.

Codex binds authorization to the exact hook definition, so it may request a new
review after an update. If you do not authorize the hooks, the monitor still
works through periodic scanning, but updates may be less immediate.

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

When you open the widget, you will see the five most recent local tasks. `N/D`
means that the transcript does not contain enough data to assign a rigorous
cost; `Parziale` means that only some of the task's questions can be priced.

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
SELECT title, updated_at_ms, model, tokens_used
FROM chats
WHERE archived = 0 AND source_kind = 'user'
ORDER BY updated_at_ms DESC
LIMIT 5;
```

Prompts from a chat:

```sql
SELECT prompt_preview, model, reasoning_effort, service_tier,
       input_tokens, cached_input_tokens,
       output_tokens, reasoning_output_tokens, total_tokens
FROM prompts
WHERE thread_id = ?
ORDER BY submitted_at_ms DESC;
```

API token cost per question:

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

- The displayed value is the exact token cost according to the recorded OpenAI
  API price list, not an estimate. However, it is not equivalent to ChatGPT or
  Codex workspace credit usage, which is not exposed in local transcripts.
- Per-call costs for tools such as web search, containers, or storage are not
  included because the transcript does not provide complete billable matching.
  They are not estimated.
- Rates come from the version specified in `metadata.pricing_version`; updating
  the price list creates a new version and allows recalculation without losing
  the previous audit trail.
- Input tokens include the context resent with every model call; a single prompt
  that uses many tools may therefore consume much more than its text length
  alone would suggest.
- A future version of Codex may change the schema or JSONL format; the collector
  reports the error without modifying Codex files.

## Credits

This project was lovingly conceived by
[kappu72@gmail.com](mailto:kappu72@gmail.com) and built by Codex.
