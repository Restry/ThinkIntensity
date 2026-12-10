#!/usr/bin/env python3
"""Extract user-authored turns from local Claude Code transcripts (terminal, VS Code extension and
other interactive front ends;
programmatic sdk-* sessions are skipped by default).

Reads <projects-dir>/<encoded-project>/*.jsonl (default ~/.claude/projects), keeps
what the user typed plus the context a rater needs, and writes one JSON file per
project plus manifest.json into --out.

Usage:
  extract.py --out DIR [--days 30 | --since YYYY-MM-DD [--until YYYY-MM-DD]]
             [--include REGEX] [--exclude REGEX] [--projects-dir PATH] [--label claude]
             [--skip-entrypoints sdk- | --entrypoints cli,claude-vscode]
             [--max-turns-per-project N]
"""
import argparse
import difflib
import glob
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

NOISE = ('<local-command', '<system-reminder', '<task-notification', 'Caveat:',
         '<bash-', '<user-prompt-submit-hook')
DROP_SLASH = {'clear', 'compact', 'model', 'exit', 'resume', 'config', 'status', 'cost', 'mcp',
              'context', 'help', 'fast', 'effort', 'rename', 'reload-plugins', 'reload-skills',
              'permissions', 'plugin', 'doctor', 'statusline', 'login', 'logout', 'theme'}
COMPACT = re.compile(r'^(This session is being continued|Summary:|<summary>|Analysis:)', re.I)
FLAG = re.compile(r'需要你|你决定|你定|要不要|是否要|注意|风险|不可逆|无法恢复|没有提交|未提交|没有推送|替代|'
                  r'改成了|删掉|删除了|去掉了|没做|未做|限制|代价|取舍|⚠|decide|risk|warning|note:|'
                  r'irreversible|instead|replaced|removed|skipped|trade-?off', re.I)
GIT = re.compile(r'git (commit|push|merge|reset|rebase|branch -D|filter|tag)|gh (repo|release|pr)|rm -rf')
SELF_MARK = re.compile(r'think-intensity:think-intensity|"skill":\s*"think-intensity')
# Where a session came from: cli = terminal, claude-vscode = VS Code extension, others for other
# interactive front ends (Desktop, JetBrains, …). sdk-* = programmatic calls (claude -p, Agent SDK)
# whose prompts a script wrote, so they are skipped by default.
DEFAULT_SKIP = 'sdk-'
# Context the VS Code extension attaches to a message on its own (open file, selection, diagnostics).
IDE_TAG = re.compile(r'<(ide_[a-z_]+)>(.*?)</\1>', re.S)
IDE_LABEL = {'ide_opened_file': '打开', 'ide_selection': '选中'}


def encode(path: str) -> str:
    """Claude Code encodes a project's cwd by replacing every non-alphanumeric char with '-'."""
    return re.sub(r'[^A-Za-z0-9]', '-', path)


def readable_name(dirname: str, home_prefix: str) -> str:
    name = dirname
    if name.startswith(home_prefix):
        name = name[len(home_prefix):]
    return name.strip('-') or dirname


def is_scratch(dirname: str) -> bool:
    return bool(re.match(r'^-(private-)?(var|tmp)-', dirname)) or 'scratchpad' in dirname or dirname.startswith('-private-')


def text_of(content):
    if isinstance(content, str):
        return content
    return ' '.join(b.get('text', '') for b in content or [] if isinstance(b, dict) and b.get('type') == 'text')


# Language of what the user typed, decided per turn and counted per session, so the report can
# default to the user's main language. Code, paths, URLs and IDE markers are ignored.
STOP = {'en': 'the and is are to of it this that with for please what how can you not do we',
        'es': 'el la que de y los las para con por una es como no lo del se',
        'fr': 'le la les et est pour une des que avec pas dans ce il je du',
        'de': 'der die das und ist nicht mit ein eine zu für auf ich es den sie',
        'pt': 'o a que de e para com não uma os é do da em um se'}
STOP = {k: set(v.split()) for k, v in STOP.items()}


def han_script(c):
    """'T' for a Traditional-only character (in Big5, not GB2312), 'S' for Simplified-only, '' otherwise."""
    def enc(cs):
        try:
            c.encode(cs); return True
        except UnicodeEncodeError:
            return False
    b, g = enc('big5'), enc('gb2312')
    return 'T' if b and not g else 'S' if g and not b else ''


def turn_lang(text):
    t = re.sub(r'```.*?```|`[^`\n]*`|https?://\S+|[~.]?/[\w./-]+|\[IDE [^\]]*\]', ' ', text, flags=re.S)
    han = len(re.findall(r'[\u4e00-\u9fff]', t))
    kana = len(re.findall(r'[\u3040-\u30ff]', t))
    hangul = len(re.findall(r'[\uac00-\ud7af]', t))
    words = [w.lower() for w in re.findall(r"[A-Za-zÀ-ÿ']+", t)]
    if kana >= 3 and kana * 4 >= han:
        return 'ja'
    if hangul >= 3 and hangul >= han:
        return 'ko'
    if han >= 2 and han * 2 >= len(words):      # Chinese with English technical terms is still Chinese
        sc = [han_script(c) for c in re.findall(r'[\u4e00-\u9fff]', t)]
        tr, si = sc.count('T'), sc.count('S')
        return 'zh-Hant' if tr > si else 'zh' if si > tr else 'zh*'   # zh* = can't tell which script
    if len(words) >= 3:
        hits = {k: sum(w in v for w in words) for k, v in STOP.items()}
        best = max(hits, key=hits.get)
        return best if hits[best] > hits['en'] else 'en'
    return None                                  # too short to tell ("ok", "y")


def strip_ide(c):
    """Replace IDE-attached blocks with a short marker: the user did not type them, but which file
    they had open or selected is a useful signal."""
    marks = []
    def sub(m):
        path = re.search(r'(/[^\s:]+|[A-Za-z]:\\[^\s:]+)', m.group(2))
        label = IDE_LABEL.get(m.group(1), m.group(1)[4:])
        mark = f"[IDE {label}: {Path(path.group(1)).name if path else '?'}]"
        if mark not in marks:
            marks.append(mark)
        return ''
    text = IDE_TAG.sub(sub, c).strip()
    return text, marks


def parse_ts(s):
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00'))
    except Exception:
        return None


def session_entrypoint(lines):
    for line in lines[:50]:
        m = re.search(r'"entrypoint":\s*"([^"]+)"', line)
        if m:
            return m.group(1)
    return 'cli'                                      # older transcripts have no entrypoint field


def wanted(ep, only, skip):
    if only:
        return ep in only
    return not any(ep.startswith(p) for p in skip)


def extract_session(path, since, until, only, skip):
    """Returns (turns, entrypoint); turns is None when the session is skipped."""
    turns, cur, askids, langs = [], None, set(), {}
    with open(path, errors='ignore') as fh:
        lines = fh.readlines()
    ep = session_entrypoint(lines)
    if not wanted(ep, only, skip):
        return None, (ep, {})
    if any(SELF_MARK.search(l) for l in lines):
        return None, (ep, {})                        # an earlier evaluation run: never rate it
    sid = Path(path).stem[:8]
    for line in lines:
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get('isSidechain') or not d.get('timestamp'):
            continue
        ts = parse_ts(d['timestamp'])
        if not ts or ts < since or ts >= until:
            continue
        if d.get('type') == 'user':
            c = d.get('message', {}).get('content')
            if isinstance(c, list) and any(isinstance(b, dict) and b.get('type') == 'tool_result' for b in c):
                for b in c:
                    if isinstance(b, dict) and b.get('type') == 'tool_result' and b.get('tool_use_id') in askids and cur:
                        rc = b.get('content')
                        rc = rc if isinstance(rc, str) else text_of(rc)
                        cur.setdefault('answers', []).append(rc.strip()[:3000])
                continue
            if d.get('isMeta') or d.get('isCompactSummary'):
                continue
            c = text_of(c).strip()
            if not c or c.startswith(NOISE) or COMPACT.match(c):
                continue
            if c.startswith('[Request interrupted'):
                if cur:
                    cur['interrupted'] = True
                continue
            m = re.search(r'<command-name>/?([^<]+)</command-name>', c)
            if m:
                name = m.group(1).strip()
                if name in DROP_SLASH:
                    continue
                a = re.search(r'<command-args>(.*?)</command-args>', c, re.S)
                c = f"/{name} {a.group(1).strip() if a else ''}".strip()
            c = re.sub(r'<system-reminder>.*?</system-reminder>', '', c, flags=re.S).strip()
            c, marks = strip_ide(c)
            if not c:
                continue                              # only IDE context, nothing typed
            if marks:
                c = c + '\n' + ' '.join(marks)
            cur = {'session': sid, 'ts': d['timestamp'][:16], 'user': c[:3000], '_texts': []}
            turns.append(cur)
            lg = turn_lang(c)
            if lg:
                langs[lg] = langs.get(lg, 0) + 1
        elif d.get('type') == 'assistant' and cur:
            for b in d.get('message', {}).get('content') or []:
                if not isinstance(b, dict):
                    continue
                if b.get('type') == 'text' and b.get('text', '').strip():
                    cur['_texts'].append(b['text'].strip())
                elif b.get('type') == 'tool_use':
                    n, i = b.get('name'), b.get('input') or {}
                    if n == 'Skill':
                        cur.setdefault('skills', []).append(i.get('skill'))
                    elif n == 'AskUserQuestion':
                        askids.add(b.get('id'))
                        qs = [{'q': q.get('question'), 'options': [o.get('label') for o in q.get('options', [])]}
                              for q in i.get('questions', [])]
                        cur.setdefault('asked', []).append(json.dumps(qs, ensure_ascii=False)[:1500])
                    elif n == 'Bash' and GIT.search(i.get('command', '')):
                        cur.setdefault('actions', []).append('bash: ' + i['command'][:140])
                    elif n in ('Agent', 'Task'):
                        cur.setdefault('actions', []).append('subagent: ' + str(i.get('description', ''))[:60])
    return turns, (ep, langs)


def finish(turns):
    for t in turns:
        tx = t.pop('_texts')
        if tx:
            t['claude_head'] = tx[0][:200]
            t['claude'] = tx[-1][-600:]
            seen = []
            for x in tx:
                for p in re.split(r'\n\s*\n', x):
                    p = p.strip()[:250]
                    if FLAG.search(p) and p not in seen:
                        seen.append(p)
            if seen:
                t['claude_flags'] = seen[:3]
        if 'actions' in t:
            t['actions'] = t['actions'][:8]
    for a, b in zip(turns, turns[1:]):
        if a['session'] != b['session'] or b['user'].startswith('/loop'):
            continue                                  # each /loop run is a separate verification round
        if difflib.SequenceMatcher(None, a['user'][:200], b['user'][:200]).ratio() > 0.6:
            b['revises_prev'] = ('重复' if a['user'].strip() == b['user'].strip()
                                 else '补充' if len(b['user']) - len(a['user']) > 12 else '纠正')
    return turns


def main_lang(projects):
    """Share of turns per language over the given projects; 'primary' is the report default."""
    n = {}
    for p in projects.values():
        for s in p['sessions'].values():
            for k, v in s.get('langs', {}).items():
                n[k] = n.get(k, 0) + v
    if 'zh*' in n:                               # undecided Chinese turns join the more common script
        k = 'zh-Hant' if n.get('zh-Hant', 0) > n.get('zh', 0) else 'zh'
        n[k] = n.get(k, 0) + n.pop('zh*')
    tot = sum(n.values())
    if not tot:
        return {'primary': 'en', 'shares': {}}
    shares = {k: round(v / tot, 2) for k, v in sorted(n.items(), key=lambda x: -x[1]) if v / tot >= .005}
    return {'primary': next(iter(shares)), 'shares': shares}


def _load_redact():
    import importlib.util
    spec = importlib.util.spec_from_file_location('ti_redact', Path(__file__).with_name('redact.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


_redact = _load_redact()


def add_project(out, manifest, name, turns, session_ep, session_lang, max_turns=0, default_ep='cli'):
    """Write one project's turns to <out>/<name>.json and record it in the manifest.
    Shared by every source extractor (Claude Code, GitHub Copilot, ...). Secrets in the text
    (tokens, keys, passwords, ...) are masked here, so no extractor writes them out."""
    if not turns:
        return
    turns.sort(key=lambda t: t['ts'])
    if max_turns:
        turns = turns[-max_turns:]
    finish(turns)
    turns, masked = _redact.redact_obj(turns)
    manifest['redacted'] = manifest.get('redacted', 0) + masked
    for i, t in enumerate(turns, 1):
        t['tid'] = f'{name}#{i:04d}'                   # globally unique: full project name + sequence
    fname = re.sub(r'[^A-Za-z0-9_.-]', '_', name) + '.json'
    (out / fname).write_text(json.dumps({'project': name, 'turns': turns}, ensure_ascii=False, separators=(',', ':')))
    sessions = {}
    for t in turns:
        s = sessions.setdefault(t['session'], {'first': t['ts'], 'last': t['ts'], 'turns': 0, 'chars': 0,
                                               'title': re.sub(r'\s+', ' ', t['user'])[:60],
                                               'entrypoint': session_ep.get(t['session'], default_ep),
                                               'langs': session_lang.get(t['session'], {})})
        s['last'] = t['ts']; s['turns'] += 1; s['chars'] += len(json.dumps(t, ensure_ascii=False))
    manifest['projects'][name] = {'file': fname, 'turns': len(turns),
                                  'chars': sum(s['chars'] for s in sessions.values()),
                                  'sessions': sessions}


def write_manifest(out, manifest):
    tot_t = sum(p['turns'] for p in manifest['projects'].values())
    tot_c = sum(p['chars'] for p in manifest['projects'].values())
    manifest['total_turns'], manifest['total_chars'] = tot_t, tot_c
    by_ep = {}
    for p in manifest['projects'].values():
        for s in p['sessions'].values():
            by_ep[s['entrypoint']] = by_ep.get(s['entrypoint'], 0) + s['turns']
    manifest['turns_by_entrypoint'] = by_ep
    manifest['lang'] = main_lang(manifest['projects'])
    manifest['est_tokens'] = int(tot_c * 1.15)          # rater reading + writing, observed ~1.1–1.2 tokens per char
    (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    manifest.setdefault('redacted', 0)
    print(json.dumps({k: manifest[k] for k in ('since', 'until', 'total_turns', 'total_chars', 'est_tokens',
                                               'turns_by_entrypoint', 'excluded_sessions', 'redacted', 'lang')},
                     ensure_ascii=False))
    for n, p in sorted(manifest['projects'].items(), key=lambda x: -x[1]['chars']):
        print(f"  {n}: {p['turns']} turns, {p['chars']} chars")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--days', type=int, default=30)
    ap.add_argument('--since')
    ap.add_argument('--until')
    ap.add_argument('--include', help='regex on the readable project name')
    ap.add_argument('--exclude', help='regex on the readable project name')
    ap.add_argument('--projects-dir', default=str(Path.home() / '.claude' / 'projects'))
    ap.add_argument('--skip-entrypoints', default=DEFAULT_SKIP,
                    help='comma-separated prefixes of session sources to skip [sdk-]; "" keeps all')
    ap.add_argument('--entrypoints', help='comma-separated allowlist (e.g. cli,claude-vscode); overrides --skip-entrypoints')
    ap.add_argument('--max-turns-per-project', type=int, default=0, help='keep the most recent N turns (0 = all)')
    ap.add_argument('--label', help='prefix project names with "<label>:" (extract_all.py uses this to tell agents apart)')
    a = ap.parse_args()

    now = datetime.now(timezone.utc)
    until = datetime.fromisoformat(a.until).replace(tzinfo=timezone.utc) + timedelta(days=1) if a.until else now
    since = datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since else until - timedelta(days=a.days)
    home_prefix = encode(str(Path.home())) + '-'
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    root = Path(a.projects_dir)
    if not root.is_dir():
        sys.exit(f'No transcripts found at {root}')

    only = {e.strip() for e in (a.entrypoints or '').split(',') if e.strip()}
    skip = [e.strip() for e in a.skip_entrypoints.split(',') if e.strip()]
    manifest = {'since': since.date().isoformat(), 'until': (until - timedelta(seconds=1)).date().isoformat(),
                'projects': {}, 'created': now.isoformat(timespec='seconds'),
                'entrypoint_filter': {'only': sorted(only), 'skip': skip}, 'excluded_sessions': {},
                'agent': 'claude-code'}
    session_ep, session_lang = {}, {}
    for pdir in sorted(p for p in root.iterdir() if p.is_dir()):
        if is_scratch(pdir.name):
            continue
        name = readable_name(pdir.name, home_prefix)
        if a.include and not re.search(a.include, name):
            continue
        if a.exclude and re.search(a.exclude, name):
            continue
        turns = []
        for f in glob.glob(str(pdir / '*.jsonl')):
            if os.path.getmtime(f) < since.timestamp():
                continue
            got, (ep, langs) = extract_session(f, since, until, only, skip)
            if got is None and not wanted(ep, only, skip):
                manifest['excluded_sessions'][ep] = manifest['excluded_sessions'].get(ep, 0) + 1
            if got:
                turns.extend(got)
                session_ep[got[0]['session']] = ep
                session_lang[got[0]['session']] = langs
        add_project(out, manifest, f'{a.label}:{name}' if a.label else name, turns, session_ep, session_lang,
                    a.max_turns_per_project)
    write_manifest(out, manifest)


if __name__ == '__main__':
    main()
