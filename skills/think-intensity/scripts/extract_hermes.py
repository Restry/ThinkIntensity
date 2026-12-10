#!/usr/bin/env python3
"""Extract user-authored turns from local Hermes Agent sessions.

Hermes keeps every session in one SQLite database, <hermes home>/state.db:
  sessions(id, source, user_id, chat_type, origin_json, cwd, parent_session_id, started_at, ...)
  messages(id, session_id, role, content, tool_calls, timestamp, display_kind, active, compacted, ...)
The database is opened read-only (the gateway may be writing to it); if that fails, a copy
of state.db with its -wal/-shm files is read instead.

Kept: what the user typed in the CLI/TUI, and what the owner sent on messaging platforms
(direct messages, and group-chat sessions keyed to the owner). The owner is the user id of
the platform's direct-message sessions. Skipped, and counted by reason in the manifest:
cron jobs, delegated subagent sessions, group sessions of other people, system-written
user messages (cron instructions, delegation notices, compaction summaries), and sessions
that ran this evaluation.

Writes the same per-project JSON files and manifest.json as extract.py. Field names stay as
in extract.py: `claude_head` / `claude` / `claude_flags` hold the assistant's (Hermes') text.

Usage:
  extract_hermes.py --out DIR [--days 30 | --since YYYY-MM-DD [--until YYYY-MM-DD]]
                    [--include REGEX] [--exclude REGEX] [--hermes-home PATH ...]
                    [--max-turns-per-project N] [--label hermes]
"""
import argparse
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# Shared helpers live next to this file. Load them by path: `python3 -I` does not put the
# script's folder on sys.path.
ex = _load('ti_extract', 'extract.py')
ag = _load('ti_agents', 'agents.py')

# Sessions Hermes starts on its own: scheduled jobs and delegated workers.
SYSTEM_SOURCES = {'cron', 'subagent', 'kanban', 'webhook', 'automation', 'batch', 'delegation'}
INTERACTIVE_SOURCES = {'cli', 'tui', 'acp', 'desktop'}
# User-role messages Hermes writes itself: "[ASYNC DELEGATION BATCH COMPLETE …]",
# "[CONTEXT COMPACTION …]", "[IMPORTANT: You are running as a scheduled cron job …]", …
SYSTEM_TEXT = re.compile(r'^\s*\[(?:[A-Z][A-Z0-9 _:/—–-]{3,}|System:|Your active task list)')
# Blocks the messaging gateway wraps around what the user sent (attachments, mentions). The
# text inside is written by Hermes (e.g. a vision model's description of a screenshot), so it
# is replaced by a short marker; what the user typed around it is kept.
GATEWAY_BLOCK = re.compile(r"\[(?:The user sent (?:an? )?(image|text document|document|voice|audio|file|video)[^\]]*?|"
                           r"If you need a closer look|Image attached at|Image\]|screenshot\]|Mentioned:|"
                           r"voice message|audio message)", re.I)
BLOCK_LABEL = {'image': '图片', 'text document': '附件', 'document': '附件', 'voice': '语音', 'audio': '语音',
               'file': '附件', 'video': '视频'}
HIDDEN_KINDS = {'hidden', 'internal_notification'}
# A session that ran this evaluation is never rated (same rule as extract.py's SELF_MARK).
SELF_MARK = re.compile(r'think-intensity[/\\:]|/think-intensity\b|ti-rater')


def find_dbs(extra):
    if extra:
        cands = [Path(p) / 'state.db' if Path(p).is_dir() else Path(p) for p in extra]
    else:
        cands = [h / '.hermes' / 'state.db' for h in ag.homes()]
    seen, out = set(), []
    for c in cands:
        try:
            k = c.resolve()
        except OSError:
            continue
        if c.is_file() and k not in seen:
            seen.add(k)
            out.append(c)
    return out


def connect(db):
    """Read-only connection; falls back to reading a private copy (db + -wal/-shm)."""
    try:
        con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
        con.execute('select count(*) from sessions').fetchone()
        return con, None
    except sqlite3.Error:
        tmp = Path(tempfile.mkdtemp(prefix='ti-hermes-'))
        for suf in ('', '-wal', '-shm'):
            src = Path(str(db) + suf)
            if src.exists():
                shutil.copyfile(src, tmp / ('state.db' + suf))
        return sqlite3.connect(f'file:{tmp / "state.db"}?mode=ro', uri=True), tmp


def strip_gateway(text):
    """Remove gateway-written [...] blocks; return (what the user typed, markers)."""
    out, marks, i = [], [], 0
    while i < len(text):
        m = GATEWAY_BLOCK.match(text, i) if text[i] == '[' else None
        if not m:
            out.append(text[i]); i += 1
            continue
        depth, j = 0, i
        while j < len(text):                          # the block may contain nested [...]
            depth += {'[': 1, ']': -1}.get(text[j], 0)
            if depth == 0:
                break
            j += 1
        block = text[i:j + 1]
        kind = (m.group(1) or '').lower()
        name = re.search(r"'([^']{1,80})'", block)
        if kind or block.startswith(('[Image]', '[Image attached', '[voice', '[audio')):
            label = BLOCK_LABEL.get(kind, '语音' if re.match(r'\[(voice|audio)', block, re.I) else '图片')
            mark = f'[IDE {label}: {name.group(1) if name else label}]'
            if mark not in marks:
                marks.append(mark)
        i = j + 1
    typed = re.sub(r'\n{3,}', '\n\n', ''.join(out)).strip()
    doc = re.match(r'\[Content of ([^\]\n]{1,120})\]:', typed)
    if doc:                                           # a document's text pasted in by the gateway
        mark = f'[IDE 附件: {doc.group(1)}]'
        return '', marks + ([mark] if mark not in marks else [])
    return typed, marks


def tool_calls_of(raw):
    try:
        calls = json.loads(raw) if raw else []
    except ValueError:
        return []
    out = []
    for c in calls if isinstance(calls, list) else []:
        fn = (c or {}).get('function') or {}
        try:
            args = json.loads(fn.get('arguments') or '{}')
        except ValueError:
            args = {}
        out.append((fn.get('name') or '', args if isinstance(args, dict) else {}))
    return out


def project_of(sess, home_prefix):
    if sess['cwd']:
        return ex.readable_name(ex.encode(sess['cwd'].rstrip('/\\')), home_prefix)
    src = sess['source'] or 'hermes'
    if sess['chat_type'] == 'dm':
        return f'{src}-dm'
    if sess['chat_type']:
        try:
            name = (json.loads(sess['origin_json'] or '{}') or {}).get('chat_name')
        except ValueError:
            name = None
        return f'{src}-{sess["chat_type"]}' + (f'-{name}' if name else '')
    return '(no-folder)'


def extract_db(db, since, until, home_prefix, excluded):
    """Returns {project: [turn, ...]}, {session id: (entrypoint, langs)}."""
    con, tmp = connect(db)
    con.row_factory = sqlite3.Row
    try:
        sessions = {r['id']: dict(r) for r in con.execute(
            'select id, source, user_id, chat_type, origin_json, cwd, parent_session_id, started_at, '
            'last_activity_at, ended_at from sessions')}
        # The owner on each messaging platform: whoever the direct-message sessions belong to.
        owners = {}
        for src in {s['source'] for s in sessions.values() if s['chat_type']}:
            c = Counter(s['user_id'] for s in sessions.values()
                        if s['source'] == src and s['chat_type'] == 'dm' and s['user_id'])
            if c:
                owners[src] = c.most_common(1)[0][0]
        projects, meta, seen = defaultdict(list), {}, set()
        for sid, s in sorted(sessions.items(), key=lambda x: x[1]['started_at'] or 0):
            last = max(x or 0 for x in (s['last_activity_at'], s['ended_at'], s['started_at']))
            if last and last < since.timestamp():
                continue
            src = (s['source'] or '').lower()
            reason = None
            if src in SYSTEM_SOURCES:
                reason = src
            elif s['chat_type'] and s['chat_type'] != 'dm':
                if src not in owners:
                    reason = f'{src}-group-owner-unknown'
                elif s['user_id'] != owners[src]:
                    reason = f'{src}-group-other-user'
            elif s['chat_type'] == 'dm' and owners.get(src) and s['user_id'] != owners[src]:
                reason = f'{src}-dm-other-user'
            rows = con.execute('select role, content, tool_calls, timestamp, display_kind from messages '
                               'where session_id = ? order by id', (sid,)).fetchall()
            if not reason and any(SELF_MARK.search(r['content'] or '') or SELF_MARK.search(r['tool_calls'] or '')
                                  for r in rows):
                reason = 'think-intensity'
            if reason:
                if any(r['role'] == 'user' and r['timestamp'] and since.timestamp() <= r['timestamp'] < until.timestamp()
                       for r in rows):
                    excluded[reason] = excluded.get(reason, 0) + 1
                continue
            ep = f'hermes-{src or "unknown"}'
            proj = project_of(s, home_prefix)
            turns, langs, cur = [], {}, None
            for r in rows:
                role, text = r['role'], (r['content'] or '').strip()
                if role == 'user':
                    ts = r['timestamp']
                    if (not text or r['display_kind'] in HIDDEN_KINDS or SYSTEM_TEXT.match(text)
                            or not ts or not (since.timestamp() <= ts < until.timestamp())):
                        cur = None if (ts and ts >= until.timestamp()) else cur
                        continue
                    typed, marks = strip_gateway(text)
                    if not typed:
                        continue                      # only an attachment, nothing typed
                    key = (text, round(ts))
                    if key in seen:                   # copies kept around context compaction
                        cur = None
                        continue
                    seen.add(key)
                    user = (typed + ('\n' + ' '.join(marks) if marks else ''))[:3000]
                    if cur and cur['user'] == user:
                        continue                      # the same message logged twice in a row
                    when = datetime.fromtimestamp(ts, tz=timezone.utc)
                    cur = {'session': sid[-8:], 'ts': when.isoformat()[:16], 'user': user, '_texts': []}
                    turns.append(cur)
                    lg = ex.turn_lang(typed)
                    if lg:
                        langs[lg] = langs.get(lg, 0) + 1
                elif role == 'assistant' and cur is not None:
                    if text:
                        cur['_texts'].append(text)
                    for name, args in tool_calls_of(r['tool_calls']):
                        if name == 'terminal' and ex.GIT.search(str(args.get('command') or '')):
                            cur.setdefault('actions', []).append('bash: ' + str(args['command'])[:140])
                        elif name in ('delegate_task', 'delegate'):
                            desc = args.get('goal') or args.get('task') or args.get('description') or ''
                            cur.setdefault('actions', []).append('subagent: ' + str(desc)[:60])
                        elif name == 'skill_view' and args.get('name'):
                            if args['name'] not in cur.setdefault('skills', []):
                                cur['skills'].append(args['name'])
            if turns:
                projects[proj].extend(turns)
                meta[sid[-8:]] = (ep, langs)
        return projects, meta
    finally:
        con.close()
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--days', type=int, default=30)
    ap.add_argument('--since')
    ap.add_argument('--until')
    ap.add_argument('--include', help='regex on the project name')
    ap.add_argument('--exclude', help='regex on the project name')
    ap.add_argument('--hermes-home', action='append', help='Hermes home folder (or its state.db); repeatable [auto-detected]')
    ap.add_argument('--max-turns-per-project', type=int, default=0, help='keep the most recent N turns (0 = all)')
    ap.add_argument('--label', help='prefix project names with "<label>:" (extract_all.py uses this to tell agents apart)')
    a = ap.parse_args()

    now = datetime.now(timezone.utc)
    until = datetime.fromisoformat(a.until).replace(tzinfo=timezone.utc) + timedelta(days=1) if a.until else now
    since = datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since else until - timedelta(days=a.days)
    dbs = find_dbs(a.hermes_home)
    if not dbs:
        sys.exit('No Hermes state.db found; pass --hermes-home <path to .hermes>')
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    manifest = {'since': since.date().isoformat(), 'until': (until - timedelta(seconds=1)).date().isoformat(),
                'projects': {}, 'created': now.isoformat(timespec='seconds'),
                'entrypoint_filter': {'only': ['hermes-cli', 'hermes-<platform>'], 'skip': sorted(SYSTEM_SOURCES)},
                'excluded_sessions': {}, 'agent': 'hermes', 'sources': [str(d) for d in dbs]}
    home_prefix = ex.encode(str(Path.home())) + '-'
    merged, session_ep, session_lang = defaultdict(list), {}, {}
    for db in dbs:
        projects, meta = extract_db(db, since, until, home_prefix, manifest['excluded_sessions'])
        for p, ts in projects.items():
            merged[p].extend(ts)
        for sid, (ep, langs) in meta.items():
            session_ep[sid], session_lang[sid] = ep, langs
    for name in sorted(merged):
        if a.include and not re.search(a.include, name):
            continue
        if a.exclude and re.search(a.exclude, name):
            continue
        ex.add_project(out, manifest, f'{a.label}:{name}' if a.label else name, merged[name], session_ep,
                       session_lang, a.max_turns_per_project, default_ep='hermes-cli')
    ex.write_manifest(out, manifest)


if __name__ == '__main__':
    main()
