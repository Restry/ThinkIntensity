#!/usr/bin/env python3
"""Extract user-authored turns from local GitHub Copilot Chat sessions in VS Code.

VS Code keeps each chat session under its user data folder:
  <User>/workspaceStorage/<hash>/chatSessions/<session>.jsonl   (one workspace)
  <User>/globalStorage/emptyWindowChatSessions/<session>.jsonl  (no folder open)
A .jsonl session is a mutation log: the first line is the initial state (kind 0); later
lines set a value (kind 1), append to a list (kind 2, optionally truncating it at index i
first) or delete a key (kind 3) at the path in k. Older sessions are a single .json snapshot.

Writes the same per-project JSON files and manifest.json as extract.py, so every later step
(select, batch, rate, aggregate, render) works unchanged. Field names stay as in extract.py:
`claude_head` / `claude` / `claude_flags` hold the assistant's (Copilot's) text.

Usage:
  extract_copilot.py --out DIR [--days 30 | --since YYYY-MM-DD [--until YYYY-MM-DD]]
                     [--include REGEX] [--exclude REGEX] [--vscode-user-dir PATH ...]
                     [--max-turns-per-project N] [--label copilot]
"""
import argparse
import glob
import importlib.util
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

# Shared helpers live in extract.py next to this file. Load it by path: `python3 -I` does not put
# the script's folder on sys.path.
_spec = importlib.util.spec_from_file_location('ti_extract', Path(__file__).with_name('extract.py'))
ex = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ex)

ENTRYPOINT = 'copilot-vscode'
# A session that ran this evaluation is never rated (same rule as extract.py's SELF_MARK).
SELF_MARK = re.compile(r'/think-intensity\b|think-intensity[/\\]+SKILL\.md|ti-rater')
# What VS Code writes into a question when Autopilot answers it in place of the user.
AUTOPILOT_ANSWER = 'The user is not available to respond'
SUBAGENT_TOOLS = {'runSubagent', 'execution_subagent', 'task', 'agent'}
# The "Try Again" button sends this on the user's behalf; nothing was typed.
RETRY = re.compile(r'^@\w+\s+Try Again$', re.I)


def user_dirs(extra):
    """VS Code user data folders on this machine (stable, Insiders, VSCodium), including the
    Windows side when running inside WSL."""
    if extra:
        return [Path(p) for p in extra]
    home = Path.home()
    names = ['Code', 'Code - Insiders', 'VSCodium']
    cands = []
    for n in names:
        cands += [home / '.config' / n / 'User',                                  # Linux
                  home / 'Library' / 'Application Support' / n / 'User']          # macOS
        if os.environ.get('APPDATA'):
            cands.append(Path(os.environ['APPDATA']) / n / 'User')               # Windows
        cands += [Path(p) for p in glob.glob(f'/mnt/c/Users/*/AppData/Roaming/{n}/User')]   # WSL
    seen, out = set(), []
    for c in cands:
        try:
            key = c.resolve()
        except OSError:
            continue
        if c.is_dir() and key not in seen:
            seen.add(key)
            out.append(c)
    return out


def load_session(path):
    """Return the final session object, replaying a .jsonl mutation log if needed."""
    with open(path, encoding='utf-8', errors='ignore') as fh:
        if path.endswith('.json'):
            return json.load(fh)
        state = None
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            kind = d.get('kind')
            if kind == 0:
                state = d.get('v')
                continue
            if state is None or not d.get('k'):
                continue
            try:
                cur = state
                for key in d['k'][:-1]:
                    cur = cur[key]
                last = d['k'][-1]
                if kind == 1:
                    cur[last] = d.get('v')
                elif kind == 2:
                    if isinstance(cur, dict):
                        arr = cur.setdefault(last, [])
                    else:
                        arr = cur[last]
                    if 'i' in d:
                        del arr[d['i']:]
                    arr.extend(d.get('v') or [])
                elif kind == 3:
                    if isinstance(cur, dict):
                        cur.pop(last, None)
                    else:
                        del cur[last]
            except (KeyError, IndexError, TypeError):
                continue                              # a mutation for a part we could not rebuild
        return state


def workspace_name(ws_dir):
    """Readable project name from workspaceStorage/<hash>/workspace.json."""
    try:
        w = json.loads((ws_dir / 'workspace.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    uri = w.get('folder') or w.get('workspace') or w.get('configuration') or ''
    if isinstance(uri, dict):
        uri = uri.get('external') or uri.get('path') or ''
    path = unquote(urlparse(uri).path).rstrip('/')
    if path.endswith('.code-workspace'):
        path = path[:-len('.code-workspace')]
    parts = [p for p in re.split(r'[\\/]', path) if p]
    return parts[-1] if parts else None


def text_value(v):
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        return v.get('value') or ''
    return ''


def attachment_marks(req):
    """Short markers for context VS Code attached on its own or the user picked: the user did not
    type it, but which file was open or selected is a useful signal (as extract.py does for IDE tags)."""
    marks = []
    for v in (req.get('variableData') or {}).get('variables') or []:
        kind, vid, name = v.get('kind'), str(v.get('id') or ''), str(v.get('name') or '')
        if kind == 'promptFile' or vid.startswith('vscode.instructions') or name == 'Browser Pages':
            continue                                  # instructions files and browser tab lists are automatic
        if vid == 'vscode.implicit.selection':
            label = '选中'
        elif vid.startswith('vscode.implicit'):
            label = '打开'
        else:
            label = {'file': '附件', 'image': '图片', 'element': '页面元素'}.get(kind, kind or '附件')
        base = re.sub(r'^file:', '', name).split('/')[-1].split('\\')[-1] or '?'
        mark = f'[IDE {label}: {base}]'
        if mark not in marks:
            marks.append(mark)
    return marks


def response_parts(req):
    """Split a response into text blocks (consecutive markdown chunks joined) and tool calls."""
    blocks, buf, tools, asked, answers = [], [], [], [], []
    for p in req.get('response') or []:
        if not isinstance(p, dict):
            continue
        kind = p.get('kind')
        if kind is None and isinstance(p.get('value'), str):        # streamed markdown chunk
            buf.append(p['value'])
            continue
        if kind in ('inlineReference', 'codeblockUri', 'undoStop', 'thinking', 'mcpServersStarting'):
            continue                                  # inline links or bookkeeping inside the same text
        if buf:
            blocks.append(''.join(buf).strip()); buf = []
        if kind == 'toolInvocationSerialized':
            tools.append(p)
        elif kind == 'questionCarousel':
            qs = [{'q': q.get('message') or q.get('title'),
                   'options': [o.get('label') for o in q.get('options') or [] if isinstance(o, dict)]}
                  for q in p.get('questions') or []]
            asked.append(json.dumps(qs, ensure_ascii=False)[:1500])
            for v in (p.get('data') or {}).values():
                a = v.get('freeformValue') if isinstance(v, dict) else v
                a = a if isinstance(a, str) else json.dumps(a, ensure_ascii=False)
                answers.append('(Autopilot 代答，用户本人未作答)' if AUTOPILOT_ANSWER in a else a.strip()[:3000])
    if buf:
        blocks.append(''.join(buf).strip())
    return [b for b in blocks if b], tools, asked, answers


def tool_action(p):
    tid = p.get('toolId') or ''
    data = p.get('toolSpecificData') or {}
    if tid in SUBAGENT_TOOLS or data.get('kind') == 'subagent':
        desc = data.get('description') or text_value(p.get('invocationMessage'))
        return 'subagent: ' + str(desc)[:60]
    if data.get('kind') == 'terminal' or 'terminal' in tid.lower():
        line = data.get('commandLine')
        cmd = line.get('original') if isinstance(line, dict) else None
        if not cmd and isinstance(p.get('resultDetails'), dict):
            cmd = p['resultDetails'].get('input')
        cmd = cmd if isinstance(cmd, str) else text_value(p.get('invocationMessage'))
        if cmd and ex.GIT.search(cmd):
            return 'bash: ' + cmd[:140]
    return None


def skill_used(p):
    """A skill shows up as the agent reading its SKILL.md."""
    msg = text_value(p.get('invocationMessage')) + ' ' + json.dumps(p.get('resultDetails') or '', ensure_ascii=False)
    m = re.search(r'[/\\]([\w.-]+)[/\\]SKILL\.md', msg)
    return m.group(1) if m else None


def extract_session(path, since, until):
    """Returns (turns, langs) for one session file; turns is None when the session is skipped."""
    try:
        raw = Path(path).read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return [], {}
    if SELF_MARK.search(raw):
        return None, {}                               # an earlier evaluation run: never rate it
    s = load_session(path)
    if not isinstance(s, dict):
        return [], {}
    sid = str(s.get('sessionId') or Path(path).stem)[:8]
    turns, langs = [], {}
    for req in s.get('requests') or []:
        if not isinstance(req, dict) or req.get('hiddenFromTranscript'):
            continue
        ts = req.get('timestamp')
        if not isinstance(ts, (int, float)):
            continue
        when = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
        if when < since or when >= until:
            continue
        text = ((req.get('message') or {}).get('text') or '').strip()
        text = re.sub(r'<system-reminder>.*?</system-reminder>', '', text, flags=re.S).strip()
        if not text or RETRY.match(text):
            continue
        marks = attachment_marks(req)
        user = text + ('\n' + ' '.join(marks) if marks else '')
        t = {'session': sid, 'ts': when.isoformat()[:16], 'user': user[:3000], '_texts': []}
        blocks, tools, asked, answers = response_parts(req)
        t['_texts'] = blocks
        acts, skills = [], []
        for p in tools:
            a = tool_action(p)
            if a:
                acts.append(a)
            sk = skill_used(p)
            if sk and sk not in skills:
                skills.append(sk)
        if acts:
            t['actions'] = acts
        if skills:
            t['skills'] = skills
        if asked:
            t['asked'] = asked
        if answers:
            t['answers'] = answers
        if (req.get('modeInfo') or {}).get('permissionLevel') == 'autopilot':
            t['autopilot'] = True                     # every tool call was approved automatically
        err = (req.get('result') or {}).get('errorDetails') or {}
        if req.get('isCanceled') or err.get('code') == 'canceled':
            t['interrupted'] = True
        turns.append(t)
        lg = ex.turn_lang(text)
        if lg:
            langs[lg] = langs.get(lg, 0) + 1
    return turns, langs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--days', type=int, default=30)
    ap.add_argument('--since')
    ap.add_argument('--until')
    ap.add_argument('--include', help='regex on the project (workspace folder) name')
    ap.add_argument('--exclude', help='regex on the project (workspace folder) name')
    ap.add_argument('--vscode-user-dir', action='append',
                    help='VS Code "User" data folder; repeatable [auto-detected]')
    ap.add_argument('--max-turns-per-project', type=int, default=0, help='keep the most recent N turns (0 = all)')
    ap.add_argument('--label', help='prefix project names with "<label>:" (extract_all.py uses this to tell agents apart)')
    a = ap.parse_args()

    now = datetime.now(timezone.utc)
    until = datetime.fromisoformat(a.until).replace(tzinfo=timezone.utc) + timedelta(days=1) if a.until else now
    since = datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since else until - timedelta(days=a.days)
    dirs = user_dirs(a.vscode_user_dir)
    if not dirs:
        sys.exit('No VS Code user data folder found; pass --vscode-user-dir <path to .../Code/User>')
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    manifest = {'since': since.date().isoformat(), 'until': (until - timedelta(seconds=1)).date().isoformat(),
                'projects': {}, 'created': now.isoformat(timespec='seconds'),
                'entrypoint_filter': {'only': [ENTRYPOINT], 'skip': []}, 'excluded_sessions': {},
                'agent': 'github-copilot', 'sources': [str(d) for d in dirs]}

    # Group session files by project. The same folder opened from Windows and from WSL is one project.
    by_project = {}
    for d in dirs:
        for ws in sorted((d / 'workspaceStorage').glob('*')):
            files = glob.glob(str(ws / 'chatSessions' / '*.json*'))
            if files:
                by_project.setdefault(workspace_name(ws) or ws.name[:8], []).extend(files)
        empty = glob.glob(str(d / 'globalStorage' / 'emptyWindowChatSessions' / '*.json*'))
        if empty:
            by_project.setdefault('(no-folder)', []).extend(empty)

    session_ep, session_lang = {}, {}
    for name in sorted(by_project):
        if a.include and not re.search(a.include, name):
            continue
        if a.exclude and re.search(a.exclude, name):
            continue
        turns = []
        for f in by_project[name]:
            if os.path.getmtime(f) < since.timestamp():
                continue
            got, langs = extract_session(f, since, until)
            if got is None:
                manifest['excluded_sessions']['think-intensity'] = manifest['excluded_sessions'].get('think-intensity', 0) + 1
                continue
            if got:
                turns.extend(got)
                session_ep[got[0]['session']] = ENTRYPOINT
                session_lang[got[0]['session']] = langs
        ex.add_project(out, manifest, f'{a.label}:{name}' if a.label else name, turns, session_ep, session_lang,
                       a.max_turns_per_project, default_ep=ENTRYPOINT)
    ex.write_manifest(out, manifest)


if __name__ == '__main__':
    main()
