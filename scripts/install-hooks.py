#!/usr/bin/env python3
"""Install Codex Token Monitor hooks without replacing existing hook entries."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import tempfile


EVENTS = ("UserPromptSubmit", "Stop", "SessionEnd")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--collector", type=Path, required=True)
    parser.add_argument(
        "--hooks-file",
        type=Path,
        default=Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "hooks.json",
    )
    args = parser.parse_args()

    collector = args.collector.expanduser().resolve()
    hooks_file = args.hooks_file.expanduser()
    if not collector.is_file():
        raise SystemExit(f"Collector not found: {collector}")

    if hooks_file.exists():
        data = json.loads(hooks_file.read_text(encoding="utf-8"))
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copy2(hooks_file, hooks_file.with_name(f"hooks.json.backup-{stamp}"))
    else:
        data = {"description": "User-level Codex hooks."}

    hooks = data.setdefault("hooks", {})
    # Keep lifecycle hooks fast; the app/LaunchAgent performs the wider backfill.
    command = f'/usr/bin/python3 "{collector}" --hook --limit 50'
    for event in EVENTS:
        groups = hooks.setdefault(event, [])
        already_present = any(
            handler.get("command") == command
            for group in groups
            for handler in group.get("hooks", [])
            if isinstance(handler, dict)
        )
        if not already_present:
            groups.append(
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": command,
                            "timeout": 3,
                            "statusMessage": "Updating local token metrics",
                        }
                    ]
                }
            )

    hooks_file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=hooks_file.parent, delete=False
    ) as temporary:
        json.dump(data, temporary, indent=2, ensure_ascii=False)
        temporary.write("\n")
        temporary_path = Path(temporary.name)
    temporary_path.replace(hooks_file)
    print(hooks_file)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
