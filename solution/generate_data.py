"""
Generates all example and target trace JSON files for the critical-path task.
Run: python3 solution/generate_data.py
Outputs land in environment/data/
"""
import json
import math
import os
from collections import defaultdict
from pathlib import Path

# ── Canonical algorithm (same logic as solve.py and test_outputs.py) ─────────

def interval_union_length(intervals):
    if not intervals:
        return 0
    intervals = sorted(intervals)
    total = 0
    cs, ce = intervals[0]
    for s, e in intervals[1:]:
        if s <= ce:
            ce = max(ce, e)
        else:
            total += ce - cs
            cs, ce = s, e
    total += ce - cs
    return total


def analyze_trace(spans):
    by_id = {s['span_id']: dict(s) for s in spans}
    children = defaultdict(list)
    roots = []
    for s in spans:
        pid = s.get('parent_span_id')
        if pid and pid in by_id:
            children[pid].append(s['span_id'])
        else:
            roots.append(s['span_id'])
    for pid in children:
        children[pid].sort()

    assert roots, "No root span"
    root_id = sorted(roots)[0]  # lex-smallest root if multiple

    # RPC-midpoint skew correction (top-down BFS)
    queue = [root_id]
    while queue:
        sid = queue.pop(0)
        span = by_id[sid]
        sk = span.get('tags', {}).get('span.kind', '')
        for cid in children[sid]:
            child = by_id[cid]
            ck = child.get('tags', {}).get('span.kind', '')
            if sk == 'CLIENT' and ck == 'SERVER':
                client_mid = (span['start_time_us'] + span['end_time_us']) / 2
                server_mid = (child['start_time_us'] + child['end_time_us']) / 2
                offset = int(client_mid - server_mid)
                sub = [cid]
                while sub:
                    nid = sub.pop()
                    by_id[nid]['start_time_us'] += offset
                    by_id[nid]['end_time_us'] += offset
                    sub.extend(children[nid])
            queue.append(cid)

    # Critical path (last-finishing child, tie-break lex-smaller span_id)
    critical_path = []
    cur = root_id
    while True:
        critical_path.append(cur)
        kids = children[cur]
        if not kids:
            break
        cur = sorted(kids, key=lambda x: (-by_id[x]['end_time_us'], x))[0]

    # Self-times and aggregation
    svc_us = defaultdict(int)
    total_us = 0
    for sid in critical_path:
        sp = by_id[sid]
        dur = sp['end_time_us'] - sp['start_time_us']
        kids = children[sid]
        covered = interval_union_length(
            [(by_id[c]['start_time_us'], by_id[c]['end_time_us']) for c in kids]
        )
        st = max(0, dur - covered)
        svc_us[sp['service_name']] += st
        total_us += st

    all_svcs = sorted(set(s['service_name'] for s in spans))
    svc_ms = {svc: svc_us.get(svc, 0) // 1000 for svc in all_svcs}
    winner = sorted(svc_ms.items(), key=lambda x: (-x[1], x[0]))[0][0]

    return {
        'critical_path_service': winner,
        'critical_path_duration_ms': total_us // 1000,
        'service_self_time_ms': svc_ms,
        'critical_path_span_ids': critical_path,
    }


# ── Span helpers ──────────────────────────────────────────────────────────────

def span(sid, svc, start, end, parent=None, kind=None):
    s = {'span_id': sid, 'service_name': svc,
         'start_time_us': start, 'end_time_us': end, 'tags': {}}
    if parent:
        s['parent_span_id'] = parent
    if kind:
        s['tags']['span.kind'] = kind
    return s


# ── Example 1: last-finishing-child vs max-duration ───────────────────────────
# At root, child A has LONGER duration but ends EARLIER than child B.
# Last-finishing picks B; max-duration picks A.

ex1_spans = [
    span('r1',  'api-gateway', 0,          10_000_000),
    span('a1',  'auth-svc',    100_000,     7_000_000,  parent='r1'),   # dur=6.9M ends at 7M
    span('b1',  'data-svc',    3_000_000,   9_200_000,  parent='r1'),   # dur=6.2M ends at 9.2M ← last-finisher
    span('a2',  'auth-svc',    200_000,     6_000_000,  parent='a1'),
    span('b2',  'data-svc',    3_500_000,   8_800_000,  parent='b1'),
]
# Critical path: r1 → b1 → b2  (NOT a1 → a2)

# ── Example 2: RPC-midpoint clock-skew correction ────────────────────────────
# Server clock is 600 ms BEHIND client.
# client=api-gateway (CLIENT), server=auth-svc (SERVER) with negative start.
# max-clamp gives api-gw=700ms, auth-svc=6500ms.
# midpoint gives api-gw=200ms, auth-svc=7000ms.

ex2_spans = [
    span('c2',   'api-gateway', 0,           7_200_000,  kind='CLIENT'),
    span('s2',   'auth-svc',   -500_000,     6_500_000,  parent='c2', kind='SERVER'),
    span('s2a',  'auth-svc',    500_000,     4_500_000,  parent='s2'),   # in server clock
]
# After midpoint correction (+600 000):
#   s2  → [100 000, 7 100 000]
#   s2a → [1 100 000, 5 100 000]
# Critical path: c2 → s2 → s2a

# ── Example 3: interval-union self-time ──────────────────────────────────────
# Root has two overlapping children; naive per-child subtraction overcounts.

ex3_spans = [
    span('r3',   'api-gateway', 0,           10_000_000),
    span('a3',   'cache-svc',   1_000_000,   4_000_000,  parent='r3'),   # [1M,4M]
    span('b3',   'data-svc',    3_000_000,   9_000_000,  parent='r3'),   # [3M,9M] overlap [3M,4M] with a3
    span('b3a',  'data-svc',    3_500_000,   8_500_000,  parent='b3'),
]
# union([1M,4M],[3M,9M]) = [1M,9M] = 8M  →  r3.self = 10M-8M = 2M  → 2000ms
# naive: 10M - 3M - 6M = 1M → 1000ms  (off by 1000ms due to 1M overlap)
# Critical path: r3 → b3 → b3a

# ── Example 4: all three combined (8 spans) ──────────────────────────────────
# Top-level CLIENT→SERVER skew  +  overlapping siblings at server level
# +  last-finishing ≠ max-duration inside the server subtree.
#
# One-way latency 200ms, server clock 600ms behind client.
# client.start=0, client.end=20M
# server raw: start=-400K, end=19.2M
# midpoint offset: (10M) - (9.4M) = +600K  →  server corrected: [200K, 19.8M]
#
# Server's two children (also shifted +600K):
#   s4a raw [−200K, 14M]  → corrected [400K, 14.6M]  dur=14.2M  ends at 14.6M
#   s4b raw [5M,   18.8M] → corrected [5.6M, 19.4M]  dur=13.8M  ends at 19.4M  ← last-finisher
# last-finisher: s4b (19.4M > 14.6M)
# max-duration:  s4a (14.2M > 13.8M)  ← wrong

ex4_spans = [
    span('r4',   'api-gateway',  0,          20_000_000, kind='CLIENT'),
    span('s4',   'auth-svc',    -400_000,    19_200_000, parent='r4',  kind='SERVER'),
    span('s4a',  'auth-svc',    -200_000,    14_000_000, parent='s4'),   # long dur, ends early
    span('s4b',  'data-svc',     5_000_000,  18_800_000, parent='s4'),   # shorter dur, ends later
    span('s4b1', 'data-svc',     6_000_000,  18_300_000, parent='s4b'),
    # Two more spans under s4a to create overlap trap there too
    span('s4a1', 'auth-svc',     500_000,     8_000_000, parent='s4a'),  # [500K,8M]
    span('s4a2', 'auth-svc',    4_000_000,   13_000_000, parent='s4a'),  # [4M,13M] overlaps s4a1
    span('s4b1a','data-svc',     7_000_000,  17_800_000, parent='s4b1'),
]

# ── Target trace: 44 spans, 5 services, adversarial ──────────────────────────
#
# Services: api-gateway, auth-svc, data-svc, cache-svc, billing-svc
#
# Adversarial properties:
#   ① highest-duration span → cache-svc C0 (but NOT on critical path)
#   ② deepest branch → billing-svc (5 levels, NOT on critical path)
#   ③ auth-svc is clock-skewed → without RPC-midpoint, appears to dominate
#   ④ correct critical path → data-svc wins by self-time
#   ⑤ overlapping data-svc siblings → without interval union, data-svc self-time wrong
#
# Trace structure (all timestamps in µs):
#   ROOT (api-gateway, CLIENT): [0, 60_000_000]
#   AUTH (auth-svc, SERVER, skewed): raw [-2_000_000, 34_000_000]
#     After midpoint offset: client_mid=30M, server_mid=16M → offset=+14M
#       AUTH corrected: [12_000_000, 48_000_000]  (ends at 48M)
#   DATA0 (data-svc): [25_000_000, 59_500_000] ← ends at 59.5M > AUTH 48M → on crit path
#     CACHE0 (cache-svc): [25_500_000, 58_000_000]  longest span (32.5s) ends 58M
#       CACHE1: [26_000_000, 50_000_000]
#       CACHE2: [26_500_000, 48_000_000]
#       CACHE3: [27_000_000, 45_000_000]
#       CACHE4: [27_500_000, 42_000_000]
#     DATA1 (data-svc): [30_000_000, 59_000_000] ← ends 59M > CACHE0 58M → on crit path
#       BILL0 (billing-svc): [30_500_000, 47_000_000]
#         BILL1: [31_000_000, 46_500_000]
#           BILL2: [31_500_000, 46_000_000]
#             BILL3: [32_000_000, 45_500_000]
#               BILL4: [32_500_000, 45_000_000]  ← 5 deep, ends 45M
#       DATA2a (data-svc): [35_000_000, 57_000_000] overlapping sibling
#       DATA2b (data-svc): [42_000_000, 58_800_000] overlapping sibling, ends later
#         DATA3 (data-svc): [43_000_000, 58_500_000]
#           DATA4a (data-svc): [43_500_000, 55_000_000]
#           DATA4b (data-svc): [47_000_000, 58_200_000] ← ends later → on crit path
#             DATA5 (data-svc): [48_000_000, 58_000_000] ← on crit path, leaf

# Build auth subtree (in server clock, will be shifted by +14M offset)
# raw auth spans (before offset):
#   AUTH raw: [-2M, 34M]   → after +14M: [12M, 48M]
#   AUTH1 raw: [-1.5M, 15M] → after +14M: [12.5M, 29M]
#   AUTH2 raw: [5M, 33M]    → after +14M: [19M, 47M]  ← ends later
#   AUTH2a raw: [6M, 20M]   → after +14M: [20M, 34M]
#   AUTH2b raw: [12M, 32.5M]→ after +14M: [26M, 46.5M]
#   AUTH2b1 raw: [13M, 32M] → after +14M: [27M, 46M]
#   AUTH2b1a raw:[14M,31.5M]→ after +14M: [28M, 45.5M]

# Midpoint check:
# client (ROOT) = [0, 60M], client_mid = 30M
# server raw (AUTH) = [-2M, 34M], server_mid = 16M
# offset = 30M - 16M = 14M  ✓

# ── Target trace: 47 spans, 5 services, adversarial ─────────────────────────
#
# Wrong approach → wrong winner:
#   max-clamp skew (no RPC-midpoint) → AUTH corrected stays at raw end 60M
#     → AUTH last-finishes over DATA0 (59.5M) → auth-svc wins  (WRONG)
#   deepest-path (not last-finishing) → ROOT→DATA0→DATA1→BILL0…BILL4
#     → billing-svc wins  (WRONG)
#   max-duration-child selection → DATA0→CACHE0 (55M dur)
#     → cache-svc wins  (WRONG)
#
# Correct (RPC-midpoint + last-finishing):
#   AUTH corrected = [5M,55M], DATA0 ends at 59.5M > 55M → DATA0 chosen
#   → ROOT→DATA0→DATA1→DATA2b→DATA3→DATA4b→DATA5→DATA5c  → data-svc wins ✓
#
# AUTH: server clock 5M AHEAD of client → raw start positive (10M).
#   client_mid = 30M, server_mid = (10M+60M)/2 = 35M, offset = -5M
#   AUTH corrected: [5M, 55M]  ← ends before DATA0's 59.5M
#   max-clamp: start=max(10M,0)=10M (no change), end stays 60M  ← ends after DATA0
#
# Interval-union trap: DATA1 has 3 overlapping children (BILL0, DATA2a, DATA2b).
#   naive subtraction gives negative → wrong data-svc self-time caught by test 4.

tgt_spans = [
    # Root (CLIENT)
    span('ROOT',     'api-gateway',  0,            60_000_000, kind='CLIENT'),

    # Auth subtree — SERVER clock is 5M AHEAD of client.
    # raw timestamps are in server clock; algorithm applies offset=-5M to entire subtree.
    span('AUTH',     'auth-svc',    10_000_000,   60_000_000, parent='ROOT', kind='SERVER'),
    span('AUTH1',    'auth-svc',    12_000_000,   30_000_000, parent='AUTH'),
    span('AUTH1a',   'auth-svc',    13_000_000,   28_000_000, parent='AUTH1'),
    span('AUTH1b',   'auth-svc',    15_000_000,   29_000_000, parent='AUTH1'),
    span('AUTH2',    'auth-svc',    15_000_000,   58_000_000, parent='AUTH'),
    span('AUTH2a',   'auth-svc',    16_000_000,   25_000_000, parent='AUTH2'),
    span('AUTH2a1',  'auth-svc',    17_000_000,   24_000_000, parent='AUTH2a'),
    span('AUTH2a2',  'auth-svc',    20_000_000,   24_500_000, parent='AUTH2a'),
    span('AUTH2b',   'auth-svc',    20_000_000,   56_000_000, parent='AUTH2'),
    span('AUTH2b1',  'auth-svc',    22_000_000,   54_000_000, parent='AUTH2b'),
    span('AUTH2b1a', 'auth-svc',    24_000_000,   52_000_000, parent='AUTH2b1'),
    span('AUTH2b2',  'auth-svc',    45_000_000,   55_000_000, parent='AUTH2b'),

    # Data root — ends 59.5M > AUTH corrected 55M → last-finisher at ROOT
    span('DATA0',    'data-svc',     2_000_000,   59_500_000, parent='ROOT'),

    # Cache subtree: CACHE0 is 55M duration (largest span) but ends at 58M < DATA1 59M
    span('CACHE0',   'cache-svc',    3_000_000,   58_000_000, parent='DATA0'),
    span('CACHE1',   'cache-svc',    4_000_000,   50_000_000, parent='CACHE0'),
    span('CACHE1a',  'cache-svc',    4_500_000,   44_000_000, parent='CACHE1'),
    span('CACHE1b',  'cache-svc',    5_000_000,   42_000_000, parent='CACHE1'),
    span('CACHE2',   'cache-svc',    5_000_000,   46_000_000, parent='CACHE1'),
    span('CACHE3',   'cache-svc',    6_000_000,   42_000_000, parent='CACHE2'),
    span('CACHE4',   'cache-svc',    7_000_000,   38_000_000, parent='CACHE3'),
    span('CACHE4a',  'cache-svc',    8_000_000,   35_000_000, parent='CACHE4'),
    span('CACHE4b',  'cache-svc',   10_000_000,   30_000_000, parent='CACHE4'),

    # Data1 — ends 59M > CACHE0 58M → last-finisher at DATA0
    span('DATA1',    'data-svc',    10_000_000,   59_000_000, parent='DATA0'),

    # Billing deep branch (7 levels total from ROOT, ends at 45M < DATA2b 58.8M)
    span('BILL0',    'billing-svc', 11_000_000,   47_000_000, parent='DATA1'),
    span('BILL1',    'billing-svc', 11_500_000,   46_500_000, parent='BILL0'),
    span('BILL2',    'billing-svc', 12_000_000,   46_000_000, parent='BILL1'),
    span('BILL3',    'billing-svc', 12_500_000,   45_500_000, parent='BILL2'),
    span('BILL4',    'billing-svc', 13_000_000,   45_000_000, parent='BILL3'),
    span('BILL4a',   'billing-svc', 14_000_000,   44_500_000, parent='BILL4'),
    span('BILL4b',   'billing-svc', 14_500_000,   44_000_000, parent='BILL4'),

    # Overlapping siblings under DATA1 — trigger interval-union trap
    span('DATA2a',   'data-svc',    15_000_000,   57_000_000, parent='DATA1'),
    span('DATA2b',   'data-svc',    20_000_000,   58_800_000, parent='DATA1'),  # last-finisher

    # Under DATA2b → DATA3
    span('DATA3',    'data-svc',    21_000_000,   58_500_000, parent='DATA2b'),
    span('DATA3a',   'data-svc',    22_000_000,   42_000_000, parent='DATA3'),
    span('DATA3a1',  'data-svc',    23_000_000,   40_000_000, parent='DATA3a'),
    span('DATA3b',   'data-svc',    22_500_000,   41_000_000, parent='DATA3'),
    span('DATA3b1',  'data-svc',    23_500_000,   40_000_000, parent='DATA3b'),
    span('DATA4a',   'data-svc',    22_000_000,   55_000_000, parent='DATA3'),
    span('DATA4a1',  'data-svc',    23_000_000,   54_000_000, parent='DATA4a'),
    span('DATA4b',   'data-svc',    25_000_000,   58_200_000, parent='DATA3'),  # last-finisher

    # Under DATA4b → DATA5 → leaf DATA5c
    span('DATA5',    'data-svc',    26_000_000,   58_000_000, parent='DATA4b'),
    span('DATA5a',   'data-svc',    27_000_000,   54_000_000, parent='DATA5'),
    span('DATA5a1',  'data-svc',    28_000_000,   52_000_000, parent='DATA5a'),
    span('DATA5b',   'data-svc',    30_000_000,   57_000_000, parent='DATA5'),
    span('DATA5b1',  'data-svc',    32_000_000,   56_000_000, parent='DATA5b'),
    span('DATA5c',   'data-svc',    35_000_000,   57_500_000, parent='DATA5'),  # leaf, last-finisher
]


def main():
    base = Path(__file__).parent.parent / 'environment' / 'data'

    examples = [
        ('ex1', ex1_spans),
        ('ex2', ex2_spans),
        ('ex3', ex3_spans),
        ('ex4', ex4_spans),
    ]
    for name, spans in examples:
        d = base / 'examples' / name
        d.mkdir(parents=True, exist_ok=True)
        (d / 'input.json').write_text(json.dumps(spans, indent=2))
        result = analyze_trace(spans)
        (d / 'output.json').write_text(json.dumps(result, indent=2))
        print(f'{name}: {result}')

    (base / 'target_trace.json').write_text(json.dumps(tgt_spans, indent=2))
    tgt_result = analyze_trace(tgt_spans)
    (base / 'target_expected.json').write_text(json.dumps(tgt_result, indent=2))
    print(f'\ntarget: {json.dumps(tgt_result, indent=2)}')
    print(f'\nTotal target spans: {len(tgt_spans)}')


if __name__ == '__main__':
    main()
