from datetime import datetime, timedelta

from assistant.core.agent import Agent
from assistant.core.reminders import Reminders, handle_reminder
from assistant.security.audit import AuditLog
from assistant.tools.registry import ToolRegistry


def test_persistent_reminder_claims_once_and_can_cancel(tmp_path):
    store = Reminders(tmp_path / "reminders.sqlite3")
    now = datetime.now().astimezone()
    response = handle_reminder("Remind me to study Java in 2 minutes", store, now)
    assert response.startswith("Reminder #1 set")
    assert store.claim_due(now + timedelta(minutes=1)) == []
    assert store.claim_due(now + timedelta(minutes=3)) == [(1, "study Java")]
    assert store.claim_due(now + timedelta(minutes=3)) == []
    assert Reminders(store.path).pending() == []

    assert handle_reminder("Remind me to drink water at 23:59", store, now)
    assert handle_reminder("List reminders", store).startswith("#2: drink water")
    assert handle_reminder("cancel reminder 2", store) == "Reminder cancelled."
    assert handle_reminder("list reminders", store) == "No pending reminders."


def test_reminder_direct_route_does_not_invoke_model(tmp_path):
    class FailLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("Explicit reminder must not invoke LLM")

    reminders = Reminders(tmp_path / "reminders.sqlite3")
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit.jsonl"))
    agent = Agent(FailLLM(), registry, reminders=reminders)
    assert "Reminder #" in agent.reply("Remind me to stretch in 10 minutes")
    assert "stretch" in agent.reply("Show my reminders")
    assert agent.reply("Delete reminder #1") == "Reminder cancelled."
    assert handle_reminder("remind me to study in 0 days", reminders).startswith("Error:")
    assert handle_reminder("remind me to study at 25:00", reminders).startswith("Error:")
