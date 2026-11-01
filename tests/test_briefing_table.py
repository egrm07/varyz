"""Table mode (`[agent] context_format = "table"`): the same briefing, fewer words.

What it must never do is drop something prose mode tells the agent: a rule, its
id, a decision, an item of the definition of done, or a check's status.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from varyz import handoff, hooks, install, news
from varyz.config import load_config
from varyz.db.connection import open_db
from varyz.mcp_server import VaryzServer, _instructions, handle
from varyz.personal_model.query import AnswerBasis
from varyz.policy_table import INTRO, ROWS, SESSION_KEYS, policy, read_format
from varyz.resolution import prompt_kind
from varyz.resolution.briefing import finish_check, start_task
from varyz.resolution.briefing_table import POLICY_POINTER, render_finish, render_start
from varyz.resolution.knowledge import SQLiteKnowledgeStore
from varyz.resolution.models import Caller
from varyz.resolution.principles import SQLitePrincipleStore
from varyz.resolution.questioning import QUESTION_POLICY

OWNER = Caller(agent_id="owner:local", display_name="Local owner", purpose="owner_knowledge",
               device_id="device:test", transport="stdio")
TASK = "Build the landing page for the waitlist"


def _config(tmp_path: Path, extra: str = "") -> Path:
    path = tmp_path / "config.toml"
    path.write_text(f'[storage]\ndata_dir = "{(tmp_path / "data").as_posix()}"\n'
                    f"[resolution]\nautostart = false\n{extra}", encoding="utf-8")
    return path


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_db(tmp_path / "data" / "varyz.db")
    try:
        yield connection
    finally:
        connection.close()


def _owner(db: sqlite3.Connection) -> dict[str, str]:
    rules = SQLitePrincipleStore(db)
    ids = {
        statement: rules.add(statement=statement, caller=OWNER, device_id="device:test",
                             source="manual", **kwargs)
        for statement, kwargs in (
            ("Never create git commits unless I ask.", {}),
            ("Add a favicon in every size.", {"domain": "website"}),
            ("Use the lowercase wordmark with the period.",
             {"scope": "persona", "domain": "website"}),
        )
    }
    SQLiteKnowledgeStore(db).remember(
        question="What accent colour for the landing page?", answer="#6d5efc",
        caller=OWNER, basis=AnswerBasis.EXPLICIT, source="manual", device_id="device:test",
        scope="persona")
    return ids


def test_table_briefing_keeps_every_rule_decision_and_done_item(
        db: sqlite3.Connection) -> None:
    ids = _owner(db)
    briefing = start_task(db, TASK, project="persona", conversation_id="c1")
    text = render_start(briefing)

    for statement, rule_id in ids.items():
        assert statement in text and rule_id in text
    assert "| What accent colour for the landing page? | #6d5efc |" in text
    assert "conversation_id c1" in text
    assert "| id | kind | item |" in text
    assert text.endswith(POLICY_POINTER)
    # The policy paragraphs travel once, in the handshake, not in every result.
    assert QUESTION_POLICY not in text
    assert len(text) < len(json.dumps(briefing, ensure_ascii=False)) / 2


def test_finish_table_gives_each_item_its_status(db: sqlite3.Connection) -> None:
    ids = _owner(db)
    favicon = ids["Add a favicon in every size."]
    result = finish_check(db, TASK, project="persona", evidence=[
        {"rule_id": favicon, "status": "passed", "evidence": "16, 32 and 180 px in /public"}])
    text = render_finish(result)

    assert text.splitlines()[1].startswith("Status incomplete:")
    row = next(line for line in text.splitlines() if line.startswith(f"| {favicon} |"))
    assert "| passed | 16, 32 and 180 px in /public (your report) |" in row
    commits = ids["Never create git commits unless I ask."]
    assert any(line.startswith(f"| {commits} | rule |") and "| unchecked |" in line
               for line in text.splitlines())


def test_policy_rows_stay_one_line_and_two_cells() -> None:
    lines = policy().splitlines()
    assert lines[0] == INTRO
    body = [line for line in lines if line.startswith("| ")]
    assert len(body) == len(ROWS) + 1  # the header
    assert all(line.count(" | ") == 1 for line in body)
    assert set(SESSION_KEYS) <= {key for key, _, _ in ROWS}
    assert "—" not in policy()


def test_format_is_read_without_the_config_model(tmp_path: Path) -> None:
    assert read_format(None) == "prose"
    assert read_format(_config(tmp_path)) == "prose"
    assert read_format(_config(tmp_path, '[agent]\ncontext_format = "table"\n')) == "table"
    assert read_format(_config(tmp_path, '[agent]\ncontext_format = "pictures"\n')) == "prose"


def test_table_mode_reaches_the_hooks_and_the_mcp_results(
        tmp_path: Path, db: sqlite3.Connection, monkeypatch) -> None:
    ids = _owner(db)
    config_path = _config(tmp_path, '[agent]\ncontext_format = "table"\n')
    cfg = load_config(config_path)
    for module, name in ((install, "refresh_managed_instructions"),
                         (hooks, "_start_daemon_if_down"), (prompt_kind, "warm_for_session"),
                         (news, "maybe_check_on_use"), (handoff, "warm")):
        monkeypatch.setattr(module, name, lambda *a, **k: None)
    event = {"session_id": "s1", "cwd": str(tmp_path / "persona")}
    started = hooks.session_start(cfg, event)["hookSpecificOutput"]["additionalContext"]
    assert started == policy(SESSION_KEYS)
    first = hooks.user_prompt(cfg, {**event, "prompt": TASK})
    briefing = first["hookSpecificOutput"]["additionalContext"]
    assert "| id | for | rule |" in briefing
    assert ids["Never create git commits unless I ask."] in briefing

    server = VaryzServer(config_path, agent_token="")
    try:
        assert _instructions(server).startswith(INTRO)
        reply = handle(server, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "start_task", "arguments": {"task": TASK, "project": "persona"}}})
        content = reply["result"]
        assert "structuredContent" not in content
        assert "| id | for | rule |" in content["content"][0]["text"]
        listed = handle(server, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert listed["result"]["tools"]  # other tools are untouched
    finally:
        server.close()
