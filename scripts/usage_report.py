"""Who used the deployment in the last 30 days, one row per day.

    python scripts/usage_report.py

Counts the `usage event=... tenant=...` lines src/usage.py writes, in the Log
Analytics workspace behind the Container App. Needs the Azure CLI, signed in.
"""

import json
import shutil
import subprocess
import sys
from collections.abc import Callable

RESOURCE_GROUP = "syllabusai"
APP = "syllabusai"
DAYS = 30

# The prefix is matched from the start of the line on purpose: other log lines
# carry text people typed, and none of it may be counted as usage.
PREFIX = "INFO:src.usage:usage event="

# One line, because az is a batch file on Windows and a newline ends the command,
# and single quoted strings only, because double quotes are lost on the way in.
QUERY = " ".join(
    [
        "ContainerAppConsoleLogs_CL",
        f"| where TimeGenerated > ago({DAYS}d)",
        f"| where Log_s startswith_cs '{PREFIX}'",
        f"| parse Log_s with '{PREFIX}' event ' tenant=' tenant",
        "| summarize installs=dcountif(tenant, tenant != 'demo'),",
        "chats=countif(event in ('chat', 'chat_all')),",
        "ingests=countif(event == 'ingest'),",
        "calendars=countif(event == 'calendar')",
        "by day=format_datetime(bin(TimeGenerated, 1d), 'yyyy-MM-dd')",
        "| order by day asc",
    ]
)

COLUMNS = ("day", "installs", "chats", "ingests", "calendars")

Runner = Callable[[list[str]], str]


def run_az(args: list[str]) -> str:
    az = shutil.which("az")
    if not az:
        raise RuntimeError("The Azure CLI (az) is not on the PATH.")
    done = subprocess.run(
        [az, *args], capture_output=True, text=True, encoding="utf-8", check=False
    )
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or f"az exited with {done.returncode}")
    return done.stdout


def workspace_id(run: Runner) -> str:
    environment = run(
        ["containerapp", "show", "--name", APP, "--resource-group", RESOURCE_GROUP,
         "--query", "properties.managedEnvironmentId", "--output", "tsv"]
    ).strip()
    workspace = run(
        ["containerapp", "env", "show", "--ids", environment, "--query",
         "properties.appLogsConfiguration.logAnalyticsConfiguration.customerId",
         "--output", "tsv"]
    ).strip()
    if not workspace:
        raise RuntimeError("The app's environment sends no logs to Log Analytics.")
    return workspace


def fetch(run: Runner) -> list[dict]:
    output = run(
        ["monitor", "log-analytics", "query", "--workspace", workspace_id(run),
         "--analytics-query", QUERY, "--output", "json"]
    )
    return json.loads(output or "[]")


def table(rows: list[dict]) -> str:
    if not rows:
        return f"No usage logged in the last {DAYS} days."
    cells = [[str(row.get(name, 0)) for name in COLUMNS] for row in rows]
    widths = [
        max(len(name), *(len(line[i]) for line in cells))
        for i, name in enumerate(COLUMNS)
    ]
    lines = [
        "  ".join(value.rjust(width) for value, width in zip(line, widths))
        for line in [list(COLUMNS), *cells]
    ]
    return "\n".join(lines)


def main(run: Runner = run_az) -> int:
    try:
        rows = fetch(run)
    except (RuntimeError, ValueError) as err:
        print(f"Could not read usage: {err}", file=sys.stderr)
        return 1
    print(table(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
