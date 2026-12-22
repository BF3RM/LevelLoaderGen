#!/usr/bin/env python3
"""Build the in-engine test case: generator inputs plus the LevelLoaderProbe mod that checks them.

    python3 tests/ingame/make_testcase.py --save XP1_001_Karkand.json --save MP_001_BAKETEST.json \
        --terrain XP1_001 --out /tmp/llcase

writes

    <out>/in/map_saves/*.json   the saves, with synthetic terrain strokes added to the --terrain map(s)
    <out>/LevelLoaderProbe/     the probe mod (tests/ingame/probe) with one expectation file per level

Generate a level mod from <out>/in with generate.py, stage it next to the probe and read the probe's
[LLPROBE] lines (tests/ingame/probe/devenv/check does). The expectations come from the save through
save_model, the same classification the generator and report.py use, but the probe checks them against
what the ENGINE instantiated, so a generator bug cannot hide behind a shared mistake in the report.

Terrain sites are chosen from the save itself (custom objects, spread across the map, deterministic), as
MapEditor saves from RM carry no terrain edits of their own. The strokes are one dab each, in MapEditor's
format, so they exercise the same decoding path as a real save.
"""
import argparse
import json
import os
import shutil
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

import save_model  # noqa: E402
from ebx_json import OVERRIDE_PARTITION_NS  # noqa: E402

TERRAIN_SITES = 3
TERRAIN_RADIUS = 8.0
TERRAIN_DELTA = 4.0


def lua_str(s):
    return "'" + str(s).replace('\\', '\\\\').replace("'", "\\'") + "'"


def pos(obj):
    t = obj['transform']['trans']
    return float(t['x']), float(t['y']), float(t['z'])


# Blueprint types EntityFactory:CreateFromBlueprint never sees (effects are spawned by the effect manager), so the
# probe cannot find them by their ReferenceObjectData; they are counted and reported, not checked.
UNOBSERVED_TYPES = {'EffectBlueprint'}


def bp_type(obj):
    """Blueprint type, so a miss count can say WHICH kind of object the engine did not build."""
    return (obj.get('blueprintCtrRef') or {}).get('typeName') or '?'


def terrain_sites(data, by_guid, count=TERRAIN_SITES):
    """Deterministic, spread out: custom objects sorted by guid, greedily kept when >= 60 m from the others."""
    custom = sorted((o for o in data if save_model.classify(o, by_guid) == save_model.CUSTOM),
                    key=lambda o: save_model.guid_key(o['guid']))
    sites = []
    for obj in custom:
        x, _, z = pos(obj)
        if all((x - sx) ** 2 + (z - sz) ** 2 >= 60.0 ** 2 for sx, sz in sites):
            sites.append((round(x, 1), round(z, 1)))
        if len(sites) == count:
            break
    return sites


def add_terrain(save, sites):
    strokes = save.setdefault('terrainEdits', [])
    for index, (x, z) in enumerate(sites):
        strokes.append({'id': 'llprobe-%d' % (index + 1), 'op': 'raise', 'author': 'LevelLoaderProbe',
                        'dabs': '%g,%g,%g,%g' % (x, z, TERRAIN_RADIUS, TERRAIN_DELTA)})


def decode_dabs(text):
    out = []
    for dab in text.split(';'):
        if dab.strip():
            x, z, r, d = (float(v) for v in dab.split(','))
            out.append((x, z, r, d))
    return out


def override_leaves(node):
    """(field, value) for every printable leaf of a MapEditor override chain."""
    if not isinstance(node, dict):
        return
    inner = node.get('value')
    if isinstance(inner, dict):
        yield from override_leaves(inner)
    elif 'field' in node and inner is not None:
        yield node['field'], inner


def override_expectations(save):
    by_object = {str(o['guid']).lower(): o for o in save.get('data') or []}
    out = []
    for entry in save.get('ebx') or []:
        object_guid = str(entry.get('objectGuid') or '').strip().lower()
        partition = entry.get('partition')
        obj = by_object.get(object_guid)
        if not object_guid or not partition or obj is None:
            continue
        partition_guid = str(uuid.uuid5(OVERRIDE_PARTITION_NS, object_guid)).upper()
        for chain in (obj.get('overrides') or {}).values():
            for field, value in override_leaves(chain.get('value') if isinstance(chain, dict) else None):
                if not isinstance(value, (int, float)):   # numbers and booleans: what the probe can compare
                    continue
                for instance in partition.get('$instances') or []:
                    for name, fv in (instance.get('$fields') or {}).items():
                        if name.lower() == str(field).lower() and isinstance(fv, dict) and fv.get('$value') == value:
                            out.append((object_guid.upper(), partition_guid, str(instance['$guid']).upper(),
                                        instance['$type'], name[0].lower() + name[1:], value))
    return sorted(set(out))


def expectations(save):
    data = save.get('data') or []
    by_guid = save_model.index_save(data)
    cats = {k: [] for k in ('custom', 'customUnobserved', 'vanillaMoved', 'prefabChildMoved', 'customChild',
                            'originalGone', 'customRemoved')}
    shared = {}
    counts = {}
    for obj in data:
        cat = save_model.classify(obj, by_guid)
        counts[cat] = counts.get(cat, 0) + 1
        guid = save_model.guid_key(obj['guid'])
        original = save_model.original_ref(obj)
        if cat == save_model.CUSTOM and bp_type(obj) in UNOBSERVED_TYPES:
            # The effect manager bypasses EntityFactory, but its reference and
            # position can still be checked on the loaded subworld.
            cats['customUnobserved'].append((guid, bp_type(obj), save_model.guid_key(
                obj['blueprintCtrRef']['instanceGuid']).upper()) + pos(obj))
        elif cat == save_model.CUSTOM:
            cats['custom'].append((guid,) + pos(obj) + (bp_type(obj),))
        elif cat == save_model.VANILLA_MOVED:
            cats['vanillaMoved'].append((guid,) + pos(obj) + (bp_type(obj),))
        elif cat == save_model.PREFAB_CHILD_MOVED:
            cats['prefabChildMoved'].append((guid,) + pos(obj) + (bp_type(obj),))
        elif cat == save_model.CUSTOM_CHILD:
            cats['customChild'].append((save_model.guid_key(obj['blueprintCtrRef']['instanceGuid']),) + pos(obj)
                                      + (bp_type(obj),))
        elif cat == save_model.CUSTOM_REMOVED:
            cats['customRemoved'].append(guid)
        if cat in save_model.EXCLUDES_ORIGINAL or (obj.get('origin') == save_model.ORIGIN_CUSTOM
                                                    and original.get('instanceGuid')):
            if original.get('instanceGuid'):
                # where the edit placed the object, if it placed it: the engine may report that copy's parent as
                # the original reference, so an instantiation there is the edit, not the original surviving
                placed = pos(obj) if cat in save_model.EMITS_ROD and not save_model.is_removed(obj) else ()
                # by partition too: another prefab can carry a ReferenceObjectData with the same instance guid
                cats['originalGone'].append((save_model.guid_key(original['instanceGuid']),
                                             save_model.guid_key(original.get('partitionGuid')).upper()) + placed)
        if cat in (save_model.PREFAB_CHILD_MOVED, save_model.PREFAB_CHILD_DELETED) and original.get('partitionGuid'):
            key = save_model.guid_key(original['partitionGuid'])
            shared[key] = shared.get(key, 0) + 1
    gone = {}
    for e in cats['originalGone']:   # one row per original; keep a placed position over none
        key = e[:2]  # an instance GUID can belong to several partitions
        if len(e) > len(gone.get(key, ())):
            gone[key] = e
    cats['originalGone'] = list(gone.values())
    for k in cats:
        # Children use blueprint and position, not a unique ROD. Two saved
        # parents can legitimately put identical children at the same point.
        cats[k] = sorted(cats[k] if k == 'customChild' else set(cats[k]), key=str)
    return cats, sorted(shared.items()), override_expectations(save), counts


def lua_value(v):
    if isinstance(v, str):
        return lua_str(v)
    if isinstance(v, bool):
        return 'true' if v else 'false'
    return repr(v)


def write_expect_lua(path, cats, shared, overrides):
    def row(values):
        return '{' + ','.join(lua_value(v) for v in values) + '}'

    def guid(v):
        # the engine's tostring(Guid) is upper case; the probe compares strings
        if isinstance(v, str):
            return v.upper()
        return (v[0].upper(),) + tuple(v[1:])

    lines = ['-- generated by tests/ingame/make_testcase.py from the save; do not edit', 'return {']
    for key, entries in cats.items():
        lines.append('\t%s = {' % key)
        for e in entries:
            e = guid(e)
            lines.append('\t\t%s,' % (lua_str(e) if isinstance(e, str) else row(e)))
        lines.append('\t},')
    lines.append('\tsharedPrefabs = {')
    for partition, edited in shared:
        lines.append('\t\t%s,' % row((partition.upper(), edited)))
    lines.append('\t},')
    lines.append('\toverrides = {')
    for o in overrides:
        lines.append('\t\t%s,' % row(o))
    lines.append('\t},')
    lines.append('}')
    with open(path, 'w', newline='\n') as f:
        f.write('\n'.join(lines) + '\n')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--save', action='append', required=True, help='a MapEditor save (repeatable)')
    ap.add_argument('--terrain-heights', metavar='EXPECT', help="mapeditor_check.py's project.expect.json: for the "
                    'first --save, check the ground height at the points it measured instead of a raise per dab')
    ap.add_argument('--mode', help='the gamemode the server runs, when the level loader maps the saves onto it '
                    '(gamemode_map.json, e.g. AdvanceAndSecureStd under RealityMod)')
    ap.add_argument('--terrain', action='append', default=[], help='map name to add synthetic terrain strokes to')
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    saves_dir = os.path.join(args.out, 'in', 'map_saves')
    mod_dir = os.path.join(args.out, 'LevelLoaderProbe')
    for d in (os.path.join(args.out, 'in'), mod_dir):
        if os.path.isdir(d):
            shutil.rmtree(d)
    os.makedirs(saves_dir)
    shutil.copytree(os.path.join(HERE, 'probe'), mod_dir)
    os.makedirs(os.path.join(mod_dir, 'ext', 'Server', 'Expect'))
    os.makedirs(os.path.join(mod_dir, 'ext', 'Shared', 'Terrain'))

    summary = {}
    for save_path in args.save:
        with open(save_path, encoding='utf-8') as f:
            save = json.load(f)
        header = save['header']
        key = '%s_%s' % (header['mapName'], args.mode or header['gameModeName'])
        data = save.get('data') or []
        if header['mapName'] in args.terrain:
            add_terrain(save, terrain_sites(data, save_model.index_save(data)))
        with open(os.path.join(saves_dir, os.path.basename(save_path)), 'w', encoding='utf-8', newline='\n') as f:
            json.dump(save, f)

        cats, shared, overrides, counts = expectations(save)
        write_expect_lua(os.path.join(mod_dir, 'ext', 'Server', 'Expect', key + '.lua'), cats, shared, overrides)

        sites = [d for s in save.get('terrainEdits') or [] for d in decode_dabs(s['dabs'])]
        if args.terrain_heights and save_path == args.save[0]:
            # the points the editor measured for the first save (mapeditor_check.py's project.expect.json): the
            # height the ground has there with the edit, instead of a raise per dab, which overlapping dabs of a
            # real stroke do not have
            with open(args.terrain_heights, encoding='utf-8') as f:
                points = json.load(f).get('terrainPoints') or []
            sites = [(round(x, 2), round(z, 2), 0.0, 0.0, y) for x, z, y in points]
        with open(os.path.join(mod_dir, 'ext', 'Shared', 'Terrain', key + '.lua'), 'w', newline='\n') as f:
            f.write('return {\n' + ''.join('\t{%s},\n' % ', '.join(repr(v) for v in d) for d in sites) + '}\n')

        summary[key] = {'categories': counts, 'expect': {k: len(v) for k, v in cats.items()},
                        'overrides': len(overrides), 'sharedPrefabs': shared, 'terrainDabs': len(sites)}

    with open(os.path.join(mod_dir, 'devenv', 'levels.json'), 'w', newline='\n') as f:
        json.dump(summary, f, indent=1, sort_keys=True)
        f.write('\n')
    print(json.dumps(summary, indent=1, sort_keys=True))


if __name__ == '__main__':
    main()
