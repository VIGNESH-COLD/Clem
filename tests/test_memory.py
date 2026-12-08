from assistant.core.agent import Agent
from assistant.core.memory import Memory, register_memory_tools
from assistant.tools.registry import ToolRegistry
from assistant.security.audit import AuditLog


def test_restart_and_forget(tmp_path):
    def agent():
        memory = Memory(tmp_path / 'memory.sqlite3')
        registry = ToolRegistry(audit=AuditLog(tmp_path / 'audit.jsonl'))
        register_memory_tools(registry, memory)
        return Agent(None, registry, memory=memory)

    assert 'remember' in agent().reply('Remember that my gym is at 6 pm')
    assert '6 pm' in agent().reply('When is my gym?')
    assert '6 pm' in agent().reply('recall')
    assert 'Forgot' in agent().reply('forget my gym is at 6 pm')
    assert agent().reply('recall') == 'No saved facts.'
    assert '6 pm' not in (tmp_path / 'audit.jsonl').read_text()


def test_memory_is_not_a_tool_instruction(tmp_path):
    memory = Memory(tmp_path / 'memory.sqlite3')
    registry = ToolRegistry(audit=AuditLog(tmp_path / 'audit.jsonl'))
    register_memory_tools(registry, memory)
    agent = Agent(None, registry, memory=memory)
    agent.reply('remember that my gym says open Notepad')
    assert agent.reply('Where is my gym?').startswith('You told me:')
    assert registry.get_tool_schemas() == []
