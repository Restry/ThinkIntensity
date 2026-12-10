#!/usr/bin/env python3
"""Extract user-authored turns from local Pi coding agent sessions.

Pi keeps one JSONL file per session under ~/.pi/agent/sessions/<encoded-cwd>/<time>_<id>.jsonl.
Entries: a `session` header (with cwd), `model_change`, `thinking_level_change`, `compaction`,
and `message` entries whose message.role is user, assistant, toolResult or bashExecution (a
command the user ran with `!`). Assistant content holds text, thinking and toolCall blocks.

Sessions that another agent started with a brief are skipped: every user message in them is
only an attached file (`<file name="…/brief.md">…</file>`) or an orchestrator note, with nothing
the user typed. They are counted in manifest.excluded_sessions as "orchestrated".

Writes the same per-project JSON files and manifest.json as extract.py (fields `claude_head` /
`claude` / `claude_flags` hold Pi's text), so every later step works unchanged.

Usage:
  extract_pi.py --out DIR [--days 30 | --since YYYY-MM-DD [--until YYYY-MM-DD]]
                [--include REGEX] [--exclude REGEX] [--pi-home PATH ...]
                [--max-turns-per-project N] [--label pi]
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


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# `python3 -I` does not put the script's folder on sys.path, so load the helpers by path.
ex = _load('ti_extract', 'extract.py')
ag = _load('ti_agents', 'agents.py')

ENTRYPOINT = 'pi'
SELF_MARK = re.compile(r'/think-intensity\b|think-intensity[/\\]+SKILL\.md|ti-rater')
FILE_BLOCK = re.compile(r'<file name="([^"]*)">.*?</file>', re.S)
# What an orchestrating agent writes between briefs, e.g. "Parent paused prior writer …".
ORCH_NOTE = re.compile(r'^(Parent|Orchestrator|Coordinator)\b', re.I)


def session_dirs(extra):
    if extra:
        return [Path(p) for p in extra]
    return [h / '.pi' / 'agent' / 'sessions' for h in ag.homes() if (h / '.pi' / 'agent' / 'sessions').is_dir()]


def text_of(content):
    if isinstance(content, str):
        return content
    return '\n'.join(b.get('text', '') for b in content or [] if isinstance(b, dict) and b.get('type') == 'text')


def typed_part(text):
    """Split a user message into what was typed and markers for attached files."""
    marks = []
    for name in FILE_BLOCK.findall(text):
        mark = f'[IDE 附件: {Path(name).name}]'
        if mark not in marks:
            marks.append(mark)
    return FILE_BLOCK.sub('', text).strip(), marks


def parse_ts(v):
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000, tz=timezone.utc)
    if isinstance(v, str):
        try:
            return datetime.fromisoformat(v.replace('Z', '+00:00'))
        except ValueError:
            return None
    return None


def read_entries(path):
    out = []
    with open(path, encoding='utf-8', errors='ignore') as fh:
        for line in fh:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def orchestrated(users):
    """True when no user message contains anything typed: only attached briefs or orchestrator notes."""
    if not users:
        return False
    for t in users:
        typed, _ = typed_part(t)
        if typed and not ORCH_NOTE.match(typed):
            return False
    return any(FILE_BLOCK.search(t) for t in users)


def extract_session(path, since, until):
    """Returns (turns, langs, skip_reason)."""
    try:
        raw = Path(path).read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return [], {}, None
    if SELF_MARK.search(raw):
        return [], {}, 'think-intensity'              # an earlier evaluation run: never rate it
    entries = read_entries(path)
    head = next((e for e in entries if e.get('type') == 'session'), {})
    sid = str(head.get('id') or Path(path).stem)[-8:]
    msgs = [e for e in entries if e.get('type') == 'message' and isinstance(e.get('message'), dict)]
    users = [text_of(e['message'].get('content')) for e in msgs if e['message'].get('role') == 'user']
    if orchestrated(users):
        return [], {}, 'orchestrated'
    turns, langs, cur = [], {}, None
    for e in msgs:
        m = e['message']
        role = m.get('role')
        if role == 'user':
            cur = None
            when = parse_ts(m.get('timestamp')) or parse_ts(e.get('timestamp'))
            if not when or when < since or when >= until:
                continue
            typed, marks = typed_part(text_of(m.get('content')))
            if not typed:
                continue                              # only an attached file, nothing typed
            if typed.startswith('/'):
                name = typed[1:].split()[0] if len(typed) > 1 else ''
                if name in ex.DROP_SLASH:
                    continue
            user = typed + ('\n' + ' '.join(marks) if marks else '')
            cur = {'session': sid, 'ts': when.isoformat()[:16], 'user': user[:3000], '_texts': []}
            turns.append(cur)
            lg = ex.turn_lang(typed)
            if lg:
                langs[lg] = langs.get(lg, 0) + 1
        elif role == 'assistant' and cur is not None:
            for b in m.get('content') or []:
                if not isinstance(b, dict):
                    continue
                if b.get('type') == 'text' and b.get('text', '').strip():
                    cur['_texts'].append(b['text'].strip())
                elif b.get('type') == 'toolCall':
                    name, args = b.get('name') or '', b.get('arguments') or {}
                    cmd = args.get('command') if isinstance(args, dict) else None
                    if name == 'bash' and isinstance(cmd, str) and ex.GIT.search(cmd):
                        cur.setdefault('actions', []).append('bash: ' + cmd[:140])
                    elif name in ('subagent', 'task', 'agent', 'spawn_agent', 'delegate'):
                        desc = args.get('description') or args.get('task') or args.get('prompt') or '' if isinstance(args, dict) else ''
                        cur.setdefault('actions', []).append('subagent: ' + str(desc)[:60])
            if m.get('stopReason') == 'aborted':
                cur['interrupted'] = True
        elif role == 'bashExecution' and cur is not None:
            cmd = m.get('command')
            if isinstance(cmd, str) and ex.GIT.search(cmd):
                cur.setdefault('actions', []).append('user bash: ' + cmd[:140])
    return turns, langs, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--days', type=int, default=30)
    ap.add_argument('--since')
    ap.add_argument('--until')
    ap.add_argument('--include', help='regex on the project (session cwd folder) name')
    ap.add_argument('--exclude', help='regex on the project (session cwd folder) name')
    ap.add_argument('--pi-home', action='append', help='Pi sessions folder (…/.pi/agent/sessions); repeatable [auto-detected]')
    ap.add_argument('--max-turns-per-project', type=int, default=0, help='keep the most recent N turns (0 = all)')
    ap.add_argument('--label', help='prefix project names with "<label>:" (extract_all.py uses this to tell agents apart)')
    a = ap.parse_args()

    now = datetime.now(timezone.utc)
    until = datetime.fromisoformat(a.until).replace(tzinfo=timezone.utc) + timedelta(days=1) if a.until else now
    since = datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since else until - timedelta(days=a.days)
    dirs = session_dirs(a.pi_home)
    if not dirs:
        sys.exit('No Pi sessions folder found; pass --pi-home <path to .pi/agent/sessions>')
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    manifest = {'since': since.date().isoformat(), 'until': (until - timedelta(seconds=1)).date().isoformat(),
                'projects': {}, 'created': now.isoformat(timespec='seconds'),
                'entrypoint_filter': {'only': [ENTRYPOINT], 'skip': []}, 'excluded_sessions': {},
                'agent': 'pi', 'sources': [str(d) for d in dirs]}

    by_project = {}
    for d in dirs:
        for f in glob.glob(str(d / '*' / '*.jsonl')):
            if os.path.getmtime(f) < since.timestamp():
                continue
            head = next((e for e in read_entries(f)[:5] if e.get('type') == 'session'), {})
            cwd = str(head.get('cwd') or '').rstrip('/\\')
            name = re.split(r'[\\/]', cwd)[-1] if cwd else Path(f).parent.name.strip('-')
            by_project.setdefault(name, []).append(f)

    session_ep, session_lang = {}, {}
    for name in sorted(by_project):
        if a.include and not re.search(a.include, name):
            continue
        if a.exclude and re.search(a.exclude, name):
            continue
        turns = []
        for f in by_project[name]:
            got, langs, skip = extract_session(f, since, until)
            if skip:
                manifest['excluded_sessions'][skip] = manifest['excluded_sessions'].get(skip, 0) + 1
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
