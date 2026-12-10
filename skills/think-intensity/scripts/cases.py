#!/usr/bin/env python3
"""Pick the example problems the report shows under 亮点与提升点, and hand them to a writer.

Two steps:
  1. select:  cases.py --summary S --batches B --results R --out cases.todo.json
     Picks, for each task group that needs judgment (中/高探索性), the clearest highlights
     (most U verdicts) and the clearest gaps (most N verdicts), and bundles each problem's
     verdicts with its transcript turns so a writer can retell what happened.
  2. check:   cases.py --check --todo cases.todo.json --cases cases.json
     Validates the writer's cases.json: one entry per picked id, with process / judgment / advice.

render.py --cases cases.json then shows the retold cases; without it the report falls back to
the raters' one-line reasons.
"""
import argparse
import json
import sys
from pathlib import Path

GROUPS = ['中探索性', '高探索性']
PER_GROUP = {'good': 2, 'bad': 2}
TURN_KEYS = ('tid', 'ts', 'user', 'claude_head', 'claude', 'claude_flags', 'asked', 'answers', 'actions', 'skills', 'autopilot')
CLIP = 1200


def score(it):
    xs = [{'U': 1, 'F': .6, 'N': 0}.get(it['stages'][s]['v']) for s in ('②', '③', '④', '⑤')]
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def count(it, v):
    return sum(1 for x in it['stages'].values() if x['v'] == v)


def pick(items, mode, n, taken):
    if mode == 'good':
        pool = [i for i in items if count(i, 'U') >= 2]
        pool.sort(key=lambda i: (-count(i, 'U'), -(score(i) or 0), -len(i.get('trunk') or [])))
    else:
        pool = [i for i in items if count(i, 'N') >= 1]
        pool.sort(key=lambda i: (-count(i, 'N'), score(i) if score(i) is not None else 1, -len(i.get('trunk') or [])))
    out, projs = [], set()
    for prefer_new_project in (True, False):  # spread examples across projects when possible
        for i in pool:
            if len(out) >= n:
                break
            if i['id'] in taken or (prefer_new_project and i['project'] in projs):
                continue
            out.append(i)
            taken.add(i['id'])
            projs.add(i['project'])
    return out


def clip(v):
    if isinstance(v, str) and len(v) > CLIP:
        return v[:CLIP // 2] + ' …[省略]… ' + v[-CLIP // 2:]
    return v


def select(a):
    S = json.loads(Path(a.summary).read_text())
    turn_ids = {}
    for f in sorted(Path(a.results).glob('*.result.json')):
        for tid, ids in (json.loads(f.read_text()).get('turn_map') or {}).items():
            for pid in ids:
                turn_ids.setdefault(pid, []).append(tid)
    turns = {}
    for f in sorted(Path(a.batches).glob('b*.json')):
        for proj, ts in json.loads(f.read_text()).items():
            for t in ts:
                turns[t['tid']] = t
    taken, out = set(), []
    for g in GROUPS:
        items = [i for i in S.get('items', []) if i['group'] == g]
        for mode in ('good', 'bad'):
            for it in pick(items, mode, PER_GROUP[mode], taken):
                tids = sorted(set(turn_ids.get(it['id'], [])))
                out.append({'id': it['id'], 'mode': mode, 'group': g, 'project': it['project'], 'title': it['title'],
                            'trunk': it.get('trunk') or [], 'stages': it['stages'], 'per_trunk': it.get('per_trunk') or [],
                            'note': it.get('note', ''),
                            'turns': [{k: clip(turns[t].get(k)) for k in TURN_KEYS if turns[t].get(k)} for t in tids if t in turns]})
    Path(a.out).write_text(json.dumps({'lang': S.get('lang', 'zh'), 'cases': out}, ensure_ascii=False, indent=1))
    print(f"{len(out)} cases -> {a.out}")
    for c in out:
        print(f"  {c['mode']:4} {c['group']} {c['id']} ({len(c['turns'])} turns) {c['title']}")


def check(a):
    todo = json.loads(Path(a.todo).read_text())['cases']
    got = json.loads(Path(a.cases).read_text())
    errs = []
    cases = got.get('cases') if isinstance(got, dict) else None
    if not isinstance(cases, dict):
        errs.append('top level must be {"lang": ..., "cases": {id: {...}}}')
        cases = {}
    for c in todo:
        x = cases.get(c['id'])
        if not x:
            errs.append(f"{c['id']}: missing")
            continue
        p = x.get('process')
        if not (isinstance(p, list) and 2 <= len(p) <= 6 and all(isinstance(s, str) and s.strip() for s in p)):
            errs.append(f"{c['id']}: process must be a list of 2–6 non-empty steps")
        for k in ('judgment', 'advice'):
            if not (isinstance(x.get(k), str) and x[k].strip()):
                errs.append(f"{c['id']}: {k} missing")
        if x.get('mode') != c['mode']:
            errs.append(f"{c['id']}: mode must be {c['mode']}")
    extra = set(cases) - {c['id'] for c in todo}
    if extra:
        errs.append(f"unknown ids: {', '.join(sorted(extra))}")
    for e in errs:
        print('ERROR', e)
    print(f"{len(todo)} cases, {len(errs)} errors")
    sys.exit(1 if errs else 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--summary')
    ap.add_argument('--batches')
    ap.add_argument('--results')
    ap.add_argument('--out')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--todo')
    ap.add_argument('--cases')
    a = ap.parse_args()
    if a.check:
        check(a)
    else:
        select(a)


if __name__ == '__main__':
    main()
