#!/usr/bin/env python3
"""Aggregate rater results into summary.json.

Computes the five dimensions (weighted by demand: 低1 中2 高3), the total out of 100
(fixed budgets per group 低 1 : 中 2 : 高 3), attitudes, the reliance spectrum per task group, per-project scores, evidence cases, and — when a re-rating
file is given — inter-rater agreement. Several --results dirs can be merged (e.g. one
per machine).

Usage: aggregate.py --results DIR [--results DIR2 …] --out summary.json
                    [--rerate rerate.result.json] [--manifest manifest.json …]
"""
import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

RUBRIC_VERSION = '4.6'
MIN_N = 3  # a dimension needs at least this many problems to count toward the total
W = {'低': 1, '中': 2, '高': 3}
# the total is a weighted sum: each group owns a fixed share of 100 in proportion to W
BUDGET = {'低探索性': 100 / 6, '中探索性': 200 / 6, '高探索性': 300 / 6}
V = {'U': 1.0, 'F': 0.6, 'N': 0.0}
ST = ['①', '②', '③', '④', '⑤']
DIM = {'①': '意图清晰', '②': '独立判断', '③': '验证', '④': '理解', '⑤': '担当与标准'}
FEATURES = ['不确定性', '主干决定数', '后果', '新颖度', '冲突']
ATT = {'T1': '求真', 'T2': '开放', 'T3': '好奇', 'T4': '独立', 'T5': '审慎'}


def stage_val(p, s):
    if s in ('②', '④') and p['demand']['level'] == '高':
        pt = [V[x[s]] for x in p.get('per_trunk', []) if x.get(s) in V]
        if pt:
            return sum(pt) / len(pt)
    v = p['stages'].get(s, {}).get('v')
    return V.get(v)


def dims(ps):
    out = {}
    for s in ST:
        num = den = 0.0; n = 0
        for p in ps:
            val = stage_val(p, s)
            if val is None:
                continue
            k = 0.5 if p['stages'][s].get('shared') else 1.0
            w = W[p['demand']['level']] * k
            num += w * val; den += w; n += 1
        out[DIM[s]] = {'score': round(num / den * 10, 1) if den else None, 'n': n}
    return out


def perf(d):
    """How well a group did, 0–1: mean of its dimensions with at least MIN_N problems; None if none qualify."""
    xs = [v['score'] for v in d.values() if v['score'] is not None and v['n'] >= MIN_N]
    return sum(xs) / len(xs) / 10 if xs else None


def mean_core(d):
    xs = [d[k]['score'] for k in ('独立判断', '验证', '理解', '担当与标准') if d[k]['score'] is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


def group_of(p):
    lv = p['demand']['level']
    if lv == '低':
        return '低探索性'
    if lv == '中':
        return '中探索性'
    return '高探索性'


def flag(p, k):
    return bool((p.get(k) or {}).get('v'))


def state(group, ps, d):
    n = len(ps)
    over = sum(flag(p, 'overcontrol') for p in ps) / n if n else 0
    collab = sum(flag(p, 'collab') for p in ps) / n if n else 0
    if group == '低探索性':
        if over >= 0.25:
            return '过度把控'
        return '卸载' if (d['意图清晰']['score'] or 0) >= 8 else '依从'
    m = mean_core(d)
    if m is None:
        return '—'
    if m >= 8:
        return '协作增强' if collab >= 0.25 else '卸载'
    return '依从' if m >= 5 else '投降'


def group_stats(ps_all):
    """Per-group scores and the total out of 100 for a set of problems."""
    groups = defaultdict(list)
    for p in ps_all:
        groups[group_of(p)].append(p)
    G = []
    for g in ['低探索性', '中探索性', '高探索性']:
        ps = groups.get(g, [])
        if not ps:
            continue
        d = dims(ps)
        pf = perf(d)
        G.append({'group': g, 'n': len(ps), 'dims': d, 'mean': mean_core(d), 'state': state(g, ps, d),
                  'budget': round(BUDGET[g], 1), 'perf': None if pf is None else round(pf, 3),
                  'points': round(BUDGET[g] * (pf or 0), 1),
                  'collab': round(sum(flag(p, 'collab') for p in ps) / len(ps), 2),
                  'overcontrol': round(sum(flag(p, 'overcontrol') for p in ps) / len(ps), 2)})
    # total out of 100 = sum of group points; a group with no problems (or too little evidence) adds 0
    return G, round(sum(g['points'] for g in G), 1)


def agent_breakdown(problems, turn_maps, manifests):
    """Score each agent separately. A problem's agent is the "<label>:" prefix of its project
    (set by extract_all.py), else of the turns mapped to it; runs made with a single extractor
    take the manifest's agent."""
    known = {}
    for m in manifests:
        for x in m.get('agents') or []:
            known[x['label']] = x
        if m.get('agent') and m['agent'] != 'multi' and not m.get('agents'):
            lab = {'claude-code': 'claude', 'github-copilot': 'copilot'}.get(m['agent'], m['agent'])
            known.setdefault(lab, {'id': m['agent'], 'label': lab, 'name': m['agent']})
    if not known:
        known['claude'] = {'id': 'claude-code', 'label': 'claude', 'name': 'Claude Code'}   # runs from before agents existed
    tid_of = defaultdict(list)
    for tm in turn_maps:
        for tid, pids in (tm or {}).items():
            for pid in pids:
                tid_of[pid].append(tid)

    def label(p):
        for name in [p.get('project') or ''] + tid_of.get(p['id'], []):
            if ':' in name and name.split(':', 1)[0] in known:
                return name.split(':', 1)[0]
        return next(iter(known)) if len(known) == 1 else '?'
    by = defaultdict(list)
    for p in problems:
        by[label(p)].append(p)
    out = []
    for lab, ps in sorted(by.items(), key=lambda x: -len(x[1])):
        G, total = group_stats(ps)
        info = known.get(lab, {'id': lab, 'label': lab, 'name': lab})
        out.append({'id': info['id'], 'label': lab, 'name': info['name'], 'n': len(ps), 'total': total,
                    'dims': dims(ps), 'groups': [{k: g[k] for k in ('group', 'n', 'state', 'points', 'budget', 'mean')}
                                                 for g in G]})
    return out


def span(manifests):
    days = [d for m in manifests for p in (m.get('projects') or {}).values()
            for s in (p.get('sessions') or {}).values() for d in (s.get('first'), s.get('last')) if d]
    return {'first': min(days)[:10], 'last': max(days)[:10]} if days else None


def case(p):
    return {'id': p['id'], 'project': p.get('project'), 'title': p.get('title'), 'level': p['demand']['level'],
            'note': p.get('note', ''),
            'stages': {s: p['stages'][s].get('v') for s in ST},
            'evidence': [{'stage': s, 'why': p['stages'][s].get('why', ''), 'quote': p['stages'][s].get('quote', '')}
                         for s in ST if p['stages'][s].get('v') not in (None, 'NA')],
            'per_trunk': p.get('per_trunk', [])}


def item(p):
    dm = p['demand']
    return {'id': p['id'], 'project': p.get('project'), 'title': p.get('title'), 'level': dm['level'],
            'group': group_of(p),
            'features': {k: dm.get(k) for k in FEATURES}, 'trunk': p.get('trunk_decisions', []),
            'stages': {s: {k: p['stages'].get(s, {}).get(k, '') for k in ('v', 'why', 'quote')} for s in ST},
            'per_trunk': p.get('per_trunk', []), 'collab': flag(p, 'collab'), 'confirm_use': flag(p, 'confirm_use'),
            'overcontrol': flag(p, 'overcontrol'), 'note': p.get('note', '')}


def agreement(orig, rer):
    A = {p['id']: p for p in orig}
    pairs = [(A[p['id']], p) for p in rer if p['id'] in A]
    if not pairs:
        return None
    lv = '低中高'
    out = {'n': len(pairs),
           'demand_exact': round(sum(a['demand']['level'] == b['demand']['level'] for a, b in pairs) / len(pairs), 2),
           'demand_within_one': round(sum(abs(lv.index(a['demand']['level']) - lv.index(b['demand']['level'])) <= 1
                                          for a, b in pairs) / len(pairs), 2),
           'stages': {}}
    for s in ST:
        both = [(stage_val(a, s), stage_val(b, s)) for a, b in pairs]
        both = [(x, y) for x, y in both if x is not None and y is not None]
        if not both:
            continue
        out['stages'][DIM[s]] = {
            'n': len(both),
            'exact': round(sum(abs(x - y) < 0.01 for x, y in both) / len(both), 2),
            'within_one': round(sum(abs(x - y) <= 0.41 for x, y in both) / len(both), 2),
            'mean_orig': round(sum(x for x, _ in both) / len(both) * 10, 1),
            'mean_rerate': round(sum(y for _, y in both) / len(both) * 10, 1)}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--results', action='append', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--rerate')
    ap.add_argument('--manifest', action='append', default=[])
    a = ap.parse_args()

    problems, att, turn_maps = [], defaultdict(list), []
    meta = {'rubric': set(), 'model': set(), 'lang': set()}
    for d in a.results:
        for rf in sorted(Path(d).glob('b*.result.json')):
            r = json.loads(rf.read_text())
            tag = f'{Path(d).name}/{rf.name.split(".")[0]}'
            for p in r['problems']:
                p['_batch'] = tag
            problems += r['problems']
            turn_maps.append(r.get('turn_map'))
            for k, v in r.get('T', {}).items():
                if isinstance(v.get('score'), (int, float)):
                    att[k].append((v['score'], len(r['problems']), v.get('reason', ''), v.get('evidence', [])))
            meta['rubric'].add(r.get('rubric_version', '?'))
            meta['model'].add(r.get('rater_model', '?'))
            meta['lang'].add(r.get('lang') or 'zh')      # results from before the lang field were written in Chinese
    if not problems:
        raise SystemExit('no results found')

    D = dims(problems)
    G, total = group_stats(problems)
    manifests = [json.loads(Path(m).read_text()) for m in a.manifest]
    AG = agent_breakdown(problems, turn_maps, manifests)
    by_proj = defaultdict(list)
    for p in problems:
        by_proj[p.get('project', '?')].append(p)
    P = []
    for k, v in sorted(by_proj.items(), key=lambda x: -len(x[1])):
        d = dims(v)
        P.append({'project': k, 'n': len(v), 'high': sum(p['demand']['level'] == '高' for p in v),
                  'levels': dict(Counter(p['demand']['level'] for p in v)), 'dims': d, 'mean': mean_core(d)})
    T = {k: {'name': ATT[k], 'score': round(sum(x[0] * x[1] for x in v) / sum(x[1] for x in v), 2),
             'min': min(x[0] for x in v), 'max': max(x[0] for x in v),
             'reasons': [{'reason': x[2], 'evidence': x[3]} for x in v if x[2]]} for k, v in sorted(att.items())}

    def score(p):
        xs = [stage_val(p, s) for s in ST[1:]]
        xs = [x for x in xs if x is not None]
        return sum(xs) / len(xs) if xs else None
    hi = [p for p in problems if p['demand']['level'] in ('中', '高') and score(p) is not None]
    strong = sorted([p for p in hi if score(p) >= 0.9], key=lambda p: (-W[p['demand']['level']], -len(p.get('per_trunk', []))))[:3]
    weak = sorted([p for p in hi if score(p) <= 0.3], key=lambda p: (-W[p['demand']['level']], score(p)))[:3]

    summary = {
        'rubric_version': sorted(meta['rubric']), 'rater_model': sorted(meta['model']),
        'comparable': len(meta['rubric']) == 1 and len(meta['model']) == 1,
        'lang': sorted(meta['lang'])[0] if len(meta['lang']) == 1 else None, 'text_langs': sorted(meta['lang']),
        'scope': [m | {'projects': None} for m in manifests],
        # when the rated conversations actually happened (the scope holds the requested window)
        'span': span(manifests),
        'problems': len(problems), 'demand': dict(Counter(p['demand']['level'] for p in problems)),
        'dims': D, 'total': total, 'total_max': 100, 'min_n': MIN_N,
        'groups': G, 'agents': AG, 'attitude': T, 'projects': P,
        'confirm_use_rate': round(sum(flag(p, 'confirm_use') for p in problems) / len(problems), 3),
        'cases': {'strong': [case(p) for p in strong], 'weak': [case(p) for p in weak]},
        'items': [item(p) for p in problems],
        'unclosed': [{'id': p['id'], 'title': p.get('title')} for p in problems
                     if p['stages']['⑤'].get('v') == 'N' and re.search(r'放弃|abandon|gave up|give up', p['stages']['⑤'].get('why', ''), re.I)][:10],
    }
    if a.rerate:
        summary['agreement'] = agreement(problems, json.loads(Path(a.rerate).read_text())['problems'])
    Path(a.out).write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(f'{len(problems)} problems · total {total}/100 · text lang {"/".join(sorted(meta["lang"]))}')
    for g in G:
        print(f"  {g['group']}: n={g['n']} points={g['points']}/{g['budget']} mean={g['mean']} collab={g['collab']} -> {g['state']}")
    if len(AG) > 1:
        for x in AG:
            print(f"  [{x['label']}] {x['name']}: n={x['n']} total={x['total']}/100 " +
                  ' '.join(f"{g['group']}={g['state']}" for g in x['groups']))
    if summary.get('agreement'):
        ag = summary['agreement']
        print(f"  agreement n={ag['n']} demand={ag['demand_exact']} " +
              ' '.join(f"{k}={v['exact']}/{v['within_one']}" for k, v in ag['stages'].items()))


if __name__ == '__main__':
    main()
