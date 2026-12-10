#!/usr/bin/env python3
"""Registry of the AI coding agents Think Intensity knows about.

Each entry says where the agent keeps its local session transcripts and, when supported,
which extractor turns them into Think Intensity turns. detect.py lists what is on this
machine, extract_all.py runs the extractors, aggregate.py names the agents in the report.

To add an agent: write scripts/extract_<agent>.py with the same options and output as
extract.py (including --label), then set `extractor` here.
"""
import glob
import importlib.util
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent


def homes():
    """This user's home folders: the current one, plus the Windows profiles when running in WSL."""
    out = [Path.home()]
    if os.environ.get('USERPROFILE'):
        out.append(Path(os.environ['USERPROFILE']))
    out += [Path(p) for p in glob.glob('/mnt/c/Users/*') if Path(p, 'AppData').is_dir()]
    seen, uniq = set(), []
    for h in out:
        try:
            k = h.resolve()
        except OSError:
            continue
        if k not in seen and h.is_dir():
            seen.add(k)
            uniq.append(h)
    return uniq


def _files(patterns):
    out = []
    for pat in patterns:
        out += glob.glob(pat, recursive=True)
    return sorted(set(out))


def _claude():
    return _files([str(Path.home() / '.claude' / 'projects' / '*' / '*.jsonl')])


def _copilot_vscode():
    spec = importlib.util.spec_from_file_location('ti_extract_copilot', HERE / 'extract_copilot.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    pats = []
    for d in m.user_dirs(None):
        pats += [str(d / 'workspaceStorage' / '*' / 'chatSessions' / '*.json*'),
                 str(d / 'globalStorage' / 'emptyWindowChatSessions' / '*.json*')]
    return _files(pats)


def _in_homes(*rel):
    return lambda: _files([str(h.joinpath(*r)) for h in homes() for r in rel])


AGENTS = [
    {'id': 'claude-code', 'label': 'claude', 'name': 'Claude Code',
     'extractor': 'extract.py', 'find': _claude,
     'where': '~/.claude/projects'},
    {'id': 'github-copilot', 'label': 'copilot', 'name': 'GitHub Copilot (VS Code)',
     'extractor': 'extract_copilot.py', 'find': _copilot_vscode,
     'where': 'VS Code user data: workspaceStorage/*/chatSessions'},
    # Detected so the user sees them; no extractor yet.
    {'id': 'codex', 'label': 'codex', 'name': 'Codex', 'extractor': None,
     'find': _in_homes(('.codex', 'sessions', '**', '*.jsonl'), ('.codex', 'archived_sessions', '**', '*.jsonl')),
     'where': '~/.codex/sessions'},
    {'id': 'copilot-cli', 'label': 'copilot-cli', 'name': 'GitHub Copilot CLI', 'extractor': None,
     'find': _in_homes(('.copilot', 'session-state', '**', '*.json*')),
     'where': '~/.copilot/session-state'},
    {'id': 'hermes', 'label': 'hermes', 'name': 'Hermes Agent', 'extractor': None,
     'find': _in_homes(('.hermes', 'state.db'), ('.hermes', 'sessions', '*.json*')),
     'where': '~/.hermes (state.db, sessions/)'},
    {'id': 'pi', 'label': 'pi', 'name': 'Pi', 'extractor': None,
     'find': _in_homes(('.pi', 'agent', 'sessions', '*', '*.jsonl')),
     'where': '~/.pi/agent/sessions'},
    {'id': 'antigravity', 'label': 'antigravity', 'name': 'Antigravity', 'extractor': None,
     'find': _in_homes(('.gemini', 'antigravity', 'conversations', '*')),
     'where': '~/.gemini/antigravity/conversations'},
]
BY_KEY = {k: a for a in AGENTS for k in (a['id'], a['label'])}


def lookup(key):
    return BY_KEY.get(key)
