#!/usr/bin/env python3
"""Write the synthetic MapEditor saves the offline tests and CI build (tests/fixtures/in/map_saves).

Every guid, name and value here is invented: the fixtures exercise each save category the generator
handles without carrying a byte of game data. Run it again after changing it; the JSON is committed so a
reviewer can read exactly what CI builds.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ZERO = '00000000-0000-0000-0000-000000000000'


def g(n, group=0):
    return 'F1C70000-%04X-0000-0000-%012X' % (group, n)


def transform(x, y, z, yaw=False):
    left, fwd = ({'x': 0, 'y': 0, 'z': -1.0}, {'x': 1.0, 'y': 0, 'z': 0}) if yaw else \
        ({'x': 1.0, 'y': 0, 'z': 0}, {'x': 0, 'y': 0, 'z': 1.0})
    return {'left': left, 'up': {'x': 0, 'y': 1.0, 'z': 0}, 'forward': fwd, 'trans': {'x': x, 'y': y, 'z': z}}


def bp(n, type_name='ObjectBlueprint', name=None):
    return {'partitionGuid': g(n, 0xB0), 'instanceGuid': g(n, 0xB1), 'typeName': type_name,
            'name': name or 'Synthetic/Blueprint_%d' % n}


WORLD = {'partitionGuid': g(1, 0xA0), 'primaryInstanceGuid': g(1, 0xA1), 'guid': g(1, 0xA2), 'typeName': 'WorldPartData'}


def custom(n, blueprint, t, **extra):
    o = {'guid': g(n), 'origin': 2, 'name': blueprint['name'], 'blueprintCtrRef': blueprint, 'transform': t,
         'variation': 0, 'parentData': WORLD, 'timeStamp': n}
    o.update(extra)
    return o


def child(n, parent, blueprint, t, original):
    return {'guid': g(n), 'origin': 3, 'name': blueprint['name'], 'blueprintCtrRef': blueprint, 'transform': t,
            'variation': 0, 'timeStamp': n,
            'originalRef': {'partitionGuid': parent['blueprintCtrRef']['partitionGuid'], 'instanceGuid': original,
                            'typeName': 'ReferenceObjectData'},
            'parentData': {'partitionGuid': 'nil', 'primaryInstanceGuid': parent['guid'], 'guid': parent['guid'],
                           'typeName': parent['blueprintCtrRef']['typeName']}}


def vanilla(n, blueprint, t, original, parent_type='WorldPartData', parent_partition=None, **extra):
    o = {'guid': g(n), 'origin': 1, 'name': blueprint['name'], 'blueprintCtrRef': blueprint, 'transform': t,
         'variation': 0, 'timeStamp': n,
         'originalRef': {'partitionGuid': parent_partition or WORLD['partitionGuid'], 'instanceGuid': original,
                         'typeName': 'ReferenceObjectData'},
         'parentData': {'partitionGuid': parent_partition or WORLD['partitionGuid'], 'guid': g(n, 0xC0),
                        'primaryInstanceGuid': g(n, 0xC1), 'typeName': parent_type}}
    o.update(extra)
    return o


def override_partition(object_guid, light, radius):
    return {'$guid': object_guid, '$name': 'CustomBlueprints/' + object_guid.lower(), '$primaryInstance': object_guid,
            '$instances': [
                {'$type': 'SpatialPrefabBlueprint', '$guid': object_guid, '$fields': {
                    'Name': {'$type': 'CString', '$value': 'Synthetic/LightPrefab'},
                    'Objects': {'$type': 'GameObjectData', '$array': True, '$ref': True,
                                '$value': [{'$partitionGuid': ZERO, '$instanceGuid': light}]}}},
                {'$type': 'PointLightEntityData', '$guid': light, '$fields': {
                    'Radius': {'$type': 'Float32', '$value': radius}}}]}


def moved_parts_partition(object_guid, parts):
    """The blueprint of its own that MapEditor saves for a placed prefab with changed children: a copy of the
    ReferenceObjectData of each, moved or excluded. parts: [(child guid, copy, blueprint, x, excluded)]."""
    def f(type_name, value, **extra):
        return {'$type': type_name, '$value': value, **extra}

    def vec(x, y, z):
        return f('Vec3', {'x': f('Single', x), 'y': f('Single', y), 'z': f('Single', z)})

    references = [{'$type': 'ReferenceObjectData', '$guid': copy, '$fields': {
        'BlueprintTransform': f('LinearTransform', {
            'right': vec(1, 0, 0), 'up': vec(0, 1, 0), 'forward': vec(0, 0, 1), 'trans': vec(x, 0, 0)}),
        'Blueprint': f('Blueprint', {'$partitionGuid': blueprint['partitionGuid'],
                                     '$instanceGuid': blueprint['instanceGuid']}, **{'$ref': True}),
        'Excluded': f('Boolean', excluded)}} for _, copy, blueprint, x, excluded in parts]
    return {'$guid': object_guid, '$name': 'CustomBlueprints/' + object_guid.lower(), '$primaryInstance': object_guid,
            '$parts': {child_guid: copy for child_guid, copy, _, _, _ in parts},
            '$instances': [{'$type': 'SpatialPrefabBlueprint', '$guid': object_guid, '$fields': {
                'Name': f('CString', 'Synthetic/PartsPrefab'),
                'Objects': f('GameObjectData', [{'$partitionGuid': ZERO, '$instanceGuid': copy} for _, copy, _, _, _ in parts],
                             **{'$array': True, '$ref': True})}}] + references}


def level_a():
    prefab = bp(2, 'SpatialPrefabBlueprint', 'Synthetic/Prefab')
    light_prefab = bp(3, 'SpatialPrefabBlueprint', 'Synthetic/LightPrefab')
    p1 = custom(1, bp(1), transform(10, 50, 10))
    p2 = custom(2, prefab, transform(20, 50, 20))
    p3 = custom(3, prefab, transform(40, 50, 20, yaw=True))
    lamp = custom(4, light_prefab, transform(60, 50, 20),
                  overrides={'.objects.1.radius': {'field': 'objects', 'type': 'GameObjectData', 'value': {
                      'field': '1', 'type': 'GameObjectData', 'guid': g(4),
                      'value': {'field': 'radius', 'type': 'Float32', 'value': 12, 'oldValue': 5}}}})
    parts_prefab = bp(4, 'SpatialPrefabBlueprint', 'Synthetic/PartsPrefab')
    p6 = custom(6, parts_prefab, transform(80, 50, 20))
    p7 = custom(7, parts_prefab, transform(90, 50, 20), isEnabled=False)
    data = [
        p1, p2, p3, lamp,
        custom(5, bp(1), transform(70, 50, 20), isDeleted=True),
        # the prefab instantiates these two; same local offset under both instances (p3 is rotated)
        child(10, p2, bp(10), transform(21, 50, 20), g(1, 0xD0)),
        child(11, p3, bp(10), transform(40, 50, 19, yaw=True), g(1, 0xD0)),
        # an orphan: its parent is not in the save any more
        child(12, {'guid': g(99), 'blueprintCtrRef': prefab}, bp(10), transform(0, 0, 0), g(1, 0xD0)),
        # a prefab with one child moved, one deleted and one replaced by an object of its own
        p6,
        dict(child(13, p6, bp(10), transform(85, 50, 20), g(1, 0xD0)), changedFields=['transform']),
        dict(child(14, p6, bp(10), transform(82, 50, 20), g(2, 0xD0)), isDeleted=True),
        dict(child(15, p6, bp(10), transform(83, 50, 20), g(3, 0xD0)), origin=2),
        # a disabled prefab disables its children with it
        p7, dict(child(16, p7, bp(10), transform(94, 50, 20), g(4, 0xD0)), isEnabled=False),
        vanilla(20, bp(20), transform(100, 50, 100), g(1, 0xE0)),
        vanilla(21, bp(21), transform(110, 50, 100), g(2, 0xE0), isDeleted=True),
        vanilla(22, bp(22), transform(120, 50, 100), g(3, 0xE0), parent_type='PrefabBlueprint',
                parent_partition=g(7, 0xB0)),
        vanilla(23, bp(23), transform(130, 50, 100), g(4, 0xE0), parent_type='SpatialPrefabBlueprint',
                parent_partition=g(8, 0xB0), isEnabled=False),
    ]
    return {
        'header': {'mapName': 'MP_001', 'gameModeName': 'ConquestLarge0', 'projectName': 'SYNTHETIC_A',
                   'saveVersion': '0.1.3', 'requiredBundles': {}},
        'data': data,
        'ebx': [{'objectGuid': g(4), 'name': 'CustomBlueprints/' + g(4).lower(),
                 'partition': override_partition(g(4), g(1, 0xF0), 12)},
                {'objectGuid': g(6), 'name': 'CustomBlueprints/' + g(6).lower(),
                 'partition': moved_parts_partition(g(6), [(g(13), g(2, 0xF0), bp(10), 5, False), (g(14), g(3, 0xF0), bp(10), 2, True),
                                                           (g(15), g(4, 0xF0), bp(10), 3, True)])}],
        'terrainEdits': [{'id': 's1', 'op': 'raise', 'author': 'synthetic', 'dabs': '10,10,8,2;12,10,8,2'},
                         {'id': 's2', 'op': 'lower', 'author': 'synthetic', 'dabs': '-40.5,7.25,12,-1.5'}],
    }


def level_b():
    return {
        'header': {'mapName': 'XP1_001', 'gameModeName': 'ConquestAssaultLarge0', 'projectName': 'SYNTHETIC_B',
                   'saveVersion': '0.1.1', 'requiredBundles': {}},
        'data': [custom(n, bp(30 + n % 3), transform(n * 3.5, 40, -n * 1.25)) for n in range(100, 140)],
    }


def main():
    out = os.path.join(HERE, 'in', 'map_saves')
    os.makedirs(out, exist_ok=True)
    for name, save in (('MP_001_Synthetic.json', level_a()), ('XP1_001_Synthetic.json', level_b())):
        with open(os.path.join(out, name), 'w', newline='\n') as f:
            json.dump(save, f, indent=1, sort_keys=True)
            f.write('\n')


if __name__ == '__main__':
    main()
