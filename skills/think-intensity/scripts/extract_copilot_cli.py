#!/usr/bin/env python3
"""Extract user-authored turns from local GitHub Copilot CLI sessions.

The Copilot CLI (and VS Code when it runs Copilot through the CLI agent host) keeps each
session under <copilot home>/session-state/<session id>/:
  workspace.yaml   cwd, client_name (github/cli, vscode-agent-host, ...), created_at
  events.jsonl     one event per line: user.message, assistant.message, tool.execution_*,
                   subagent.*, skill.invoked, abort, session.mode_changed, ...
Older or minimal sessions may only have rows in <copilot home>/session-store.db (table
`turns`: user_message, assistant_response, timestamp); those are read when no events.jsonl
exists.

Writes the same per-project JSON files and manifest.json as extract.py, so every later step
works unchanged. `claude_head` / `claude` / `claude_flags` hold Copilot's text.

Usage:
  extract_copilot_cli.py --out DIR [--days 30 | --since YYYY-MM-DD [--until YYYY-MM-DD]]
                         [--include REGEX] [--exclude REGEX] [--copilot-home PATH ...]
                         [--max-turns-per-project N] [--label copilot-cli]
"""
import argparse
import importlib.util
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, file):
    # `python3 -I` does not put the script's folder on sys.path, so load siblings by path.
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ex = _load('ti_extract', 'extract.py')
ag = _load('ti_agents', 'agents.py')

ENTRYPOINT = 'copilot-cli'
SELF_MARK = re.compile(r'/think-intensity\b|think-intensity[/\\]+SKILL\.md|ti-rater')
NOT_AVAILABLE = re.compile(r'user is not available', re.I)   # Autopilot answering ask_user in the user's place
SHELL_TOOLS = {'powershell', 'bash', 'shell', 'run_in_terminal'}
SUBAGENT_TOOLS = {'task', 'runSubagent', 'agent'}


def copilot_homes(extra):
    if extra:
        return [Path(p) for p in extra]
    cands = []
    if os.environ.get('COPILOT_HOME'):
        cands.append(Path(os.environ['COPILOT_HOME']))
    cands += [h / '.copilot' for h in ag.homes()]
    seen, out = set(), []
    for c in cands:
        try:
            k = c.resolve()
        except OSError:
            continue
        if c.is_dir() and k not in seen:
            seen.add(k)
            out.append(c)
    return out


def read_yaml_flat(path):
    """workspace.yaml is flat `key: value`; no YAML library needed."""
    out = {}
    try:
        for line in Path(path).read_text(encoding='utf-8', errors='ignore').splitlines():
            m = re.match(r'^([A-Za-z_][\w-]*):\s*(.*)$', line)
            if m:
                out[m.group(1)] = m.group(2).strip().strip('"\'')
    except OSError:
        pass
    return out


def project_of(cwd):
    parts = [p for p in re.split(r'[\\/]', cwd or '') if p and not re.fullmatch(r'[A-Za-z]:', p)]
    return parts[-1] if parts else '(no-folder)'


def parse_ts(s):
    try:
        return datetime.fromisoformat(str(s).replace('Z', '+00:00'))
    except ValueError:
        return None


def new_turn(sid, when, text, autopilot):
    t = {'session': sid, 'ts': when.isoformat()[:16], 'user': text[:3000], '_texts': []}
    if autopilot:
        t['autopilot'] = True                         # tools were approved automatically
    return t


def user_text(raw):
    """What the user typed, or None for messages that only change settings."""
    c = re.sub(r'<(system-reminder|reminder)>.*?</\1>', '', raw or '', flags=re.S).strip()
    if not c:
        return None
    m = re.match(r'^/([\w-]+)\b', c)
    if m and m.group(1) in ex.DROP_SLASH | {'model', 'allow-all', 'yolo', 'autopilot', 'agent', 'session', 'usage'}:
        return None
    return c


def from_events(path, sid, since, until):
    """Turns from events.jsonl. Returns (turns, langs, cwd)."""
    turns, langs, cur, cwd = [], {}, None, None
    mode_auto = perm_all = False                     # Autopilot mode / allow-all-tools, as last set
    asks = {}                                         # ask_user toolCallId -> question JSON
    with open(path, encoding='utf-8', errors='ignore') as fh:
        for line in fh:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            t, da = d.get('type'), d.get('data') or {}
            if t in ('session.start', 'session.resume'):
                cwd = (da.get('context') or {}).get('cwd') or cwd
                continue
            if t == 'session.mode_changed' and da.get('newMode'):
                mode_auto = da['newMode'] == 'autopilot'
                continue
            if t == 'session.permissions_changed':
                perm_all = bool(da.get('allowAllPermissions'))
                continue
            if d.get('agentId'):
                continue                              # inside a subagent: not the user's conversation
            when = parse_ts(d.get('timestamp'))
            if t == 'user.message':
                if da.get('source'):
                    cur = None                        # sent by an agent, not typed by the user
                    continue
                if not when or when < since or when >= until:
                    cur = None
                    continue
                text = user_text(da.get('content'))
                if text is None:
                    continue
                atts = [a.get('displayName') or a.get('path') or a.get('type') for a in da.get('attachments') or []
                        if isinstance(a, dict)]
                marks = []
                for a in atts:
                    if a and a != 'Browser Pages':        # the open-tabs list is attached automatically
                        mk = f'[IDE 附件: {Path(re.sub(r"^file:", "", str(a)).replace(chr(92), "/")).name}]'
                        if mk not in marks:
                            marks.append(mk)
                if marks:
                    text += '\n' + ' '.join(marks)
                cur = new_turn(sid, when, text, mode_auto or perm_all or da.get('agentMode') == 'autopilot')
                turns.append(cur)
                lg = ex.turn_lang(da.get('content') or '')
                if lg:
                    langs[lg] = langs.get(lg, 0) + 1
                continue
            if cur is None:
                continue
            if t == 'assistant.message':
                c = (da.get('content') or '').strip()
                if c:
                    cur['_texts'].append(c)
            elif t == 'tool.execution_start':
                name, args = da.get('toolName') or '', da.get('arguments') or {}
                if name in SHELL_TOOLS:
                    cmd = args.get('command') if isinstance(args, dict) else None
                    if isinstance(cmd, str) and ex.GIT.search(cmd):
                        cur.setdefault('actions', []).append('bash: ' + cmd[:140])
                elif name in SUBAGENT_TOOLS:
                    desc = args.get('description') or args.get('prompt') or '' if isinstance(args, dict) else ''
                    cur.setdefault('actions', []).append('subagent: ' + str(desc)[:60])
                elif name == 'ask_user' and isinstance(args, dict):
                    q = [{'q': args.get('question'), 'options': args.get('choices') or []}]
                    asks[da.get('toolCallId')] = cur
                    cur.setdefault('asked', []).append(json.dumps(q, ensure_ascii=False)[:1500])
            elif t == 'tool.execution_complete' and da.get('toolCallId') in asks:
                owner = asks.pop(da['toolCallId'])
                res = da.get('result') or {}
                a = res.get('content') if isinstance(res, dict) else str(res)
                a = re.sub(r'^User (selected|responded):\s*', '', str(a or '')).strip()
                owner.setdefault('answers', []).append('(Autopilot 代答，用户本人未作答)' if NOT_AVAILABLE.search(a) else a[:3000])
            elif t == 'subagent.started':
                desc = da.get('agentDisplayName') or da.get('agentDescription') or da.get('agentName')
                cur.setdefault('actions', []).append('subagent: ' + str(desc)[:60])
            elif t == 'skill.invoked':
                if da.get('name') and da['name'] not in cur.setdefault('skills', []):
                    cur['skills'].append(da['name'])
            elif t == 'abort' and da.get('reason') == 'user_initiated':
                cur['interrupted'] = True
    return turns, langs, cwd


def from_store(db, since, until):
    """Sessions that exist only in session-store.db. Returns {sid: (turns, langs, cwd)}."""
    out = {}
    try:
        con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
        sess = {r[0]: r[1] for r in con.execute('select id, cwd from sessions')}
        rows = con.execute('select session_id, user_message, assistant_response, timestamp from turns '
                           'order by session_id, turn_index').fetchall()
    except sqlite3.Error:
        return out
    for sid, um, ar, ts in rows:
        when = parse_ts(ts)
        text = user_text(um)
        if not when or when < since or when >= until or text is None:
            continue
        turns, langs, _ = out.setdefault(sid, ([], {}, sess.get(sid)))
        t = new_turn(str(sid)[:8], when, text, False)
        if ar and ar.strip():
            t['_texts'].append(ar.strip())
        turns.append(t)
        lg = ex.turn_lang(um or '')
        if lg:
            langs[lg] = langs.get(lg, 0) + 1
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--days', type=int, default=30)
    ap.add_argument('--since')
    ap.add_argument('--until')
    ap.add_argument('--include', help='regex on the project (working folder) name')
    ap.add_argument('--exclude', help='regex on the project (working folder) name')
    ap.add_argument('--copilot-home', action='append', help='Copilot CLI home (folder with session-state/); repeatable')
    ap.add_argument('--max-turns-per-project', type=int, default=0, help='keep the most recent N turns (0 = all)')
    ap.add_argument('--label', help='prefix project names with "<label>:" (extract_all.py uses this to tell agents apart)')
    a = ap.parse_args()

    now = datetime.now(timezone.utc)
    until = datetime.fromisoformat(a.until).replace(tzinfo=timezone.utc) + timedelta(days=1) if a.until else now
    since = datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since else until - timedelta(days=a.days)
    homes = copilot_homes(a.copilot_home)
    if not homes:
        sys.exit('No Copilot CLI folder found; pass --copilot-home <path to .copilot>')
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    manifest = {'since': since.date().isoformat(), 'until': (until - timedelta(seconds=1)).date().isoformat(),
                'projects': {}, 'created': now.isoformat(timespec='seconds'),
                'entrypoint_filter': {'only': [ENTRYPOINT], 'skip': []}, 'excluded_sessions': {},
                'agent': 'copilot-cli', 'sources': [str(h) for h in homes]}

    def skip(reason):
        manifest['excluded_sessions'][reason] = manifest['excluded_sessions'].get(reason, 0) + 1

    by_project, session_ep, session_lang = {}, {}, {}
    for home in homes:
        seen = set()
        for sdir in sorted((home / 'session-state').glob('*')):
            ev = sdir / 'events.jsonl'
            if not sdir.is_dir() or sdir.name.startswith('.') or not ev.exists():
                continue
            seen.add(sdir.name)
            if os.path.getmtime(ev) < since.timestamp():
                continue
            raw = ev.read_text(encoding='utf-8', errors='ignore')
            if SELF_MARK.search(raw):
                skip('think-intensity')               # an earlier evaluation run: never rate it
                continue
            ws = read_yaml_flat(sdir / 'workspace.yaml')
            turns, langs, cwd = from_events(ev, sdir.name[:8], since, until)
            if turns:
                by_project.setdefault(project_of(ws.get('cwd') or cwd), []).extend(turns)
                session_ep[sdir.name[:8]] = ENTRYPOINT
                session_lang[sdir.name[:8]] = langs
        store = home / 'session-store.db'
        if store.exists():
            for sid, (turns, langs, cwd) in from_store(store, since, until).items():
                if sid in seen or not turns:
                    continue                          # events.jsonl already read for this session
                if any(SELF_MARK.search(t['user']) for t in turns):
                    skip('think-intensity')
                    continue
                by_project.setdefault(project_of(cwd), []).extend(turns)
                session_ep[str(sid)[:8]] = ENTRYPOINT
                session_lang[str(sid)[:8]] = langs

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
