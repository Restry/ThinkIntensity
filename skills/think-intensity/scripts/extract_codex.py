#!/usr/bin/env python3
"""Extract user-authored turns from local Codex sessions (Codex CLI, IDE extension, Codex
Desktop and other front ends that write Codex rollouts, e.g. T3 Code).

Codex writes one JSONL "rollout" per session:
  <codex home>/sessions/YYYY/MM/DD/rollout-*.jsonl     (and archived_sessions/)
Lines used here:
  session_meta                     cwd (-> project), originator/source, thread_source
  turn_context                     approval_policy and sandbox_policy (full auto -> autopilot)
  event_msg item_completed         UserMessage (exactly what the user typed), AgentMessage,
                                   CommandExecution, McpToolCall, ...
  event_msg turn_aborted           the user interrupted the turn
Older rollouts without item_completed fall back to event_msg user_message / agent_message,
then to response_item messages with injected context (<environment_context>, AGENTS.md,
<user_instructions>, ...) removed.

Writes the same per-project JSON files and manifest.json as extract.py. Field names stay as in
extract.py: `claude_head` / `claude` / `claude_flags` hold the assistant's (Codex's) text.

Usage:
  extract_codex.py --out DIR [--days 30 | --since YYYY-MM-DD [--until YYYY-MM-DD]]
                   [--include REGEX] [--exclude REGEX] [--codex-home PATH ...]
                   [--max-turns-per-project N] [--label codex]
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

HERE = Path(__file__).resolve().parent


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# Shared helpers; loaded by path because `python3 -I` does not put this folder on sys.path.
ex = _load('ti_extract', 'extract.py')
ag = _load('ti_agents', 'agents.py')

# A session where the user ran this evaluation is never rated (as in extract.py / extract_copilot.py).
# Checked on what the user typed and the commands run, not on injected instructions.
SELF_MARK = re.compile(r'think-intensity|ti-rater')
# Context Codex injects as "user" messages; only used by the response_item fallback.
INJECTED = re.compile(r'^\s*(<environment_context>|<user_instructions>|<INSTRUCTIONS>|# AGENTS\.md|'
                      r'<turn_aborted>|<user_shell_command>|<subagent_notification>)', re.S)
SUBAGENT = re.compile(r'spawn|subagent|delegate', re.I)


def codex_homes(extra):
    if extra:
        return [Path(p) for p in extra]
    return [h / '.codex' for h in ag.homes() if (h / '.codex').is_dir()]


def rollout_files(homes):
    out, seen = [], set()
    for h in homes:
        for sub in ('sessions', 'archived_sessions'):
            for f in glob.glob(str(h / sub / '**' / '*.jsonl'), recursive=True):
                sid = re.search(r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$', f)
                key = sid.group(1) if sid else f
                if key not in seen:                      # the same session can sit in sessions/ and archived_sessions/
                    seen.add(key)
                    out.append(f)
    return out


def project_of(cwd):
    parts = [p for p in re.split(r'[\\/]', str(cwd or '').rstrip('\\/')) if p]
    return parts[-1] if parts else '(no-cwd)'


def entrypoint_of(meta):
    orig = str(meta.get('originator') or meta.get('source') or 'codex')
    slug = re.sub(r'[^a-z0-9]+', '-', orig.lower()).strip('-')
    slug = {'codex-tui': 'cli', 'codex-cli-rs': 'cli', 'codex-vscode': 'vscode'}.get(slug, slug)
    return slug if slug.startswith('codex') else f'codex-{slug}'


def is_full_auto(tc):
    sandbox = (tc.get('sandbox_policy') or {}).get('type') if isinstance(tc.get('sandbox_policy'), dict) else tc.get('sandbox_policy')
    pol = tc.get('approval_policy')
    asks = pol in ('on-request', 'untrusted', 'on-failure')
    if isinstance(pol, dict):                          # granular: asks only if some approval is still on
        g = pol.get('granular') or pol
        asks = any(v is True for k, v in g.items() if k in ('sandbox_approval', 'rules', 'request_permissions'))
    return sandbox == 'danger-full-access' and not asks


def text_of(content):
    out = []
    for c in content or []:
        if not isinstance(c, dict):
            continue
        t = c.get('type', '')
        if t in ('text', 'Text', 'input_text', 'output_text'):
            out.append(c.get('text') or '')
        elif 'image' in t.lower():
            out.append('[IDE 图片: image]')
    return '\n'.join(x for x in out if x).strip()


def command_of(item):
    cmd = item.get('command')
    if isinstance(cmd, list):
        cmd = cmd[-1] if cmd else ''
    return cmd if isinstance(cmd, str) else ''


def read_lines(path):
    with open(path, encoding='utf-8', errors='ignore') as fh:
        for line in fh:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def extract_session(path, since, until):
    """Returns (turns, langs, entrypoint, skip_reason). skip_reason is None for a rated session."""
    lines = list(read_lines(path))
    meta = next((d.get('payload') or {} for d in lines if d.get('type') == 'session_meta'), {})
    ep = entrypoint_of(meta)
    src = meta.get('source')
    if meta.get('thread_source') not in (None, 'user') or src in ('exec', 'mcp') or 'exec' in str(meta.get('originator', '')):
        return [], {}, ep, 'non-interactive'           # `codex exec`, subagent threads, MCP-driven runs
    has_items = any(d.get('type') == 'event_msg' and (d.get('payload') or {}).get('type') == 'item_completed'
                    and ((d.get('payload') or {}).get('item') or {}).get('type') == 'UserMessage' for d in lines)
    has_events = any(d.get('type') == 'event_msg' and (d.get('payload') or {}).get('type') == 'user_message' for d in lines)
    sid = str(meta.get('id') or meta.get('session_id') or Path(path).stem)[-8:]
    turns, langs, cur, tc, self_run = [], {}, None, {}, False

    def start(text, ts):
        nonlocal cur, self_run
        if SELF_MARK.search(text):
            self_run = True
        when = ex.parse_ts(ts or '')
        if not when or when < since or when >= until:
            cur = None
            return
        cur = {'session': sid, 'ts': when.isoformat()[:16], 'user': text[:3000], '_texts': []}
        if is_full_auto(tc):
            cur['autopilot'] = True
        turns.append(cur)
        lg = ex.turn_lang(text)
        if lg:
            langs[lg] = langs.get(lg, 0) + 1

    def add_cmd(cmd):
        nonlocal self_run
        if SELF_MARK.search(cmd):
            self_run = True
        if cur is not None and ex.GIT.search(cmd):
            cur.setdefault('actions', []).append('bash: ' + cmd[:140])

    for d in lines:
        typ, p = d.get('type'), d.get('payload') or {}
        if typ == 'turn_context':
            tc = p
            continue
        if typ == 'event_msg':
            et = p.get('type')
            if et == 'item_completed':
                it = p.get('item') or {}
                it_t = it.get('type')
                if it_t == 'UserMessage':
                    text = text_of(it.get('content'))
                    if text:
                        start(text, d.get('timestamp'))
                elif it_t == 'AgentMessage' and cur is not None:
                    t = text_of(it.get('content'))
                    if t:
                        cur['_texts'].append(t)
                elif it_t == 'CommandExecution':
                    add_cmd(command_of(it))
                elif it_t and it_t != 'AgentMessage' and SUBAGENT.search(f"{it_t} {it.get('tool', '')}") and cur is not None:
                    cur.setdefault('actions', []).append('subagent: ' + str(it.get('tool') or it_t)[:60])
            elif et == 'user_message' and not has_items:
                text = (p.get('message') or '').strip()
                if text and not INJECTED.match(text):
                    start(text, d.get('timestamp'))
            elif et == 'agent_message' and not has_items and cur is not None:
                if (p.get('message') or '').strip():
                    cur['_texts'].append(p['message'].strip())
            elif et == 'turn_aborted' and cur is not None:
                cur['interrupted'] = True
            continue
        if typ == 'response_item':
            pt = p.get('type')
            if pt == 'message' and not has_items and not has_events:
                text = text_of(p.get('content'))
                if p.get('role') == 'user' and text and not INJECTED.match(text):
                    start(text, d.get('timestamp'))
                elif p.get('role') == 'assistant' and text and cur is not None:
                    cur['_texts'].append(text)
            elif pt in ('function_call', 'custom_tool_call', 'local_shell_call') and not has_items:
                name = p.get('name') or pt
                if pt == 'local_shell_call':
                    add_cmd(command_of(p.get('action') or {}))
                elif name in ('exec_command', 'shell'):
                    try:
                        args = json.loads(p.get('arguments') or '{}')
                    except ValueError:
                        args = {}
                    c = args.get('cmd') or args.get('command') or ''
                    add_cmd(' '.join(c) if isinstance(c, list) else str(c))
                elif SUBAGENT.search(name) and cur is not None:
                    cur.setdefault('actions', []).append('subagent: ' + name[:60])
    if self_run:
        return [], {}, ep, 'think-intensity'
    for t in turns:
        if 'actions' in t:
            t['actions'] = t['actions'][:8]
    return turns, langs, ep, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--days', type=int, default=30)
    ap.add_argument('--since')
    ap.add_argument('--until')
    ap.add_argument('--include', help='regex on the project (cwd folder) name')
    ap.add_argument('--exclude', help='regex on the project (cwd folder) name')
    ap.add_argument('--codex-home', action='append', help='a .codex folder; repeatable [auto-detected]')
    ap.add_argument('--max-turns-per-project', type=int, default=0, help='keep the most recent N turns (0 = all)')
    ap.add_argument('--label', help='prefix project names with "<label>:" (extract_all.py uses this to tell agents apart)')
    a = ap.parse_args()

    now = datetime.now(timezone.utc)
    until = datetime.fromisoformat(a.until).replace(tzinfo=timezone.utc) + timedelta(days=1) if a.until else now
    since = datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since else until - timedelta(days=a.days)
    homes = codex_homes(a.codex_home)
    if not homes:
        sys.exit('No .codex folder found; pass --codex-home <path to .codex>')
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    manifest = {'since': since.date().isoformat(), 'until': (until - timedelta(seconds=1)).date().isoformat(),
                'projects': {}, 'created': now.isoformat(timespec='seconds'),
                'entrypoint_filter': {'only': [], 'skip': ['non-interactive']}, 'excluded_sessions': {},
                'agent': 'codex', 'sources': [str(h) for h in homes]}

    by_project, session_ep, session_lang = {}, {}, {}
    for f in rollout_files(homes):
        if os.path.getmtime(f) < since.timestamp():
            continue
        turns, langs, ep, skip = extract_session(f, since, until)
        if skip:
            manifest['excluded_sessions'][skip] = manifest['excluded_sessions'].get(skip, 0) + 1
            continue
        if not turns:
            continue
        meta = next((d.get('payload') or {} for d in read_lines(f) if d.get('type') == 'session_meta'), {})
        name = project_of(meta.get('cwd'))
        by_project.setdefault(name, []).extend(turns)
        session_ep[turns[0]['session']] = ep
        session_lang[turns[0]['session']] = langs
    for name in sorted(by_project):
        if a.include and not re.search(a.include, name):
            continue
        if a.exclude and re.search(a.exclude, name):
            continue
        ex.add_project(out, manifest, f'{a.label}:{name}' if a.label else name, by_project[name],
                       session_ep, session_lang, a.max_turns_per_project, default_ep='codex')
    ex.write_manifest(out, manifest)


if __name__ == '__main__':
    main()
