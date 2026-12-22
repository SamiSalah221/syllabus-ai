"""The usage line, and the report that counts it."""

import json
import logging

from scripts import usage_report
from src.tenancy import tenant_key
from src.usage import record

INSTALL = "9f8a1c2d-3e4b-4f56-9a7b-8c9d0e1f2a3b"


def test_a_line_carries_only_the_event_and_a_short_hash(caplog):
    tenant = tenant_key(INSTALL, "canvas.asu.edu")

    with caplog.at_level(logging.INFO, logger="src.usage"):
        record("chat", tenant)
        record("ingest", "local")

    assert caplog.messages == [
        f"usage event=chat tenant={tenant[:8]}",
        "usage event=ingest tenant=demo",
    ]
    assert INSTALL not in caplog.text
    assert tenant not in caplog.text


class FakeAz:
    """Answers the three az calls the report makes."""

    def __init__(self, rows, workspace="ws-id"):
        self.calls = []
        self.answers = {"show": "/subscriptions/x/env\n", "env": f"{workspace}\n"}
        self.rows = rows

    def __call__(self, args):
        self.calls.append(args)
        if args[:3] == ["containerapp", "env", "show"]:
            return self.answers["env"]
        if args[:2] == ["containerapp", "show"]:
            return self.answers["show"]
        return json.dumps(self.rows)


def test_the_report_prints_a_row_per_day(capsys):
    az = FakeAz(
        [
            {
                "TableName": "PrimaryResult",
                "day": "2026-12-21",
                "installs": "3",
                "chats": "14",
                "ingests": "5",
                "calendars": "1",
            }
        ]
    )

    assert usage_report.main(az) == 0

    header, row = capsys.readouterr().out.splitlines()
    assert header.split() == ["day", "installs", "chats", "ingests", "calendars"]
    assert row.split() == ["2026-12-21", "3", "14", "5", "1"]
    query = az.calls[-1]
    assert query[query.index("--workspace") + 1] == "ws-id"


def test_the_query_counts_only_lines_the_usage_logger_wrote():
    assert "startswith_cs 'INFO:src.usage:usage event='" in usage_report.QUERY
    assert "ago(30d)" in usage_report.QUERY
    assert "\n" not in usage_report.QUERY
    assert '"' not in usage_report.QUERY


def test_no_usage_says_so(capsys):
    assert usage_report.main(FakeAz([])) == 0
    assert "No usage" in capsys.readouterr().out


def test_an_app_with_no_workspace_is_reported_not_crashed(capsys):
    assert usage_report.main(FakeAz([], workspace="")) == 1
    assert "Log Analytics" in capsys.readouterr().err


def test_a_missing_cli_is_reported(capsys, monkeypatch):
    monkeypatch.setattr(usage_report.shutil, "which", lambda name: None)

    assert usage_report.main() == 1
    assert "Azure CLI" in capsys.readouterr().err
