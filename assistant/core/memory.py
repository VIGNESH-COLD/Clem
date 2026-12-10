"""Local, bounded memory. Only explicitly requested facts survive by default."""

import re
import sqlite3
from pathlib import Path
from contextlib import closing


class Memory:
    def __init__(self, path: Path, max_facts: int = 100):
        self.path = path
        self.max_facts = max_facts
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS facts (fact TEXT PRIMARY KEY COLLATE NOCASE)')

    def remember(self, fact: str) -> str:
        fact = fact.strip()
        if not fact or len(fact) > 500:
            return 'Provide a fact between 1 and 500 characters.'
        with closing(sqlite3.connect(self.path)) as db, db:
            if db.execute('SELECT COUNT(*) FROM facts').fetchone()[0] >= self.max_facts:
                return 'Memory is full. Forget a fact first.'
            db.execute('INSERT OR IGNORE INTO facts VALUES (?)', (fact,))
        return 'I will remember that.'

    def facts(self) -> list[str]:
        with closing(sqlite3.connect(self.path)) as db:
            return [row[0] for row in db.execute('SELECT fact FROM facts ORDER BY rowid DESC LIMIT ?', (self.max_facts,))]

    def forget(self, fact: str) -> str:
        with closing(sqlite3.connect(self.path)) as db, db:
            changed = db.execute('DELETE FROM facts WHERE fact = ?', (fact.strip(),)).rowcount
        return 'Forgot that fact.' if changed else 'No exact matching fact. Use recall to see saved facts.'

    def matching(self, question: str) -> list[str]:
        stopwords = {
            'what', 'when', 'where', 'who', 'which', 'is', 'are', 'was', 'were',
            'my', 'the', 'a', 'an', 'do', 'did', 'i', 'you', 'your', 'me',
            'know', 'about', 'tell', 'please', 'recall', 'remember', 'memory',
            'memories', 'fact', 'facts', 'saved', 'stored', 'clem', 'for', 'of',
            'in', 'on', 'to', 'at', 'from', 'that', 'this', 'with',
        }
        words = set(re.findall(r'\w+', question.casefold())) - stopwords
        if not words:
            return []
        scored = []
        for fact in self.facts():
            overlap = len(words & set(re.findall(r'\w+', fact.casefold())))
            if overlap:
                scored.append((overlap, fact))
        if not scored:
            return []
        best = max(score for score, _ in scored)
        return [fact for score, fact in scored if score == best][:5]


def register_memory_tools(registry, memory: Memory) -> None:
    @registry.tool(explicit_only=True)
    def remember(fact: str) -> str:
        """Save a fact explicitly requested by the user."""
        return memory.remember(fact)

    @registry.tool(explicit_only=True)
    def recall() -> str:
        """List stored facts."""
        return '\n'.join(memory.facts()) or 'No saved facts.'

    @registry.tool(explicit_only=True)
    def forget(fact: str) -> str:
        """Remove an exact saved fact."""
        return memory.forget(fact)
