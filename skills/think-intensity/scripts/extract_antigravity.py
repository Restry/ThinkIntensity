#!/usr/bin/env python3
"""Extract user-authored turns from local Google Antigravity agent conversations.

Antigravity keeps one SQLite database per conversation (trajectory):
  <home>/.gemini/antigravity/conversations/<uuid>.db   (+ -wal / -shm)
Table `steps` holds one row per step, in order (`idx`), with a protobuf `step_payload`
(no schema is shipped, so a small wire-format reader decodes it). Step types used here:
  14  user input        payload 19.2 = the text the user typed; 5.1 = time {1: s, 2: ns}
  15  model response    payload 20.1 (or 20.8) = reply text; 20.7 = tool calls {2: name, 3: JSON args}
Ignored: 132 tool execution, 101 task notifications (injected by the system), 23 context
summaries, 20.3 model thinking. Conversations with no user input (subagent trajectories)
add nothing. The workspace comes from `trajectory_metadata_blob` (field 7, else 1.1).

Each database (and its -wal/-shm) is copied to a temporary folder and read there, so the
user's Antigravity data is never opened for writing.

Writes the same per-project JSON files and manifest.json as extract.py.

Usage:
  extract_antigravity.py --out DIR [--days 30 | --since YYYY-MM-DD [--until YYYY-MM-DD]]
                         [--include REGEX] [--exclude REGEX] [--antigravity-home PATH ...]
                         [--max-turns-per-project N] [--label antigravity]
"""
import argparse
import glob
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

HERE = Path(__file__).resolve().parent


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ex = _load('ti_extract', 'extract.py')
ag = _load('ti_agents', 'agents.py')

ENTRYPOINT = 'antigravity'
SELF_MARK = re.compile(rb'think-intensity|ti-rater')
USER_INPUT, MODEL_RESPONSE = 14, 15
SUBAGENT_TOOLS = {'invoke_subagent', 'define_subagent', 'swarm_manage'}


# --- protobuf wire format -------------------------------------------------------------
def _varint(b, i):
    r = s = 0
    while True:
        x = b[i]
        i += 1
        r |= (x & 0x7f) << s
        s += 7
        if x < 0x80:
            return r, i


def pb(b):
    """[(field, wiretype, value)] for a protobuf message, or [] if it does not parse."""
    out, i, n = [], 0, len(b or b'')
    try:
        while i < n:
            key, i = _varint(b, i)
            f, wt = key >> 3, key & 7
            if f == 0:
                return []
            if wt == 0:
                v, i = _varint(b, i)
            elif wt == 1:
                v, i = b[i:i + 8], i + 8
            elif wt == 5:
                v, i = b[i:i + 4], i + 4
            elif wt == 2:
                ln, i = _varint(b, i)
                v, i = b[i:i + ln], i + ln
                if i > n:
                    return []
            else:
                return []
            out.append((f, wt, v))
    except IndexError:
        return []
    return out


def first(msg, f):
    return next((v for g, _, v in msg if g == f), None)


def all_of(msg, f):
    return [v for g, _, v in msg if g == f]


def text(v):
    if not isinstance(v, (bytes, bytearray)):
        return ''
    return v.decode('utf-8', errors='replace')


def path_in(msg, *fields):
    """Follow nested fields (all length-delimited) and return the last value or None."""
    cur = msg
    for k, f in enumerate(fields):
        v = first(cur, f)
        if v is None:
            return None
        if k == len(fields) - 1:
            return v
        cur = pb(v)
    return None


# --- discovery -------------------------------------------------------------------------
def roots(extra):
    if extra:
        return [Path(p) for p in extra]
    return [h / '.gemini' / 'antigravity' for h in ag.homes() if (h / '.gemini' / 'antigravity').is_dir()]


def project_of(meta_blob):
    m = pb(meta_blob or b'')
    uri = text(first(m, 7)) or text(path_in(m, 1, 1))
    if not uri:
        return '(no-folder)'
    path = unquote(urlparse(uri).path).rstrip('/')
    parts = [p for p in re.split(r'[\\/]', path) if p]
    return parts[-1] if parts else '(no-folder)'


def read_db(path, tmp):
    """Copy the database with its WAL files into tmp and return (steps, meta_blob)."""
    base = Path(tmp) / Path(path).name
    for suffix in ('', '-wal', '-shm'):
        if os.path.exists(path + suffix):
            shutil.copyfile(path + suffix, str(base) + suffix)
    con = sqlite3.connect(str(base))
    try:
        steps = con.execute('SELECT idx, step_type, step_payload FROM steps ORDER BY idx').fetchall()
        row = con.execute("SELECT data FROM trajectory_metadata_blob LIMIT 1").fetchone()
    finally:
        con.close()
    for suffix in ('', '-wal', '-shm'):
        try:
            os.remove(str(base) + suffix)
        except OSError:
            pass
    return steps, row[0] if row else None


def ts_of(payload):
    t = path_in(payload, 5, 1)
    if t is None:
        return None
    m = pb(t)
    secs = first(m, 1)
    if not isinstance(secs, int):
        return None
    return datetime.fromtimestamp(secs + (first(m, 2) or 0) / 1e9, tz=timezone.utc)


def tool_action(name, args):
    if name in SUBAGENT_TOOLS:
        desc = args.get('Description') or args.get('Name') or args.get('Prompt') or ''
        return 'subagent: ' + str(desc)[:60]
    if name == 'run_command':
        cmd = str(args.get('CommandLine') or '')
        if cmd and ex.GIT.search(cmd):
            return 'bash: ' + re.sub(r'\s+', ' ', cmd)[:140]
    return None


def extract_conversation(path, since, until, tmp):
    """Returns (project, turns, langs); turns is None when the conversation is skipped."""
    try:
        steps, meta = read_db(path, tmp)
    except sqlite3.DatabaseError as e:
        print(f'skipped {Path(path).name}: {e}', file=sys.stderr)
        return None, [], {}
    if any(st == USER_INPUT and b and SELF_MARK.search(b) for _, st, b in steps):
        return None, None, {}                      # an earlier evaluation run: never rate it
    sid = Path(path).stem[:8]
    turns, langs, cur = [], {}, None
    for _, st, b in steps:
        if not b:
            continue
        msg = pb(b)
        if st == USER_INPUT:
            u = pb(first(msg, 19) or b'')
            typed = text(first(u, 2)).strip() or text(path_in(u, 3, 1)).strip()
            when = ts_of(msg)
            if not typed or when is None:
                cur = None
                continue
            if when < since or when >= until:
                cur = None
                continue
            m = re.match(r'^/([\w.-]+)', typed)
            cur = {'session': sid, 'ts': when.isoformat()[:16], 'user': typed[:3000], '_texts': []}
            if m:
                cur['skills'] = [m.group(1)]
            turns.append(cur)
            lg = ex.turn_lang(typed)
            if lg:
                langs[lg] = langs.get(lg, 0) + 1
        elif st == MODEL_RESPONSE and cur is not None:
            r = pb(first(msg, 20) or b'')
            reply = text(first(r, 1)).strip() or text(first(r, 8)).strip()
            if reply:
                cur['_texts'].append(reply)
            for call in all_of(r, 7):
                c = pb(call)
                name = text(first(c, 2))
                try:
                    args = json.loads(text(first(c, 3)) or '{}')
                except ValueError:
                    args = {}
                if not isinstance(args, dict):
                    args = {}
                act = tool_action(name, args)
                if act:
                    cur.setdefault('actions', []).append(act)
                if name == 'ask_question':
                    cur.setdefault('asked', []).append(json.dumps(args, ensure_ascii=False)[:1500])
                if name == 'read_file':
                    sk = re.search(r'[/\\]([\w.-]+)[/\\]SKILL\.md', str(args))
                    if sk and sk.group(1) not in cur.get('skills', []):
                        cur.setdefault('skills', []).append(sk.group(1))
    return project_of(meta), turns, langs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--days', type=int, default=30)
    ap.add_argument('--since')
    ap.add_argument('--until')
    ap.add_argument('--include', help='regex on the project (workspace folder) name')
    ap.add_argument('--exclude', help='regex on the project (workspace folder) name')
    ap.add_argument('--antigravity-home', action='append',
                    help='Antigravity data folder (…/.gemini/antigravity); repeatable [auto-detected]')
    ap.add_argument('--max-turns-per-project', type=int, default=0, help='keep the most recent N turns (0 = all)')
    ap.add_argument('--label', help='prefix project names with "<label>:" (extract_all.py uses this to tell agents apart)')
    a = ap.parse_args()

    now = datetime.now(timezone.utc)
    until = datetime.fromisoformat(a.until).replace(tzinfo=timezone.utc) + timedelta(days=1) if a.until else now
    since = datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since else until - timedelta(days=a.days)
    dirs = roots(a.antigravity_home)
    if not dirs:
        sys.exit('No Antigravity data folder found; pass --antigravity-home <path to .gemini/antigravity>')
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {'since': since.date().isoformat(), 'until': (until - timedelta(seconds=1)).date().isoformat(),
                'projects': {}, 'created': now.isoformat(timespec='seconds'),
                'entrypoint_filter': {'only': [ENTRYPOINT], 'skip': []}, 'excluded_sessions': {},
                'agent': 'antigravity', 'sources': [str(d) for d in dirs]}

    by_project, session_ep, session_lang = {}, {}, {}
    with tempfile.TemporaryDirectory(prefix='ti-antigravity-') as tmp:
        for d in dirs:
            for f in sorted(glob.glob(str(d / 'conversations' / '*.db'))):
                newest = max(os.path.getmtime(p) for p in (f, f + '-wal') if os.path.exists(p))
                if newest < since.timestamp():
                    continue
                project, turns, langs = extract_conversation(f, since, until, tmp)
                if turns is None:
                    manifest['excluded_sessions']['think-intensity'] = \
                        manifest['excluded_sessions'].get('think-intensity', 0) + 1
                    continue
                if turns:
                    by_project.setdefault(project, []).extend(turns)
                    session_ep[turns[0]['session']] = ENTRYPOINT
                    session_lang[turns[0]['session']] = langs
    for name in sorted(by_project):
        if a.include and not re.search(a.include, name):
            continue
        if a.exclude and re.search(a.exclude, name):
            continue
        ex.add_project(out, manifest, f'{a.label}:{name}' if a.label else name, by_project[name],
                       session_ep, session_lang, a.max_turns_per_project, default_ep=ENTRYPOINT)
    ex.write_manifest(out, manifest)


if __name__ == '__main__':
    main()
