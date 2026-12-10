#!/usr/bin/env python3
"""List the AI coding agents that have local session transcripts on this machine.

For each agent in agents.py: how many session files exist, how many changed in the period,
the newest date, and whether Think Intensity can rate it yet.

Usage: detect.py [--days 30 | --since YYYY-MM-DD] [--json]
"""
import argparse
import importlib.util
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

_spec = importlib.util.spec_from_file_location('ti_agents', Path(__file__).with_name('agents.py'))
ag = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ag)


def detect(since):
    rows = []
    for a in ag.AGENTS:
        try:
            files = a['find']()
        except Exception as e:                       # a broken store must not hide the others
            files, err = [], str(e)
        else:
            err = None
        mt = []
        for f in files:
            try:
                mt.append(os.path.getmtime(f))
            except OSError:
                pass
        recent = sum(t >= since.timestamp() for t in mt)
        rows.append({'id': a['id'], 'label': a['label'], 'name': a['name'],
                     'supported': bool(a['extractor']), 'found': bool(files),
                     'files': len(files), 'recent': recent,
                     'newest': datetime.fromtimestamp(max(mt)).date().isoformat() if mt else None,
                     'where': a['where'], **({'error': err} if err else {})})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--days', type=int, default=30)
    ap.add_argument('--since')
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    since = datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since else now - timedelta(days=a.days)
    rows = detect(since)
    if a.json:
        print(json.dumps({'since': since.date().isoformat(), 'agents': rows}, ensure_ascii=False, indent=1))
        return
    print(f'since {since.date().isoformat()}')
    print(f"  {'agent':<26} {'label':<12} {'recent':>6} {'files':>6}  {'newest':<10}  status")
    for r in rows:
        status = ('ready' if r['recent'] else 'ready, nothing in period') if r['supported'] and r['found'] else \
                 ('found, not supported yet' if r['found'] else 'not found')
        print(f"  {r['name']:<26} {r['label']:<12} {r['recent']:>6} {r['files']:>6}  {r['newest'] or '-':<10}  {status}")
    ready = [r['label'] for r in rows if r['supported'] and r['recent']]
    print('ratable: ' + (','.join(ready) if ready else '(none)'))


if __name__ == '__main__':
    main()
