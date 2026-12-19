#!/usr/bin/env python3
"""LevelLoaderProbe's live check (vu-devenv devenv contract): read the probe's [LLPROBE] lines for every level
in levels.json, switching the server to each level after the first over RCON, and pass only when every
category the save asked for is in the engine.

The FIRST level is the one the server booted on (dev docker up --map); it is the only one whose terrain edits
the engine applies (LevelLoader's Terrain.lua), so put the terrain level first. Exit 0 pass, 1 fail, 2 setup.

    [check] PASS XP1_001_ConquestAssaultLarge0 custom 7021/7021
    [check] FAIL XP1_001_ConquestAssaultLarge0 terrain server site 1: raised 0.00 m, want 4.00

A JSON summary (every level, every category, the raw terrain heights) goes to $VU_EVIDENCE_DIR/llprobe.json, so
two runs (this build and a control) can be compared line by line.
"""
import argparse
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')
LINE = re.compile(r'\[LLPROBE\] (.*)$')
KV = re.compile(r'([\w-]+)=(\S+)')
TERRAIN_TOLERANCE = 0.5     # a site passes when the measured raise is within 50% of the stroke's delta
TERRAIN_HEIGHT_TOLERANCE = 0.05   # m: a point's height against the height the editor's server measured
# (level, realm, site) of terrain points the CONTROL boot could not measure either: an object stands over
# the spot in the unmodified game, so no build can be judged there (filled from --error-baseline in main)
CONTROL_COVERED = set()
LEVEL_TIMEOUT = 900         # game s for a level to load and the probe to report
CLIENT_TIMEOUT = int(os.environ.get('LLPROBE_CLIENT_TIMEOUT', '600'))
# game s after the server's report for the client's terrain lines: a client's first load of a new level
# bundle (shaders) can take minutes, as long as dev docker's first join


def load_rcon():
    path = os.environ.get('VU_RCON_PY') or os.path.join(os.environ.get('VU_DEVENV_ROOT', ''), 'tools', 'vu-rcon.py')
    spec = importlib.util.spec_from_file_location('vu_rcon', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rcon_password(instance):
    with open(os.path.join(instance, 'Admin', 'Startup.txt'), encoding='utf-8', errors='replace') as f:
        for line in f:
            m = re.match(r'^admin\.password\s+"(.*)"', line.strip())
            if m:
                return m.group(1)
    raise SystemExit('no admin.password in Startup.txt')


def probe_lines(log, start=0):
    with open(log, 'rb') as f:
        f.seek(start)
        text = f.read().decode('utf-8', 'replace')
    out = []
    for raw in text.splitlines():
        m = LINE.search(ANSI.sub('', raw))
        if m:
            out.append(m.group(1).strip())
    return out


ERROR = re.compile(r'\[error\]|\bERROR:|Error:|\berror loading|attempt to (?:index|call|compare|perform)', re.I)
STAMP = re.compile(r'^\[[^\]]*\d\d:\d\d:\d\d[^\]]*\]\s*')


def error_lines(log):
    """The server log's error lines, normalised (no timestamp, digit runs as #) so two boots compare."""
    with open(log, 'rb') as f:
        text = ANSI.sub('', f.read().decode('utf-8', 'replace'))
    out = set()
    for raw in text.splitlines():
        if ERROR.search(raw) and '[LLPROBE]' not in raw:
            out.add(re.sub(r'\d+', '#', STAMP.sub('', raw.strip()))[:300])
    return sorted(out)


def level_block(lines, key):
    """The lines of the LAST evaluation of `key` (from its 'evaluate' line to its 'done' line), or None."""
    start = None
    for i, line in enumerate(lines):
        if line.startswith('evaluate level=%s ' % key):
            start = i
    if start is None:
        return None
    for j in range(start, len(lines)):
        if lines[j] == 'done level=%s' % key:
            return lines[start:j + 1]
    return None


def client_terrain(lines, key):
    return [line for line in lines if line.startswith('terrain level=%s realm=client ' % key)]


def num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def evaluate(key, block, client_lines, results):
    ok = True
    summary = {'categories': {}, 'terrain': [], 'overrides': [], 'misses': [], 'sharedPrefabs': []}

    def report(passed, text):
        nonlocal ok
        ok = ok and passed
        print('[check] %s %s %s' % ('PASS' if passed else 'FAIL', key, text), flush=True)

    for line in block:
        kv = dict(KV.findall(line))
        if line.startswith('doubled '):
            summary.setdefault('doubled', {})[kv.get('category')] = int(kv.get('count', 0))
            # judged against the control boot (--error-baseline) in main: nested prefabs put some children
            # at their parent's spot in any build, the released one too
            print('[check] INFO %s %s built twice at one spot: %s (the save itself doubles %s)' % (
                key, kv.get('category'), kv.get('count'), kv.get('save-doubled')), flush=True)
        elif line.startswith('unobserved '):
            summary.setdefault('unobserved', []).append(kv)
            print('[check] INFO %s %s %s object(s) of type %s not checked: the probe cannot observe that type' % (
                key, kv.get('category'), kv.get('count'), kv.get('type')), flush=True)
        elif 'category=' in line and line.startswith('level='):
            expected, found = int(kv['expected']), int(kv['found'])
            summary['categories'][kv['category']] = {'expected': expected, 'found': found}
            report(found == expected, '%s %d/%d' % (kv['category'], found, expected))
        elif line.startswith('miss ') or line.startswith('misstypes '):
            summary['misses'].append(line)
            print('       ' + line, flush=True)
        elif line.startswith('unattributed '):
            summary.setdefault('unattributed', []).append(kv)
            print('[check] INFO %s %s rod %s: %s instantiation(s) not attributable to partition %s (a prefab and '
                  'its clone hold that guid; the probe cannot read a parent\'s partition without killing the '
                  'client), not counted' % (key, kv.get('category'), kv.get('rod'), kv.get('instantiations'),
                                          kv.get('partition')), flush=True)
        elif line.startswith('override '):
            summary['overrides'].append(kv)
        elif line.startswith('shared-prefab '):
            summary['sharedPrefabs'].append(kv)
            print('[check] INFO %s prefab %s: %s instance(s) in the level, %s edited in the save' % (
                key, kv.get('partition'), kv.get('instances'), kv.get('edited-in-save')), flush=True)
        elif line.startswith('error '):
            report(False, 'probe raised: ' + line)

    for line in [line for line in block if line.startswith('terrain ')] + client_lines:
        kv = dict(KV.findall(line))
        centre, ring, want = num(kv.get('centre')), num(kv.get('ring')), num(kv.get('want-delta'))
        if kv.get('want-height') is not None:
            # a point measured where the edit was made: the ground must be at that height here too
            height = num(kv['want-height'])
            passed = centre is not None and abs(centre - height) <= TERRAIN_HEIGHT_TOLERANCE
            summary['terrain'].append(kv)
            if (not passed and centre is None and str(kv.get('kind', '')).startswith('object')
                    and (key, kv.get('realm'), kv.get('site')) in CONTROL_COVERED):
                kv['notMeasurable'] = True
                print('[check] INFO %s terrain %s point %s not measurable: %s stands over it in the control boot '
                      'too (no terrain under the ray), want %.3f' % (key, kv.get('realm'), kv.get('site'),
                                                                    kv.get('kind'), height), flush=True)
                continue
            report(passed, 'terrain %s point %s: ground at %s m (%s), want %.3f' % (
                kv.get('realm'), kv.get('site'), kv.get('centre'), kv.get('kind'), height))
            continue
        raised = None if centre is None or ring is None else round(centre - ring, 2)
        passed = raised is not None and want is not None and abs(raised - want) <= abs(want) * TERRAIN_TOLERANCE
        summary['terrain'].append(dict(kv, raised=raised))
        report(passed, 'terrain %s site %s: raised %s m (centre %s, ring %s, %s), want %s' % (
            kv.get('realm'), kv.get('site'), raised, kv.get('centre'), kv.get('ring'), kv.get('kind'), want))

    results[key] = dict(summary, passed=ok)
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--error-baseline', default=os.environ.get('LLPROBE_ERROR_BASELINE'),
                    help="a control boot's llprobe.json: fail on error lines it does not have")
    args = ap.parse_args()
    log = os.environ.get('VU_SERVER_LOG')
    instance = os.environ.get('VU_INSTANCE_DIR')
    if not log or not os.path.isfile(log):
        print('[check] FAIL no server log (VU_SERVER_LOG)')
        return 2
    with open(os.path.join(HERE, 'levels.json')) as f:
        levels = json.load(f)

    sys.path.insert(0, os.path.join(os.environ.get('VU_DEVENV_ROOT', ''), 'tools', 'e2e'))
    import gameclock
    clock = gameclock.default()
    server_only = os.environ.get('DEVENV_SERVER_CHECK_ONLY') == '1'

    # The level the server is on now is the first one; the rest are visited in levels.json order.
    def current_level():
        found = None
        for line in probe_lines(log):
            m = re.match(r'(?:evaluate|no expectations for) level=(\S+)', line)
            if m:
                found = m.group(1)
        return found

    if args.error_baseline and os.path.isfile(args.error_baseline):
        with open(args.error_baseline) as f:
            for level, result in json.load(f).items():
                for point in (result.get('terrain') or []) if isinstance(result, dict) else []:
                    if num(point.get('centre')) is None and str(point.get('kind', '')).startswith('object'):
                        CONTROL_COVERED.add((level, point.get('realm'), point.get('site')))

    try:
        current = clock.wait_until(current_level, LEVEL_TIMEOUT, poll=2.0, what='the probe reporting any level')
    except (gameclock.GameTimeout, gameclock.GameClockStalled) as e:
        print('[check] FAIL LevelLoaderProbe never reported (not staged, or the level never loaded): %s' % e)
        return 1
    print('[check] INFO server is on %s' % current, flush=True)
    order = sorted(levels, key=lambda k: (k != current, k))
    results, ok = {}, True
    rcon = None

    for index, key in enumerate(order):
        start = 0
        if index > 0 or key != current:
            if rcon is None:
                host, port = os.environ['VU_RCON_ADDR'].rsplit(':', 1)
                rcon = load_rcon().Rcon(host, int(port), rcon_password(instance), timeout=20).login()
            map_name, mode = key.rsplit('_', 1)   # game modes never contain '_', map names do (XP2_Factory)
            start = os.path.getsize(log)
            for words in (('mapList.clear',), ('mapList.add', map_name, mode, '1'),
                          ('mapList.setNextMapIndex', '0'), ('mapList.runNextRound',)):
                print('[check] rcon %s -> %s' % (' '.join(words), rcon.command(*words)), flush=True)

        def server_done():
            return level_block(probe_lines(log, start), key)

        try:
            block = clock.wait_until(server_done, LEVEL_TIMEOUT, poll=2.0, what='[LLPROBE] done level=' + key)
        except (gameclock.GameTimeout, gameclock.GameClockStalled) as e:
            print('[check] FAIL %s probe never reported: %s' % (key, e), flush=True)
            results[key] = {'passed': False, 'error': str(e)}
            ok = False
            continue

        dabs = levels[key].get('terrainDabs', 0)
        client = []
        if not server_only:
            # every level: a client must finish loading it (its Level:Loaded sends 'client level=KEY sites=N'),
            # then send one line per terrain site
            def client_done():
                lines = probe_lines(log, start)
                hello = [line for line in lines if line.startswith('client level=%s ' % key)]
                got = client_terrain(lines, key)
                return (hello, got) if hello and len(got) >= dabs else None
            try:
                hello, client = clock.wait_until(client_done, CLIENT_TIMEOUT, poll=2.0, what='client loads ' + key)
                print('[check] PASS %s a client loaded the level (%s)' % (key, hello[-1]), flush=True)
            except (gameclock.GameTimeout, gameclock.GameClockStalled):
                lines = probe_lines(log, start)
                client = client_terrain(lines, key)
                hello = [line for line in lines if line.startswith('client level=')]
                print('[check] FAIL %s %s; %d of %d terrain site(s) reported' % (
                    key, ('a client reported ' + '; '.join(hello[-3:])) if hello else
                    'no client finished loading the level in %d game s' % CLIENT_TIMEOUT, len(client), dabs), flush=True)
                ok = False
            client = client[-dabs:] if dabs else []
        ok = evaluate(key, block, client, results) and ok

    if rcon is not None:
        rcon.close()
    # no errors a control boot (the same mods with the released level loader) does not have too:
    # --error-baseline = that boot's llprobe.json
    results['_errors'] = error_lines(log)
    baseline = args.error_baseline
    if baseline:
        with open(baseline) as f:
            known = set(json.load(f).get('_errors') or [])
            f.seek(0)
            control = json.load(f)
        for level, result in results.items():
            mine = (result.get('doubled') or {}) if isinstance(result, dict) else {}
            other = control.get(level)
            theirs = (other.get('doubled') or {}) if isinstance(other, dict) else {}
            for category, count in sorted(mine.items()):
                if category in theirs:
                    more = count > theirs[category]
                    print('[check] %s %s %s built twice at one spot: %d, control boot %d' % (
                        'FAIL' if more else 'PASS', level, category, count, theirs[category]), flush=True)
                    ok = ok and not more
        new = [e for e in results['_errors'] if e not in known]
        results['_newErrors'] = new
        print('[check] %s errors: %d in this boot, %d not in the control boot%s' % (
            'FAIL' if new else 'PASS', len(results['_errors']), len(new),
            ''.join('\n[check]   new: ' + e for e in new[:10])), flush=True)
        ok = ok and not new
    else:
        print('[check] INFO errors: %d line(s) in the server log (no LLPROBE_ERROR_BASELINE to compare with)'
              % len(results['_errors']), flush=True)
    # Client errors are a separate realm, attributed to this exact control artifact.
    # Never use server errors as a client allowlist or silently accept an older baseline.
    client_log = os.environ.get('LLPROBE_CLIENT_LOG', '/tmp/vu-client.log')
    client_errors = error_lines(client_log) if os.path.isfile(client_log) else None
    results['_clientErrors'] = client_errors
    results['_clientErrorComparison'] = {'log': client_log, 'baseline': baseline, 'status': 'NOT VERIFIED'}
    if not server_only:
        if client_errors is None:
            print('[check] FAIL client error log unavailable: ' + client_log, flush=True)
            ok = False
        elif baseline:
            with open(baseline) as f:
                client_control = json.load(f).get('_clientErrors')
            if not isinstance(client_control, list):
                print('[check] FAIL control artifact lacks client errors; rerun control: ' + baseline, flush=True)
                ok = False
            else:
                new_client = sorted(set(client_errors) - set(client_control))
                results['_newClientErrors'] = new_client
                results['_clientErrorComparison']['status'] = 'FAIL' if new_client else 'PASS'
                print('[check] %s client errors: %d new against %s%s' % (
                    'FAIL' if new_client else 'PASS', len(new_client), baseline,
                    ''.join('\n[check]   new client: ' + e for e in new_client)), flush=True)
                ok = ok and not new_client
        else:
            results['_clientErrorComparison']['status'] = 'BASELINE RECORDED'
            print('[check] INFO client errors recorded for this control boot: %d' % len(client_errors), flush=True)
    evidence = os.environ.get('VU_EVIDENCE_DIR')
    if evidence:
        os.makedirs(evidence, exist_ok=True)
        with open(os.path.join(evidence, 'llprobe.json'), 'w') as f:
            json.dump(results, f, indent=1, sort_keys=True)
    print('[check] %s LevelLoaderProbe: %d level(s)' % ('PASS' if ok else 'FAIL', len(order)), flush=True)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
