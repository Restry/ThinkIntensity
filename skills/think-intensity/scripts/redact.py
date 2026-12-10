#!/usr/bin/env python3
"""Mask secrets in extracted transcript text before anyone reads it.

Patterns follow the public rule sets of secret scanners such as gitleaks and
detect-secrets: provider token formats, private keys, credentials in URLs and
connection strings, JWTs, bearer tokens, `key = value` assignments of secret-looking
names, and long high-entropy strings. Each match becomes `[REDACTED:<kind>]`.

extract.py's add_project() runs every turn through redact_obj(), so all extractors
write masked data. Run it by hand to mask an existing run in place:
  redact.py FILE_OR_DIR [...]     (rewrites every *.json under the given paths)
"""
import json
import math
import re
import sys
from pathlib import Path

RULES = [
    ('private-key', re.compile(r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|$)', re.S)),
    ('aws-key', re.compile(r'\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b')),
    ('github-token', re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,})\b')),
    ('gitlab-token', re.compile(r'\bglpat-[A-Za-z0-9_-]{20,}\b')),
    ('anthropic-key', re.compile(r'\bsk-ant-[A-Za-z0-9_-]{20,}')),
    ('openai-key', re.compile(r'\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}')),
    ('google-key', re.compile(r'\bAIza[0-9A-Za-z_-]{35}\b')),
    ('google-oauth', re.compile(r'\bya29\.[0-9A-Za-z_-]{20,}')),
    ('slack-token', re.compile(r'\bxox[abposr]-[A-Za-z0-9-]{10,}')),
    ('slack-webhook', re.compile(r'https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+')),
    ('stripe-key', re.compile(r'\b(?:sk|rk|pk)_(?:live|test)_[0-9A-Za-z]{20,}\b')),
    ('npm-token', re.compile(r'\bnpm_[A-Za-z0-9]{36}\b')),
    ('hf-token', re.compile(r'\bhf_[A-Za-z0-9]{30,}\b')),
    ('feishu-token', re.compile(r'\b[tu]-[A-Za-z0-9._-]{30,}')),
    ('jwt', re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}')),
    ('azure-key', re.compile(r'(?i)\b(AccountKey|SharedAccessKey|SharedAccessSignature|sig)=([A-Za-z0-9+/%=_-]{16,})')),
    ('conn-password', re.compile(r'(?i)\b(Password|Pwd)=([^;\s"\']{4,})')),
    ('url-credentials', re.compile(r'(?i)\b([a-z][a-z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@')),
    ('bearer', re.compile(r'(?i)\b(bearer|token)\s+([A-Za-z0-9._~+/-]{20,}=*)')),
    ('assignment', re.compile(
        r'(?i)\b([A-Za-z0-9_.-]*(?:api[_-]?key|apikey|secret|token|password|passwd|pwd|access[_-]?key|'
        r'client[_-]?secret|app[_-]?secret|private[_-]?key|credential|auth[_-]?key)[A-Za-z0-9_.-]*)'
        r'(["\']?\s*[:=]\s*["\']?)([^\s"\',;}{)]{8,})')),
]
LONG = re.compile(r'[A-Za-z0-9+_=-]{40,}')
SAFE_VALUE = re.compile(r'^(?:\[REDACTED:[a-z-]+\]|\$\{?[A-Za-z_]+\}?|<[^>]+>|\*+|x+|true|false|null|none|undefined)$', re.I)


def entropy(s):
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in (s.count(ch) for ch in set(s)))


def _long(m):
    s = m.group(0)
    kinds = sum(bool(re.search(p, s)) for p in (r'[a-z]', r'[A-Z]', r'\d'))
    if kinds == 3 and entropy(s) >= 4.2 and not re.fullmatch(r'[0-9a-f]+', s):   # hex = commit SHAs, keep
        return '[REDACTED:high-entropy]'
    return s


def redact(text):
    """Return (masked text, number of replacements)."""
    if not isinstance(text, str) or not text:
        return text, 0
    n = 0
    for kind, rx in RULES:
        def sub(m, kind=kind):
            nonlocal n
            if kind in ('azure-key', 'conn-password', 'bearer'):
                if SAFE_VALUE.match(m.group(2)):
                    return m.group(0)
                n += 1
                return f'{m.group(1)}={"[REDACTED:" + kind + "]"}' if kind != 'bearer' else f'{m.group(1)} [REDACTED:{kind}]'
            if kind == 'url-credentials':
                n += 1
                return f'{m.group(1)}[REDACTED:{kind}]@'
            if kind == 'assignment':
                if SAFE_VALUE.match(m.group(3)) or m.group(3).startswith('[REDACTED'):
                    return m.group(0)
                n += 1
                return f'{m.group(1)}{m.group(2)}[REDACTED:secret]'
            n += 1
            return f'[REDACTED:{kind}]'
        text = rx.sub(sub, text)
    before = text
    text = LONG.sub(_long, text)
    n += text.count('[REDACTED:high-entropy]') - before.count('[REDACTED:high-entropy]')
    return text, n


def redact_obj(o):
    """Mask every string inside a JSON-like object. Returns (object, replacements)."""
    if isinstance(o, str):
        return redact(o)
    if isinstance(o, list):
        out, n = [], 0
        for x in o:
            y, k = redact_obj(x); out.append(y); n += k
        return out, n
    if isinstance(o, dict):
        out, n = {}, 0
        for key, v in o.items():
            if key in ('tid', 'session', 'ts', 'id'):    # identifiers the scripts match on
                out[key] = v
                continue
            y, k = redact_obj(v); out[key] = y; n += k
        return out, n
    return o, 0


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    total = 0
    for arg in sys.argv[1:]:
        p = Path(arg)
        files = [p] if p.is_file() else sorted(p.rglob('*.json'))
        for f in files:
            if f.name in ('manifest.json', 'index.json') or f.name.endswith('.result.json'):
                continue
            data = json.loads(f.read_text())
            masked, n = redact_obj(data)
            if n:
                f.write_text(json.dumps(masked, ensure_ascii=False, separators=(',', ':')))
                print(f'{f}: {n} masked')
                total += n
    print(f'total masked: {total}')


if __name__ == '__main__':
    main()
