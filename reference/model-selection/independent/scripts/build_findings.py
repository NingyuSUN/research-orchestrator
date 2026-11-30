#!/usr/bin/env python3
"""Build findings.tsv from the local raw/ files only. No network access."""
import csv, json, re, html, os, sys, collections

from pathlib import Path

B = str(Path(__file__).resolve().parent.parent) + os.sep
R = B + 'raw/'
E = R + 'epoch_benchmark_data/'
csv.field_size_limit(10**9)
ROWS = []
PROBLEMS = []
DL = 'file downloaded 2026-11-19'

CANON = [
    ('GPT-6.2 Astra', r'gpt-?6[.-]2-astra'),
    ('GPT-6.2 Sol', r'gpt-?6[.-]2-sol'),
    ('GPT-6.1 Terra', r'gpt-?6[.-]1-terra'),
    ('GPT-6.1 Sol', r'gpt-?6[.-]1-sol'),
    ('GPT-6 Astra', r'gpt-?6-astra'),
    ('Claude Fable 5.2', r'fable-5[.-]2|mythos-5[.-]2'),
    ('Claude Opus 5.5', r'opus-5[.-]5'),
    ('Claude Sonnet 5.5', r'sonnet-5[.-]5'),
    ('Claude Haiku 5.5', r'haiku-5[.-]5'),
    ('Gemini 4 Neon', r'gemini-?4-neon'),
    ('Gemini 4 Carbon', r'gemini-?4-carbon'),
    ('Gemini 4 Argon', r'gemini-?4-argon'),
    ('Gemini 4 Hydrogen', r'gemini-?4-hydrogen'),
    ('Gemini 3.8 Flash', r'gemini-?3[.-]8-flash'),
]


def canon(name):
    n = re.sub(r'[\s_/]+', '-', str(name).lower())
    for lab, pat in CANON:
        if re.search(pat, n):
            return lab
    return ''


def clean(x):
    return re.sub(r'\s+', ' ', str(x)).strip()


def add(model, bench, role, value, cond, rank, src, loc, date, who, note='', sortv=None):
    ROWS.append(dict(model=clean(model), benchmark=bench, role=role, value=clean(value),
                     conditions=clean(cond) or 'not stated', rank_in_source=clean(rank),
                     source_file=src, locator=clean(loc), measured_or_published_date=clean(date),
                     who_ran_it=clean(who), note=clean(note), _canon=canon(model), _sortv=sortv))


def read(p):
    return open(R + p, encoding='utf-8', errors='replace').read()


def check(src, text, frag):
    if frag not in text:
        PROBLEMS.append((src, frag[:80]))


def ranks(vals, higher=True):
    """vals: list of floats -> list of 'k of N' (competition ranking)."""
    order = sorted(vals, reverse=higher)
    n = len(vals)
    return ['%d of %d' % (order.index(v) + 1, n) for v in vals]


def fmt(v, kind):
    if kind == 'frac':
        return '%.2f%%' % (v * 100)
    if kind == 'pct':
        return '%.2f%%' % v
    if kind == 'usd':
        return '%.2f (Score column; unit not stated in file)' % v
    if kind == 'elo':
        return '%.1f (arena score)' % v
    if kind == 'min':
        return '%.1f minutes' % v
    return '%s' % v


# ---------------------------------------------------------------- Epoch CSV
def epoch(fn, bench, role, scol, kind='frac', cond=(), datecol=None, who=None, note='', only_top=False):
    path = E + fn
    raw = open(path, encoding='utf-8', newline='').read()
    rawlines = raw.split('\n')
    f = open(path, encoding='utf-8', newline='')
    rd = csv.reader(f)
    hdr = next(rd)
    prev = rd.line_num
    recs = []
    for row in rd:
        start = prev + 1
        prev = rd.line_num
        if not row or not row[0]:
            continue
        d = dict(zip(hdr, row))
        try:
            v = float(d[scol])
        except Exception:
            continue
        recs.append((start, row, d, v))
    f.close()
    rk = ranks([r[3] for r in recs])
    si = hdr.index(scol)
    external = fn.endswith('_external.csv')
    present = False
    for (start, row, d, v), r in zip(recs, rk):
        c = canon(row[0])
        top = r.startswith('1 of')
        if not (top or (c and not only_top)):
            continue
        if c:
            present = True
        m = re.match(r'(.*)_(none|minimal|low|medium|high|xhigh|max|promax|unknown|16K)$', row[0])
        eff = m.group(2) if m else ''
        cl = []
        cl.append('effort (from id suffix): ' + ('not stated' if eff in ('unknown', '') else eff))
        for cc in cond:
            if d.get(cc, '') != '':
                cl.append('%s=%s' % (cc, d[cc][:60]))
        if d.get('stderr', '') != '':
            cl.append('stderr=%.4f' % float(d['stderr']))
        frag = ','.join(row[:si + 1])
        line = rawlines[start - 1]
        if frag not in line:
            frag = row[0] + ',' + row[1] if (row[0] + ',' + row[1]) in line else row[si]
        check('epoch_benchmark_data/' + fn, raw, frag)
        date = ''
        for dc in ([datecol] if datecol else []) + ['Started at', 'Evaluation date', 'Run date', 'Date of evaluation']:
            if dc and d.get(dc):
                date = '%s (%s)' % (d[dc][:10], dc)
                break
        if not date:
            date = '%s (model release date; eval date not in file)' % d.get('Release date', '')
        if who:
            w = who
        elif external:
            src = d.get('Source', '') or d.get('Source link', '')
            w = 'third party: Epoch AI mirror of external leaderboard' + ((' ' + src[:70]) if src else ' (original runner not stated in file)')
        else:
            w = 'third party: Epoch AI ran it (Epoch Benchmarking Hub)'
        nt = note
        if d.get('Notes'):
            nt = (nt + ' | file Notes: ' + d['Notes'][:140]).strip(' |')
        if top and not c:
            nt = ('top entry overall (not a candidate). ' + nt).strip()
        add(row[0], bench, role, fmt(v, kind), '; '.join(cl), r, 'epoch_benchmark_data/' + fn,
            'line %d: `%s`' % (start, frag), date, w, nt, sortv=v)
    if not present:
        newest = sorted(recs, key=lambda r: r[2].get('Release date', ''))[-1]
        add('(none of the 14 candidates listed)', bench, role, 'absent', '', '', 'epoch_benchmark_data/' + fn,
            'whole file: %d scored rows, no candidate id' % len(recs), DL,
            'n/a', 'newest model in file by release date: %s (%s)' % (newest[1][0], newest[2].get('Release date', '')))


EP = 'Epoch-run eval. '
epoch('gpqa_diamond.csv', 'GPQA Diamond (Epoch run)', 'science-analysis', 'mean_score', note='random baseline 0.25 per benchmark_metadata.csv')
epoch('frontiermath_tiers_1_3_v2.csv', 'FrontierMath Tiers 1-3 v2 (private)', 'science-analysis', 'mean_score')
epoch('frontiermath_tier_4_v2.csv', 'FrontierMath Tier 4 v2 (private)', 'science-analysis', 'mean_score')
epoch('simpleqa_verified.csv', 'SimpleQA Verified (Epoch run)', 'literature-faithfulness', 'mean_score',
      note='closed-book factual recall, NOT document grounding; weak proxy for role 1')
epoch('hle_external.csv', "Humanity's Last Exam (Epoch mirror)", 'science-analysis', 'Accuracy',
      cond=('Name', 'Accuracy Standard Error', 'Calibration Error'))
epoch('critpt_external.csv', 'CritPt (physics research problems; Epoch mirror)', 'science-analysis', 'Accuracy', cond=('Name',))
epoch('scicode_external.csv', 'SciCode (Epoch mirror of Artificial Analysis)', 'science-analysis', 'Score', cond=('Name',))
epoch('weirdml_v3_external.csv', 'WeirdML v3', 'science-analysis', 'Score',
      cond=('Name', 'Agent', 'Reasoning effort', 'Score 95% CI low', 'Score 95% CI high', 'Runs'))
epoch('vending_bench_2_external.csv', 'Vending-Bench 2 (Epoch mirror of Andon Labs)', 'long-task', 'Score', kind='usd', cond=('Name',))
epoch('osworld_2_external.csv', 'OSWorld 2.0', 'long-task', 'Binary accuracy',
      cond=('Name', 'Reasoning', 'Tool setting', 'Step budget', 'Partial score'))
epoch('os_world_external.csv', 'OSWorld (original)', 'long-task', 'Score', kind='pct', cond=('Agent',), only_top=True)
epoch('apex_agents_external.csv', 'APEX-Agents', 'long-task', 'Pass@1 score', cond=('Name', 'Pass@1 Standard Error'))
epoch('rli_external.csv', 'Remote Labor Index (Epoch mirror)', 'long-task', 'Score', cond=('Name',))
epoch('posttrainbench_external.csv', 'PostTrainBench', 'long-task', 'Average (%)', cond=('Name', 'Scaffold'))
epoch('frontierswe_external.csv', 'FrontierSWE', 'long-task', 'Score',
      cond=('Harness', 'Aggregation', 'Best@5', 'Worst@5', 'Average duration (hours)'))
epoch('metr_time_horizons_external.csv', 'METR 50% time horizon (Epoch mirror)', 'long-task', 'Time horizon', kind='min',
      cond=('CI_low', 'CI_high', 'METR version'), only_top=True)
epoch('cursorbench_external.csv', 'CursorBench', 'code', 'Score', cond=('Name', 'Reasoning level'),
      note='benchmark run by Cursor (IDE vendor, not a model vendor)')
epoch('frontiercode_external.csv', 'FrontierCode (Cognition)', 'code', 'Main score', cond=('Name', 'Harness', 'Reasoning effort', 'Aggregation'))
epoch('deepswe_external.csv', 'DeepSWE', 'code', 'Pass@1', cond=('Name', 'Harness', 'Reasoning effort', '95% CI half-width', 'Runs'))
epoch('gso_external.csv', 'GSO-Bench', 'code', 'Score OPT@1', cond=('Scaffold', 'OPT@1 (hack-adjusted)'))
epoch('mirrorcode.csv', 'MirrorCode (Epoch run)', 'code', 'mean_score')
epoch('swe_bench_verified.csv', 'SWE-bench Verified (Epoch run)', 'code', 'mean_score', only_top=True)
epoch('aider_polyglot_external.csv', 'Aider polyglot (Epoch mirror)', 'code', 'Percent correct', kind='pct', cond=('Edit format',), only_top=True)
epoch('terminalbench_external.csv', 'Terminal-Bench (Epoch mirror, older version)', 'long-task', 'Accuracy mean', kind='frac', cond=('Agent',), only_top=True)
epoch('arc_agi_2_external.csv', 'ARC-AGI-2 (Epoch mirror of ARC Prize)', 'composite', 'Score', cond=('Name', 'Cost per task'))

# ECI
fn = 'epoch_capabilities_index/eci_scores.csv'
raw = open(E + fn, encoding='utf-8', newline='').read()
rd = list(csv.reader(raw.split('\n')))
hdr = rd[0]
recs = []
for i, row in enumerate(rd[1:], start=2):
    if len(row) < 6 or not row[2]:
        continue
    try:
        recs.append((i, row, float(row[2])))
    except Exception:
        pass
rk = ranks([r[2] for r in recs])
for (i, row, v), r in zip(recs, rk):
    if canon(row[0]) or r.startswith('1 of'):
        frag = ','.join(row[:5])
        check(fn, raw, frag)
        add(row[0], 'Epoch Capabilities Index (ECI)', 'composite', '%.2f ECI' % v,
            'composite over benchmarks; 90%%-style CI in file: %s-%s; effort not stated' % (row[3], row[4]), r,
            'epoch_benchmark_data/' + fn, 'line %d: `%s`' % (i, frag), row[5] + ' (date column)',
            'third party: Epoch AI', sortv=v)

# ---------------------------------------------------------------- Vectara
src = 'vectara_hallucination_README.md'
t = read(src)
lines = t.split('\n')
upd = [l for l in lines if l.startswith('Last updated on')][0]
recs = []
for i, l in enumerate(lines, start=1):
    m = re.match(r'\|([^|]+/[^|]+)\|([\d.]+) %\|([\d.]+) %\|([\d.]+) %\|([\d.]+)\|', l)
    if m:
        recs.append((i, l, m.group(1), float(m.group(2)), m.group(4), m.group(5)))
rk = ranks([r[3] for r in recs], higher=False)
for (i, l, name, v, ans, ln), r in zip(recs, rk):
    if canon(name) or r.startswith('1 of'):
        add(name, 'Vectara hallucination leaderboard (HHEM, document summarisation)', 'literature-faithfulness',
            '%.1f%% hallucination rate (lower is better)' % v,
            'answer rate %s%%; avg summary %s words; reasoning/effort setting not stated in table' % (ans, ln), r,
            src, 'line %d: `%s`' % (i, l[:70]), upd.replace('Last updated on ', '') + ' (leaderboard last updated)',
            'benchmark maintainers (Vectara)', '' if canon(name) else 'top entry overall (not a candidate)', sortv=-v)

# ---------------------------------------------------------------- helpers for HTML
def cells(p):
    s = read(p)
    s2 = re.sub(r'(?is)<(script|style)\b.*?</\1>', lambda m: ' ' * len(m.group(0)), s)
    out = []
    for m in re.finditer(r'>([^<>]+)<', s2):
        tx = html.unescape(m.group(1)).strip()
        if tx:
            out.append((m.start(1), tx, m.group(1).strip()))
    return s, out


def grab_array(s, key):
    out = []
    for m in re.finditer(r'\\"' + key + r'\\":\[', s):
        i = m.end() - 1
        depth = 0
        j = i
        while j < len(s):
            ch = s[j]
            if ch == '[':
                depth += 1
            elif ch == ']':
                depth -= 1
                if depth == 0:
                    break
            j += 1
        try:
            out.append((i, j, json.loads(json.loads('"' + s[i:j + 1] + '"'))))
        except Exception as ex:
            PROBLEMS.append((key, 'array parse error ' + str(ex)[:60]))
    return out


# ---------------------------------------------------------------- Artificial Analysis
src = 'aa_leaderboards_models.html'
s = read(src)
arrs = grab_array(s, 'initialModels')
a0, a1, models = arrs[0]
AA = [
    ('intelligenceIndex', None, 'Artificial Analysis Intelligence Index', 'composite', 'idx', ''),
    ('omniscience', None, 'AA-Omniscience Index', 'literature-faithfulness', 'idx',
     'closed-book knowledge with penalty for wrong answers; NOT document grounding'),
    (None, 'omniscience-non-hallucination', 'AA-Omniscience non-hallucination rate', 'literature-faithfulness', 'frac',
     'share of unknown items where the model did not give a wrong answer (field name as in payload); closed-book'),
    (None, 'omniscience-accuracy', 'AA-Omniscience accuracy', 'literature-faithfulness', 'frac', 'closed-book'),
    (None, 'artificial-analysis-long-context-reasoning', 'AA-LCR (long context reasoning over documents)', 'literature-faithfulness', 'frac', ''),
    (None, 'hle-diamond', 'HLE-Diamond (as run by Artificial Analysis)', 'science-analysis', 'frac', ''),
    (None, 'critpt-v2-hard', 'CritPt v2 hard (Artificial Analysis)', 'science-analysis', 'frac', ''),
    (None, 'terminal-bench-science', 'Terminal-Bench Science (Artificial Analysis)', 'science-analysis', 'frac', ''),
    (None, 'scicode', 'SciCode (Artificial Analysis)', 'science-analysis', 'frac', ''),
    (None, 'terminalbench-4-0', 'Terminal-Bench 4.0 (Artificial Analysis)', 'long-task', 'frac', ''),
    (None, 'frontiercode-2-0', 'FrontierCode 2.0 (Artificial Analysis)', 'code', 'frac', ''),
]
pos = {}
for e in models:
    pos[e['id']] = s.find('\\"id\\":\\"' + e['id'] + '\\"', a0)
order = sorted(pos.values())
for top_key, sc_key, bench, role, kind, note in AA:
    recs = []
    for e in models:
        v = e.get(top_key) if top_key else (e.get('scores') or {}).get(sc_key)
        if isinstance(v, (int, float)):
            recs.append((e, float(v)))
    rk = ranks([r[1] for r in recs])
    for (e, v), r in zip(recs, rk):
        if not (canon(e['name']) or r.startswith('1 of')):
            continue
        st = pos[e['id']]
        k = order.index(st)
        en = order[k + 1] if k + 1 < len(order) else a1
        seg = s[st:en]
        key = top_key or sc_key
        m = re.search(r'\\"' + re.escape(key) + r'\\":([0-9.eE+-]+)', seg)
        frag = m.group(0) if m else ''
        if not m or abs(float(m.group(1)) - v) > 1e-9:
            PROBLEMS.append((src, 'AA mismatch ' + e['name'] + ' ' + key))
        val = ('%.1f index points' % v) if kind == 'idx' else fmt(v, 'frac')
        add(e['name'], bench, role, val,
            'effort/variant as in model name: "%s"; harness not stated in payload' % (e.get('suffix') or 'none'), r, src,
            'char offset %d (entry id %s) JSON initialModels[].%s: `%s`' % (st, e['id'][:8], ('' if top_key else 'scores.') + key, frag),
            DL + ' (page carries no per-entry date)', 'third party: Artificial Analysis',
            (note + ('' if canon(e['name']) else ' top entry overall (not a candidate)')).strip(), sortv=v)

# ---------------------------------------------------------------- Scale Labs
def scale(src, bench, role, idx=0, note='', label=None):
    s = read(src)
    arrs = grab_array(s, 'entries')
    if idx >= len(arrs):
        PROBLEMS.append((src, 'no entries array %d' % idx))
        return
    a0, a1, arr = arrs[idx]
    n = len(arr)
    present = False
    p = a0
    for e in arr:
        st = s.find('\\"model\\":' + json.dumps(json.dumps(e['model']))[1:-1], p)
        if st < 0:
            st = p
        p = st + 5
        top = e.get('rank') == 1
        c = canon(e['model'])
        if not (c or top):
            continue
        present = present or bool(c)
        seg = s[st:st + 700]
        m = re.search(r'\\"score\\":([0-9.]+)', seg)
        frag = (seg[:seg.find(',')] + ' ... ' + m.group(0)) if m else ''
        if not m or abs(float(m.group(1)) - e['score']) > 1e-9:
            PROBLEMS.append((src, 'scale mismatch ' + e['model']))
        check(src, s, m.group(0) if m else 'XX')
        cl = 'settings as written in model name; +/- %s (confidenceInterval_upper)' % e.get('confidenceInterval_upper')
        if e.get('calibrationError') is not None:
            cl += '; calibration error %s' % e['calibrationError']
        nt = note
        if e.get('contaminationMessage'):
            nt = (nt + ' | ' + e['contaminationMessage'][:120]).strip(' |')
        if top and not c:
            nt = ('top entry overall (not a candidate). ' + nt).strip()
        add(e['model'], bench, role, '%.2f%%' % e['score'], cl, '%s of %d (rank field; ties share a rank)' % (e.get('rank'), n), src,
            'char offset %d, entries[] array at %d: `%s`' % (st, a0, frag), str(e.get('createdAt', ''))[:10] + ' (createdAt)',
            'benchmark maintainers (Scale AI Labs / SEAL)', nt, sortv=e['score'])
    if not present:
        add('(none of the 14 candidates listed)', bench, role, 'absent', '', '', src, 'entries[] array at %d, %d entries' % (a0, n), DL, 'n/a')


scale('scale_hle_diamond.html', "Humanity's Last Exam Diamond (Scale/CAIS, 1000 questions, closed-book)", 'science-analysis')
scale('scale_drugdiscoverybench.html', 'DrugDiscoveryBench (82 tasks, pass rate, mean of 3 runs)', 'science-analysis',
      note='agentic computational drug-discovery tasks; LLM judge vs expert rubric')
scale('scale_swebench_pro_v2_full.html', 'SWE-Bench Pro V2 (Full tab)', 'code', 0)
scale('scale_swebench_pro_v2_full.html', 'SWE-Bench Pro V2 (HARD tab)', 'code', 1,
      note='2nd entries[] array in page; identified as HARD because its top score 98.0 matches the HARD tab on scale_leaderboard.html')
scale('scale_swe_atlas_overall.html', 'SWE Atlas (overall: codebase QnA + test writing + refactoring)', 'code', 0)
scale('scale_hil.html', 'HiL-Bench (asks clarifying questions when information is missing)', 'long-task', 0)
scale('scale_mcp_atlas.html', 'MCP Atlas (tool use via MCP)', 'long-task', 0)

# ---------------------------------------------------------------- Vals AI
def vals(src, bench, role, note=''):
    s = read(src)
    m = re.search(r'<div id="benchmark-accessibility-table".*?</table>', s, re.S)
    if not m:
        PROBLEMS.append((src, 'no vals table'))
        return
    t = m.group(0)
    hdr = [html.unescape(re.sub('<[^>]+>', '', x)).strip() for x in re.findall(r'<th scope="col">(.*?)</th>', t, re.S)]
    asof = re.search(r'As of ([A-Z][a-z]+ \d+, \d{4})', s)
    date = (asof.group(1) + ' ("As of" on page)') if asof else DL
    rows = []
    for r in re.finditer(r'<tr>(.*?)</tr>', t, re.S):
        cs = [html.unescape(re.sub('<[^>]+>', '', x)).strip() for x in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', r.group(1), re.S)]
        if cs and cs[0].isdigit():
            rows.append((m.start() + r.start(), cs, r.group(1)))
    n = len(rows)
    scol = [i for i, h in enumerate(hdr) if h in ('Accuracy', 'Score', 'Overall')][0]
    present = False
    for off, cs, rawrow in rows:
        d = dict(zip(hdr, cs))
        c = canon(cs[1])
        top = cs[0] == '1'
        if not (c or top):
            continue
        present = present or bool(c)
        a = re.search(r'href="/models/[^"]+"[^>]*>[^<]+</a>', rawrow)
        td = '<td>%s</td>' % cs[scol]
        check(src, s, td)
        cl = 'reasoning effort not stated in table'
        if 'Harness' in d:
            cl += '; harness: ' + d['Harness']
        for k in ('Cost / Test', 'Duration / Test'):
            if d.get(k):
                cl += '; %s %s' % (k, d[k])
        add(cs[1], bench, role, cs[scol], cl, '%s of %d' % (cs[0], n), src,
            'char offset %d: `%s ... %s`' % (off, a.group(0) if a else cs[1], td), date,
            'third party: Vals AI ran it', (note + ('' if c else ' top entry overall (not a candidate)')).strip(), sortv=float(cs[scol].rstrip('%')))
    if not present:
        add('(none of the 14 candidates listed)', bench, role, 'absent', '', '', src, 'accessibility table, %d rows' % n, date, 'n/a')


vals('vals_science_index.html', 'Vals Science Index (biology data investigation, mechanism discovery, research workflows)', 'science-analysis')
vals('vals_biomysterybench.html', 'BioMysteryBench (Vals run)', 'science-analysis')
vals('vals_mysterymechanism.html', 'MysteryMechanism (Vals run)', 'science-analysis')
vals('vals_terminal-bench-science.html', 'Terminal-Bench Science (Vals run)', 'science-analysis')
vals('vals_gpqa.html', 'GPQA (Vals run)', 'science-analysis')
vals('vals_terminal-bench-4.html', 'Terminal-Bench 4 (Vals run)', 'long-task')
vals('vals_time_horizon_index.html', 'Vals Time Horizon Index', 'long-task', note='Vals own index; not the METR time-horizon measurement')
vals('vals_cua_bench.html', 'CUA Bench (computer use; Vals run)', 'long-task')
vals('vals_swebench.html', 'SWE-bench (Vals run)', 'code')
vals('vals_vals_index.html', 'Vals Index (finance, coding, legal, tax agentic tasks)', 'composite')

# ---------------------------------------------------------------- Terminal-Bench (tbench.ai)
src = 'tbench_leaderboard_2.html'
s = read(src)
arr = grab_array(s, 'rows')
a0, a1, rows = arr[0]
title = re.search(r'\\"title\\":\\"(Terminal-Bench [0-9.]+)\\"', s).group(1)
n = len(rows)
for e in rows:
    md, mt = e['metadata'], e['metrics']
    name = md['model_display']['label']
    c = canon(name)
    top = e.get('rank') == 1
    if not (c or top):
        continue
    st = s.find('\\"id\\":\\"' + e['id'] + '\\"', a0)
    seg = s[st:st + 1600]
    m = re.search(r'\\"accuracy\\":([0-9.]+)', seg)
    frag = m.group(0)
    if abs(float(m.group(1)) - mt['accuracy']) > 1e-9:
        PROBLEMS.append((src, 'tbench mismatch ' + name))
    same = md['agent_org']['label'] == md['model_org']['label']
    who = ('agent_org = model_org = %s: submitted with the vendor own agent; who executed the run is not stated in payload (treat as vendor-submitted)' % md['model_org']['label']) if same \
        else ('submitted by agent org %s (third party to the model vendor %s) to the official leaderboard' % (md['agent_org']['label'], md['model_org']['label']))
    add(name, title + ' (official tbench.ai leaderboard)', 'long-task', '%.2f%% resolution rate' % mt['accuracy'],
        'agent/harness: %s; reasoning_effort=%s; n_trials=%s; display "%s"' % (md['agent_display']['label'], md.get('reasoning_effort'), mt.get('n_trials'), mt.get('display_accuracy', '').replace('*', '')),
        '%s of %d' % (e['rank'], n), src, 'char offset %d (row id %s) rows[].metrics.accuracy: `%s`' % (st, e['id'][:8], frag),
        md.get('date', '') + ' (metadata.date)', who,
        'file was fetched from the /terminal-bench/2.0 URL but its embedded payload is the leaderboard titled "%s"; terminal coding tasks, also relevant to role code%s' % (title, '' if c else '; top entry overall (not a candidate)'),
        sortv=mt['accuracy'])

# ---------------------------------------------------------------- LiveBench 2.0
src = 'livebench2_20261106_table.csv'
t = read(src)
lines = t.split('\n')
hdr = lines[0].strip().split(',')
recs = [(i, l.strip().split(',')) for i, l in enumerate(lines[1:], start=2) if l.strip()]
LB = [('long_agentic', 'long-task'), ('coding', 'code'), ('data_analysis', 'science-analysis'), ('research', 'science-analysis')]
for col, role in LB:
    ci = hdr.index(col)
    vv = [float(r[1][ci]) for r in recs]
    rk = ranks(vv)
    for (i, row), v, r in zip(recs, vv, rk):
        if canon(row[0]) or r.startswith('1 of'):
            add(row[0], 'LiveBench 2.0 release 20261106: ' + col, role, '%.1f (category score, 0-100)' % v,
                'reasoning effort/harness not stated in table.csv', r, src,
                'line %d, column %s: `%s`' % (i, col, lines[i - 1].strip()), '2026-11-06 (release id in data path)',
                'benchmark maintainers (LiveBench)', '' if canon(row[0]) else 'top entry overall (not a candidate)', sortv=v)

# ---------------------------------------------------------------- Qodo code review benchmark
src = 'qodo_p22396.html'
s, cs = cells(src)
i0 = max(i for i, c in enumerate(cs) if c[1] == 'P50 time')
tab = []
i = i0 + 1
while i + 7 < len(cs) and not cs[i][1].startswith('What the results show'):
    tab.append(cs[i:i + 8])
    i += 8
vv = [float(r[3][1].rstrip('%')) for r in tab]
rk = ranks(vv)
for r, v, k in zip(tab, vv, rk):
    name = r[0][1]
    if canon(name) or k.startswith('1 of'):
        check(src, s, r[3][2])
        nt = 'Qodo is a code-review tool vendor (third party to model vendors); proprietary benchmark; only one configuration per model shown in this table (38 configs tested)'
        if 'Sonnet 5.5' in name:
            nt += '; INCONSISTENCY in source: table row says reasoning "high" F1 54.9%, but page text says Sonnet xhigh=54.9% and high=51.7%, and elsewhere "Claude Sonnet 5.5 (54.0%)"'
        add(name, 'Qodo AI Code Review Benchmark (125 PRs, 703 known real bugs)', 'review', '%s F1' % r[3][1],
            'reasoning level: %s; precision %s; recall %s; single reviewer, explorer subagent off; LLM judge Claude Sonnet 4.6' % (r[2][1], r[4][1], r[5][1]),
            k + ' (configurations in table)', src, 'char offset %d (model cell), F1 cell at %d: `%s`' % (r[0][0], r[3][0], r[3][2]),
            '2026-10-12 (article:published_time)', 'third party: Qodo', nt, sortv=v)

# ---------------------------------------------------------------- Tuva matplotgym
src = 'tuva_matplotgym.html'
s, cs = cells(src)
i0 = min(i for i, c in enumerate(cs) if c[1] == 'Cost / task')
tab = []
i = i0 + 1
while not cs[i][1].startswith('Tasks by field'):
    tab.append(cs[i:i + 7])
    i += 7
vv = [float(r[2][1]) for r in tab]
rk = ranks(vv)
seen = False
for r, v, k in zip(tab, vv, rk):
    name = r[0][1]
    if canon(name) or k.startswith('1 of'):
        seen = seen or bool(canon(name))
        add(name, 'matplotgym (Tuva AI; scientific figure from data + claim; all fields, 668 tasks)', 'science-analysis',
            '%s mean score (0-100) %s SE' % (r[2][1], r[3][1]),
            '3 attempts per task; field-balanced %s; solved %s tasks; effort setting not stated on page' % (r[4][1], r[5][1]),
            k, src, 'char offset %d (model) / %d (score): `%s`' % (r[0][0], r[2][0], r[2][2]), 'Oct 2026 ("Measured" on page)',
            'benchmark maintainers (Tuva AI)',
            'only 9 models evaluated; other models in table: ' + ', '.join(x[0][1] for x in tab if x[0][1] != name), sortv=v)

# ---------------------------------------------------------------- Edison BixBench3 / LABBench2
def edison(src, bench, role, ncol_variant):
    s, cs = cells(src)
    i0 = min(i for i, c in enumerate(cs) if c[1] == 'Published')
    i = i0 + 1
    tab = []
    while i < len(cs) and cs[i][1].isdigit():
        j = i + 1
        row = [cs[i]]
        while j < len(cs) and not re.match(r'\d{4}-\d{2}-\d{2}$', cs[j][1]):
            row.append(cs[j])
            j += 1
        row.append(cs[j])
        tab.append(row)
        i = j + 1
    n = len(tab)
    present = False
    for row in tab:
        name = row[1][1]
        c = canon(name)
        top = row[0][1] == '1'
        if not (c or top):
            continue
        present = present or bool(c)
        sc = row[3] if ncol_variant else row[2]
        var = ('variant: %s; ' % row[2][1]) if ncol_variant else ''
        add(name, bench, role, '%s average score (0-1)' % sc[1], var + 'effort not stated on page; other cells: ' + ' | '.join(x[1] for x in row[(4 if ncol_variant else 3):-1]),
            '%s of %d' % (row[0][1], n), src, 'char offset %d (model) / %d (score): `%s`' % (row[1][0], sc[0], sc[2]),
            row[-1][1] + ' (Published column)', 'benchmark maintainers (Edison Scientific, formerly FutureHouse benchmarks)',
            '' if c else 'top entry overall (not a candidate)', sortv=float(sc[1]))
    if not present:
        add('(none of the 14 candidates listed)', bench, role, 'absent', '', '', src, 'leaderboard table, %d rows' % n,
            'page says last updated 2026-03-23', 'n/a', 'models listed: ' + ', '.join(sorted(set(r[1][1] for r in tab))))


edison('edison_bixbench3.html', 'BixBench3 (20 research-study-scale computational biology tasks, 138 graded artifacts)', 'science-analysis', False)
edison('edison_labbench2.html', 'LABBench2 incl. LitQA3 (all sub-benchmarks mean)', 'literature-faithfulness', True)

# ---------------------------------------------------------------- Epoch "real work" report (figure, read as image)
src = 'epoch_pub_real_work_figure1_heatmap.png'
HM = [('Claude Fable 5.2', 73, 85, 98, 72, 82), ('Claude Opus 5.5', 70, 85, 88, 69, 78), ('Gemini 4 Argon', 60, 73, 82, 53, 67),
      ('GPT-6.2 Astra', 63, 70, 65, 63, 65), ('Claude Fable 5.1', 63, 75, 58, 63, 64), ('GPT-6 Astra', 48, 69, 40, 66, 56)]
cols = [('Graphic design', None), ('Data insight generation', 'science-analysis'), ('AI data center research', 'long-task'),
        ('Research design', 'science-analysis'), ('Overall average', 'long-task')]
for ci, (cn, role) in enumerate(cols):
    if not role:
        continue
    vv = [h[ci + 1] for h in HM]
    rk = ranks(vv)
    for h, v, k in zip(HM, vv, rk):
        if canon(h[0]) or k.startswith('1 of'):
            add(h[0], 'Epoch Automation Report tasks: ' + cn, role, '%d%% (100%% = standard expected of Epoch employees)' % v,
                'manually graded open-ended work outputs; effort/harness not stated in figure; 6 models', k, src,
                'PNG figure 1 heatmap, row "%s", column "%s": `%d%%` (value read from image, not text)' % (h[0], cn, v),
                'report downloaded 2026-11-19 (epoch_pub_fable52_gpt62_real_work.html)', 'third party: Epoch AI (manual grading by staff)',
                'number read visually from a PNG; text of report confirms "GPT-6.2 Astra averaged 65%, 17 points below Fable 5.2" and 98%/88%/65% on data center task', sortv=v)

# ---------------------------------------------------------------- LMArena via HF datasets-server
def arena(files, bench, total_note):
    for fn in files:
        t = read(fn)
        try:
            d = json.loads(t)
        except Exception:
            continue
        for k, rw in enumerate(d.get('rows', [])):
            r = rw['row']
            if r.get('category') != 'overall':
                continue
            c = canon(r['model_name'])
            if not (c or r.get('rank') == 1.0):
                continue
            m = re.search(r'"model_name":' + re.escape(json.dumps(r['model_name'])) + r'.{0,120}?("rating":[0-9.]+)', t)
            frag = m.group(1) if m else ''
            add(r['model_name'], bench, 'composite', '%.1f (arena rating)' % r['rating'],
                'human preference votes; 95%% interval %.1f-%.1f; votes %d; effort as in model name' % (r['rating_lower'], r['rating_upper'], r['vote_count']),
                '%d %s' % (r['rank'], total_note), fn, 'JSON rows[%d].row.rating: `%s`' % (k, frag),
                str(r.get('leaderboard_publish_date')) + ' (leaderboard_publish_date)', 'benchmark maintainers (LMArena / Arena), crowd votes',
                'human-preference ranking, not an accuracy measure' + ('' if c else '; top entry overall (not a candidate)'), sortv=r['rating'])


arena(['lmarena_hf_text_latest_rows_off%d.json' % o for o in (0, 100, 200, 300)], 'LMArena Text (overall category)', '(rank field; only first 400 rows of the overall category were downloaded)')
arena(['lmarena_hf_webdev_overall_off%d.json' % o for o in (0, 100)], 'LMArena WebDev (overall category)', 'of 160 (rank field)')

# ---------------------------------------------------------------- sources with no candidates: SWE-bench official, Aider, METR yaml
src = 'swebench_leaderboards.json'
d = json.loads(read(src))
for li, lb in enumerate(d['leaderboards']):
    if lb['name'] != 'Verified':
        continue
    rs = lb['results']
    best = max(range(len(rs)), key=lambda i: rs[i].get('resolved') or 0)
    cand = [r['name'] for r in rs if canon(r['name'] + ' ' + ' '.join(r.get('tags') or []))]
    add(rs[best]['name'], 'SWE-bench Verified (official swebench.com leaderboard)', 'code', '%s%% resolved' % rs[best]['resolved'],
        'tags: ' + '; '.join((rs[best].get('tags') or [])[:4]), '1 of %d' % len(rs), src,
        'JSON leaderboards[%d].results[%d].resolved: `"resolved": %s`' % (li, best, rs[best]['resolved']),
        str(rs[best].get('date')) + ' (date field)', 'submitted to official leaderboard by ' + str(rs[best].get('agent_org') or 'see tags'),
        'top entry overall (not a candidate)', sortv=rs[best]['resolved'])
    add('(none of the 14 candidates listed)', 'SWE-bench Verified (official swebench.com leaderboard)', 'code', 'absent', '', '', src,
        'leaderboards[%d].results: %d entries, candidate matches: %d' % (li, len(rs), len(cand)), DL, 'n/a',
        'latest entry date in Verified: ' + max(r.get('date', '') for r in rs))

src = 'aider_polyglot_leaderboard.yml'
t = read(src)
ents = re.findall(r'(?m)^- dirname: (.*)\n((?:  .*\n)+)', t)
best = None
for dn, body in ents:
    m = re.search(r'pass_rate_2: ([0-9.]+)', body)
    mm = re.search(r'\n  model: (.*)', '\n' + body)
    md = re.search(r'\n  date: (.*)', '\n' + body)
    if m and (best is None or float(m.group(1)) > best[0]):
        best = (float(m.group(1)), mm.group(1) if mm else dn, md.group(1) if md else '', dn)
ln = t[:t.find('- dirname: ' + best[3])].count('\n') + 1
add(best[1], 'Aider polyglot (official aider repo data)', 'code', '%s%% (pass_rate_2)' % best[0], 'see yaml entry', '1 of %d' % len(ents), src,
    'entry starting line %d: `pass_rate_2: %s`' % (ln, best[0]), best[2] + ' (date field)', 'benchmark maintainers (Aider)', 'top entry overall (not a candidate)')
add('(none of the 14 candidates listed)', 'Aider polyglot (official aider repo data)', 'code', 'absent', '', '', src,
    '%d entries; no candidate name in any model: field' % len(ents), DL, 'n/a',
    'leaderboard stale: latest date field ' + max(re.findall(r'(?m)^  date: (.*)$', t)))

src = 'metr_benchmark_results.yaml'
t = read(src)
import yaml
y = yaml.safe_load(t)
best = max(y['results'].items(), key=lambda kv: kv[1]['metrics']['p50_horizon_length']['estimate'])
bk, bv = best
ln = t[:t.find('  ' + bk + ':')].count('\n') + 1
p50 = bv['metrics']['p50_horizon_length']
add(bk, 'METR time horizon v1.1 (50% horizon; official METR data file)', 'long-task', '%.1f minutes' % p50['estimate'],
    'CI %.1f-%.1f minutes; METR notes estimates above 16 h are excluded from trend fits' % (p50['ci_low'], p50['ci_high']), '1 of %d' % len(y['results']), src,
    'key at line %d, results.%s.metrics.p50_horizon_length.estimate: `estimate: %s`' % (ln, bk, p50['estimate']),
    str(bv.get('release_date', '')) + ' (release_date)', 'benchmark maintainers (METR)', 'top entry overall (not a candidate)')
add('(none of the 14 candidates listed)', 'METR time horizon v1.1 (50% horizon; official METR data file)', 'long-task', 'absent', '', '', src,
    'results: %d model keys, none is a candidate' % len(y['results']), DL, 'n/a',
    'METR blog (metr_blog.html) lists a 2026-09-22 Claude Opus 5.5 predeployment summary; that page (metr_2026-09-22_claude-opus-5-5.html) contains no time-horizon figure')

for src, bench, role, newest in [
    ('hal_scienceagentbench.html', 'ScienceAgentBench (HAL, Princeton)', 'science-analysis', 'newest models seen in page text: GPT-5, Claude Sonnet 4.5, Claude Opus 4.1, Claude Haiku 4.5'),
    ('hal_corebench_hard.html', 'CORE-Bench Hard (HAL, Princeton)', 'science-analysis', 'candidate-name grep count = 0'),
    ('lastexam_index.html', "Humanity's Last Exam (lastexam.ai page)", 'science-analysis', 'models seen in page text: Gemini 3 Pro, GPT-5-mini, Claude 4.5 Sonnet etc.'),
    ('osworld_index.html', 'OSWorld (os-world.github.io)', 'long-task', 'candidate-name grep count = 0'),
]:
    add('(none of the 14 candidates listed)', bench, role, 'absent', '', '', src, 'whole file: no candidate model name occurs', DL, 'n/a', newest)

# ---------------------------------------------------------------- write
COLS = ['model', 'benchmark', 'role', 'value', 'conditions', 'rank_in_source', 'source_file', 'locator',
        'measured_or_published_date', 'who_ran_it', 'note']
roleord = {r: i for i, r in enumerate(['literature-faithfulness', 'science-analysis', 'long-task', 'code', 'review', 'composite'])}
bord = {}
for r in ROWS:
    bord.setdefault(r['benchmark'], len(bord))
ROWS.sort(key=lambda r: (roleord[r['role']], bord[r['benchmark']], -(r['_sortv'] if r['_sortv'] is not None else -1e18)))
with open(B + 'findings.tsv', 'w', encoding='utf-8', newline='') as f:
    f.write('\t'.join(COLS) + '\n')
    for r in ROWS:
        f.write('\t'.join(r[c].replace('\t', ' ') for c in COLS) + '\n')

print('rows', len(ROWS), 'problems', len(PROBLEMS))
for p in PROBLEMS[:40]:
    print('  PROBLEM', p)
seen = collections.Counter(r['_canon'] for r in ROWS if r['_canon'])
print('candidate coverage:', {lab: seen.get(lab, 0) for lab, _ in CANON})
# compact summary: best row per (benchmark, candidate)
best = collections.OrderedDict()
for r in ROWS:
    if not r['_canon'] and not r['rank_in_source'].startswith('1 '):
        continue
    k = (r['role'], r['benchmark'], r['_canon'] or 'TOP:' + r['model'])
    if k not in best or (r['_sortv'] is not None and r['_sortv'] > best[k]['_sortv']):
        best[k] = r
cur = None
for (role, bench, c), r in best.items():
    if (role, bench) != cur:
        cur = (role, bench)
        print('\n## [%s] %s  <%s>' % (role, bench, r['source_file']))
    eff = re.search(r'(effort[^;]*|reasoning[^;]*|variant[^;]*|settings[^;]*)', r['conditions'])
    print('   %-18s %-34s %-30s | %s | %s' % (c[:18], r['model'][:34], r['value'][:30], r['rank_in_source'][:10], (eff.group(1) if eff else '')[:60]))
