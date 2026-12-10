#!/usr/bin/env python3
"""Extract several agents' transcripts into one data folder.

Runs each chosen agent's extractor (see agents.py) with --label, so project names read
"<label>:<project>" (e.g. "copilot:my-app"), then merges the project files and manifests
into --out. select.py, batch.py and every later step work on the result unchanged, and
aggregate.py scores each agent separately as well as together.

Usage:
  extract_all.py --out DIR [--agents claude,copilot | --agents all]
                 [--days 30 | --since YYYY-MM-DD [--until YYYY-MM-DD]]
                 [--include REGEX] [--exclude REGEX] [--max-turns-per-project N]
                 [--source LABEL=PATH ...]
`--agents all` (the default) takes every supported agent that detect.py finds with
sessions in the period.
"""
import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ag = load('ti_agents', 'agents.py')
det = load('ti_detect', 'detect.py')
ex = load('ti_extract', 'extract.py')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--agents', default='all', help='comma-separated ids or labels from detect.py, or "all"')
    ap.add_argument('--days', type=int, default=30)
    ap.add_argument('--since')
    ap.add_argument('--until')
    ap.add_argument('--include')
    ap.add_argument('--exclude')
    ap.add_argument('--max-turns-per-project', type=int, default=0)
    ap.add_argument('--source', action='append', default=[], metavar='LABEL=PATH',
                    help='custom transcript location for one agent, e.g. copilot=/path/to/Code/User; repeatable')
    a = ap.parse_args()

    if a.agents.strip() == 'all':
        now = datetime.now(timezone.utc)
        until = datetime.fromisoformat(a.until).replace(tzinfo=timezone.utc) + timedelta(days=1) if a.until else now
        since = datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since else until - timedelta(days=a.days)
        chosen = [ag.lookup(r['id']) for r in det.detect(since) if r['supported'] and r['recent']]
    else:
        chosen = []
        for k in (x.strip() for x in a.agents.split(',') if x.strip()):
            entry = ag.lookup(k)
            if not entry:
                sys.exit(f'Unknown agent "{k}". Known: ' + ', '.join(x['label'] for x in ag.AGENTS))
            if not entry['extractor']:
                sys.exit(f'{entry["name"]} is detected but not supported yet (no extractor).')
            chosen.append(entry)
    if not chosen:
        sys.exit('No supported agent with sessions in the period. Run detect.py to see what is on this machine.')

    custom = {}
    for item in a.source:
        lab, _, path = item.partition('=')
        entry = ag.lookup(lab.strip())
        if not entry or not path:
            sys.exit(f'--source expects LABEL=PATH with a known label, got "{item}"')
        custom.setdefault(entry['label'], []).append(path)

    out = Path(a.out)
    parts = out / '.parts'
    if parts.exists():
        shutil.rmtree(parts)
    common = []
    for opt in ('days', 'since', 'until', 'include', 'exclude', 'max_turns_per_project'):
        v = getattr(a, opt)
        if v not in (None, 0, ''):
            common += ['--' + opt.replace('_', '-'), str(v)]

    merged = None
    agents_meta = []
    for entry in chosen:
        dst = parts / entry['label']
        cmd = [sys.executable, '-I', str(HERE / entry['extractor']), '--out', str(dst), '--label', entry['label'], *common]
        paths = custom.get(entry['label'], [])
        if entry['extractor'] == 'extract.py':
            paths = paths[-1:]                       # extract.py reads a single projects folder
        for path in paths:
            cmd += [entry['home_opt'], path]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(f'[{entry["label"]}] extractor failed, skipped:\n{r.stderr.strip()[-800:]}', file=sys.stderr)
            continue
        m = json.loads((dst / 'manifest.json').read_text())
        if merged is None:
            merged = {k: m[k] for k in ('since', 'until', 'created')}
            merged.update({'projects': {}, 'excluded_sessions': {}, 'entrypoint_filter': {}, 'sources': {}})
        for name, p in m['projects'].items():
            out.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dst / p['file'], out / p['file'])
            merged['projects'][name] = p
        for k, v in m.get('excluded_sessions', {}).items():
            merged['excluded_sessions'][f"{entry['label']}:{k}"] = v
        merged['entrypoint_filter'][entry['label']] = m.get('entrypoint_filter')
        merged['redacted'] = merged.get('redacted', 0) + m.get('redacted', 0)
        merged['sources'][entry['label']] = m.get('sources') or custom.get(entry['label']) or [entry['where']]
        agents_meta.append({'id': entry['id'], 'label': entry['label'], 'name': entry['name'],
                            'turns': m.get('total_turns', 0), 'projects': len(m['projects'])})
    if merged is None:
        sys.exit('Every extractor failed; see the messages above.')
    merged['agents'] = agents_meta
    merged['agent'] = agents_meta[0]['id'] if len(agents_meta) == 1 else 'multi'
    shutil.rmtree(parts, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    for x in agents_meta:
        print(f"[{x['label']}] {x['name']}: {x['turns']} turns in {x['projects']} projects")
    ex.write_manifest(out, merged)


if __name__ == '__main__':
    main()
