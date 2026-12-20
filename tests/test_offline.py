"""Offline tests: no Rime, no game. python -m unittest discover -s tests"""
import copy
import json
import os
import sys
import tempfile
import unittest
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import ebx_json  # noqa: E402
import ebx_to_rime  # noqa: E402
import save_model  # noqa: E402
import toc  # noqa: E402

FIXTURES = os.path.join(HERE, 'fixtures', 'in', 'map_saves')


def load(name):
    with open(os.path.join(FIXTURES, name)) as f:
        return json.load(f)


class Classify(unittest.TestCase):
    def setUp(self):
        self.save = load('MP_001_Synthetic.json')
        self.by_guid = save_model.index_save(self.save['data'])

    def categories(self):
        return {save_model.guid_key(o['guid'])[-2:]: save_model.classify(o, self.by_guid) for o in self.save['data']}

    def test_every_category(self):
        cats = self.categories()
        self.assertEqual(cats['01'], save_model.CUSTOM)
        self.assertEqual(cats['05'], save_model.CUSTOM_REMOVED)
        self.assertEqual(cats['0a'], save_model.CUSTOM_CHILD)
        self.assertEqual(cats['0c'], save_model.CUSTOM_CHILD_ORPHAN)
        self.assertEqual(cats['14'], save_model.VANILLA_MOVED)
        self.assertEqual(cats['15'], save_model.VANILLA_DELETED)
        self.assertEqual(cats['16'], save_model.PREFAB_CHILD_MOVED)
        self.assertEqual(cats['17'], save_model.PREFAB_CHILD_DELETED)   # disabled counts as deleted

    def test_child_with_overrides_is_unrepresentable(self):
        child = next(o for o in self.save['data'] if o['guid'].endswith('0A'))
        child['overrides'] = {'.x': {}}
        self.assertEqual(save_model.classify(child, self.by_guid), save_model.CUSTOM_CHILD_EDITED)

    def test_child_local_transform_is_consistent_across_rotated_instances(self):
        comparable, groups, inconsistent = save_model.child_consistency(self.save['data'], self.by_guid)
        self.assertEqual((comparable, inconsistent), (2, []))

    def test_moved_child_is_detected(self):
        data = copy.deepcopy(self.save['data'])
        moved = next(o for o in data if o['guid'].endswith('0B'))
        moved['transform']['trans']['y'] += 3
        # two instances disagree; a third agreeing one makes the moved child the odd one out
        third = copy.deepcopy(next(o for o in data if o['guid'].endswith('02')))
        third['guid'] = 'F1C70000-0000-0000-0000-0000000000FF'
        third['transform']['trans'] = {'x': 0, 'y': 0, 'z': 0}
        third_child = copy.deepcopy(next(o for o in data if o['guid'].endswith('0A')))
        third_child['guid'] = 'F1C70000-0000-0000-0000-0000000000FE'
        third_child['parentData']['guid'] = third['guid']
        third_child['transform']['trans'] = {'x': 1, 'y': 0, 'z': 0}
        data += [third, third_child]
        _, _, inconsistent = save_model.child_consistency(data, save_model.index_save(data))
        self.assertEqual(inconsistent, [save_model.guid_key(moved['guid'])])


class Process(unittest.TestCase):
    def bake(self, save, **kw):
        overrides, blueprint_wide = ebx_json.build_override_partitions(save, 'MP_001')
        return ebx_json.process_save_file(save, 'CustomLevels/MP_001/ConquestLarge0', {}, overrides, blueprint_wide,
                                          **kw)

    def test_emits_and_excludes(self):
        ebx, excluded = self.bake(load('MP_001_Synthetic.json'))
        own = ebx_json.level_guid('CustomLevels/MP_001/ConquestLarge0', 'worldpart-reference')
        rods = {k for k, v in ebx['Instances'].items() if 'BlueprintTransform' in v and k != own}
        g = 'f1c70000-0000-0000-0000-0000000000'
        self.assertEqual(rods, {g + n for n in ('01', '02', '03', '04', '14', '16')})
        gone = {i.lower() for v in excluded.values() for i in v}
        self.assertEqual(gone, {'f1c70000-00e0-0000-0000-00000000000%d' % n for n in (1, 2, 3, 4)})
        # the moved prefab child is excluded in ITS prefab's partition, not the level's
        self.assertIn('F1C70000-00B0-0000-0000-000000000007', excluded)

    def test_transient_banger_placements_are_emitted_last(self):
        save = load('MP_001_Synthetic.json')
        ebx, _ = self.bake(save)
        wpd = next(v for v in ebx['Instances'].values() if v.get('$type') == 'WorldPartData')
        order = [r['InstanceGuid'] for r in wpd['Objects']]
        first = next(o for o in save['data'] if str(o['guid']).lower() == order[0])
        transient = {str(first['blueprintCtrRef']['partitionGuid']).upper(): {'Name': 'x', 'TimeToLive': 60.0}}
        ebx, _ = self.bake(save, transient=transient)
        wpd = next(v for v in ebx['Instances'].values() if v.get('$type') == 'WorldPartData')
        late = [str(o['guid']).lower() for o in save['data']
                if str(o['blueprintCtrRef']['partitionGuid']).upper() in transient]
        moved = [r['InstanceGuid'] for r in wpd['Objects']]
        self.assertEqual(sorted(moved), sorted(order))
        self.assertEqual(moved[-len([g for g in late if g in order]):], [g for g in order if g in late])
        self.assertEqual(moved[:len(order) - len([g for g in late if g in order])], [g for g in order if g not in late])
        # IndexInBlueprint follows the emitted order
        self.assertEqual([ebx['Instances'][g]['IndexInBlueprint'] for g in moved],
                         sorted(ebx['Instances'][g]['IndexInBlueprint'] for g in moved))

    def test_override_repoints_only_that_instance(self):
        save = load('MP_001_Synthetic.json')
        ebx, _ = self.bake(save)
        lamp = ebx['Instances']['f1c70000-0000-0000-0000-000000000004']
        expected = str(uuid.uuid5(ebx_json.OVERRIDE_PARTITION_NS, 'f1c70000-0000-0000-0000-000000000004'))
        self.assertEqual(lamp['Blueprint']['PartitionGuid'], expected)
        registry = ebx['Instances'][ebx_json.level_guid('CustomLevels/MP_001/ConquestLarge0', 'registry')]
        self.assertIn(expected, [r['PartitionGuid'] for r in registry['BlueprintRegistry']])

    def test_override_reference_to_an_unnamed_partition_refuses(self):
        # a reference to a container outside the override that the serializer wrote with the zero partition
        # guid (VEXT reports none for one reached through another container): stripping it shipped objects
        # with no mesh, and a client never finished loading the level
        save = load('MP_001_Synthetic.json')
        light = save['ebx'][0]['partition']['$instances'][1]
        light['$fields']['Mesh'] = {'$type': 'MeshAsset', '$ref': True, '$value': {
            '$instanceGuid': '24A42519-0000-0000-0000-000000000001', '$partitionGuid': ebx_to_rime.ZERO_GUID}}
        with self.assertRaises(ebx_json.UnrepresentableObjects):
            ebx_json.build_override_partitions(save, 'MP_001')
        overrides, _ = ebx_json.build_override_partitions(save, 'MP_001', allow_drops=True)
        self.assertNotIn('24a42519', json.dumps(overrides).lower())

    def test_unrepresentable_refuses_unless_allowed(self):
        save = load('MP_001_Synthetic.json')
        next(o for o in save['data'] if o['guid'].endswith('0A'))['isDeleted'] = True
        with self.assertRaises(ebx_json.UnrepresentableObjects):
            self.bake(save)
        self.bake(save, allow_drops=True)

    def test_custom_child_of_an_excluded_prefab_child_is_restored(self):
        # moving a level prefab's child excludes that child in EVERY instance of the prefab; custom
        # instances of the same prefab keep their copies as their own ReferenceObjectData
        save = load('MP_001_Synthetic.json')
        child = next(o for o in save['data'] if o['guid'].endswith('0A'))
        moved = next(o for o in save['data'] if o['guid'].endswith('16'))
        moved['originalRef'] = dict(child['originalRef'])
        by_guid = save_model.index_save(save['data'])
        restored = save_model.restored_children(save['data'], by_guid)
        g = 'f1c70000-0000-0000-0000-0000000000'
        self.assertEqual(restored, {save_model.guid_key(g + '0a'), save_model.guid_key(g + '0b')})
        ebx, _ = self.bake(save)
        self.assertIn(g + '0a', ebx['Instances'])
        self.assertIn(g + '0b', ebx['Instances'])

    def test_child_of_another_prefab_with_the_same_guids_is_not_restored(self):
        # a different prefab (another partition) carrying ReferenceObjectData with the same instance guids is
        # not excluded: its child is still built by it, and restoring it would build it twice
        save = load('MP_001_Synthetic.json')
        child = next(o for o in save['data'] if o['guid'].endswith('0A'))
        next(o for o in save['data'] if o['guid'].endswith('16'))['originalRef'] = dict(child['originalRef'])
        other = next(o for o in save['data'] if o['guid'].endswith('03'))
        other['blueprintCtrRef']['partitionGuid'] = 'F1C70000-00B0-0000-0000-0000000000AA'
        restored = save_model.restored_children(save['data'], save_model.index_save(save['data']))
        self.assertEqual(restored, {'f1c70000-0000-0000-0000-00000000000a'})

    def test_nil_original_ref_is_no_reference(self):
        # MapEditor writes a missing originalRef as tostring(nil); it must not become a "nil" guid
        save = load('MP_001_Synthetic.json')
        obj = next(o for o in save['data'] if o['guid'].endswith('01'))
        obj['originalRef'] = {'instanceGuid': 'nil', 'partitionGuid': 'nil'}
        self.assertEqual(save_model.original_ref(obj), {})
        self.assertEqual(save_model.original_ref({'originalRef': {'instanceGuid': '', 'partitionGuid': ''}}), {})
        ebx, excluded = self.bake(save)
        self.assertNotIn('"nil"', json.dumps(ebx))
        self.assertNotIn('"nil"', json.dumps(excluded))

    def test_level_guids_are_deterministic_and_distinct(self):
        a, _ = self.bake(load('MP_001_Synthetic.json'))
        b, _ = self.bake(load('MP_001_Synthetic.json'))
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        roles = ('partition', 'subworld', 'descriptor', 'registry', 'worldpart', 'worldpart-reference')
        self.assertEqual(len({ebx_json.level_guid('X', r) for r in roles}), len(roles))
        self.assertNotEqual(ebx_json.level_guid('CustomLevels/A', 'partition'), ebx_json.level_guid('CustomLevels/B', 'partition'))

    def test_index_in_blueprint_fits_uint16(self):
        save = load('XP1_001_Synthetic.json')
        template = save['data'][0]
        save['data'] = []
        for n in range(ebx_json.MAX_OBJECT_INDEX - ebx_json.FIRST_OBJECT_INDEX + 2):
            o = copy.deepcopy(template)
            o['guid'] = 'F1C70000-1111-0000-0000-%012X' % n
            save['data'].append(o)
        with self.assertRaises(ebx_json.UnrepresentableObjects):
            self.bake(save)


class Toc(unittest.TestCase):
    def fake_toc(self, tag):
        # magic + padding up to the payload, then an anonymous DbObject whose first field is `tag`
        body = b'\x0f' + b'tag\x00' + tag + b'\x00'
        payload = b'\x82' + bytes([len(body)]) + body
        return toc.MAGIC + b'\x00' * (toc.PAYLOAD_OFFSET - len(toc.MAGIC)) + payload

    def test_tag_is_replaced_deterministically(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'X.toc')
            with open(path, 'wb') as f:
                f.write(self.fake_toc(os.urandom(16)))
            toc.set_deterministic_tag(path, 'Win32/CustomLevels/X/X')
            self.assertEqual(toc.read_tag(path), uuid.UUID(bytes_le=toc.tag_for('Win32/CustomLevels/X/X')))
            first = open(path, 'rb').read()
            toc.set_deterministic_tag(path, 'Win32/CustomLevels/X/X')
            self.assertEqual(open(path, 'rb').read(), first)

    def test_unknown_layout_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'X.toc')
            with open(path, 'wb') as f:
                f.write(b'\x00' * 700)
            with self.assertRaises(Exception):
                toc.set_deterministic_tag(path, 'X')


class TerrainData(unittest.TestCase):
    def test_strokes_are_written_for_the_runtime(self):
        save = load('MP_001_Synthetic.json')
        with tempfile.TemporaryDirectory() as d:
            ebx_json.save_lua_terrain_edits(save['terrainEdits'], 'MP_001', 'ConquestLarge0', d)
            path = os.path.join(d, ebx_json.LUA_LEVELS_PATH, 'MP_001', 'MP_001_ConquestLarge0_Terrain.lua')
            text = open(path).read()
        self.assertTrue(text.startswith('return [['))
        strokes = json.loads(text[len('return [['):text.rindex(']]')])
        self.assertEqual([s['dabs'] for s in strokes], [s['dabs'] for s in save['terrainEdits']])



class SubWorldParents(unittest.TestCase):
    def test_parents_are_written_for_the_runtime_and_removed_when_gone(self):
        with tempfile.TemporaryDirectory() as d:
            ebx_json.save_subworld_parents_lua({'XP5_002/ConquestLarge0': ['Levels/XP5_002/Conquest', 'Levels/XP5_002/CQL'],
                                                'MP_001/RushLarge0': 'Levels/MP_001/Rush'}, d)
            path = os.path.join(d, ebx_json.LUA_LEVELS_PATH, 'SubWorldParents.lua')
            text = open(path).read()
            self.assertEqual(json.loads(text[len('return [['):text.rindex(']]')]),
                             {'xp5_002/conquestlarge0': ['levels/xp5_002/conquest', 'levels/xp5_002/cql'],
                              'mp_001/rushlarge0': ['levels/mp_001/rush']})
            ebx_json.save_subworld_parents_lua(None, d)
            self.assertFalse(os.path.exists(path))



class ContentRegistry(unittest.TestCase):
    def test_carried_entries_are_listed_once(self):
        ebx = ebx_json.create_initial_partition_struct('CustomLevels/XP5_002/Main', 'CustomLevels/XP5_002/ConquestLarge0')
        swd = ebx['Instances'][ebx['PrimaryInstanceGuid']]
        rc = ebx['Instances'][swd['RegistryContainer']['InstanceGuid']]
        blueprints = len(rc['BlueprintRegistry'])
        wreck = {'RegistryContainer.EntityRegistry': [{'PartitionGuid': '2d37f1e5-0ca2-11de-82e0-aced01fd4b56',
                                                       'InstanceGuid': '2d37f1e7-0ca2-11de-82e0-aced01fd4b56'}],
                 'RegistryContainer.BlueprintRegistry': [{'PartitionGuid': '2d37f1e5-0ca2-11de-82e0-aced01fd4b56',
                                                          'InstanceGuid': '2d37f1e6-0ca2-11de-82e0-aced01fd4b56'}]}
        self.assertEqual(ebx_json.add_content_registry(ebx, wreck), 2)
        self.assertEqual(rc['EntityRegistry'], wreck['RegistryContainer.EntityRegistry'])
        self.assertEqual(len(rc['BlueprintRegistry']), blueprints + 1)
        # upper case is the same entry: nothing is listed twice
        again = {k: [{g: x.upper() for g, x in r.items()} for r in v] for k, v in wreck.items()}
        self.assertEqual(ebx_json.add_content_registry(ebx, again), 0)
        self.assertEqual(len(rc['EntityRegistry']), 1)


class InGameTestcase(unittest.TestCase):
    def test_children_keep_multiplicity_and_exclusions_keep_owner(self):
        sys.path.insert(0, os.path.join(HERE, 'ingame'))
        import make_testcase
        child = dict(origin=3, guid='A', blueprintCtrRef={'instanceGuid': 'CHILD'},
                     transform={'trans': dict(x=1, y=2, z=3)}, parentData={'guid': 'P'})
        parent = dict(origin=2, guid='P', blueprintCtrRef={'instanceGuid': 'PREFAB'},
                      transform=child['transform'])
        deleted = [dict(origin=1, isDeleted=True, guid=g,
                        originalRef={'instanceGuid': 'SHARED', 'partitionGuid': g}) for g in ['X', 'Y']]
        effect = dict(parent, guid='FX', blueprintCtrRef={'instanceGuid': 'asset', 'typeName': 'EffectBlueprint'})
        cats, _, _, _ = make_testcase.expectations({'data': [child, dict(child, guid='B'), parent, effect] + deleted})
        self.assertEqual(len(cats['customChild']), 2)
        self.assertEqual(len(cats['originalGone']), 2)
        self.assertEqual(cats['customUnobserved'], [('fx', 'EffectBlueprint', 'ASSET', 1., 2., 3.)])

    def test_boolean_override_is_expected_as_a_lua_boolean(self):
        sys.path.insert(0, os.path.join(HERE, 'ingame'))
        import make_testcase
        save = load('MP_001_Synthetic.json')
        obj = next(o for o in save['data'] if save['ebx'][0]['objectGuid'].lower() == str(o['guid']).lower())
        part = copy.deepcopy(save['ebx'][0]['partition'])
        inst = part['$instances'][0]
        inst['$fields']['ExcludeFromNearbyObjectDestruction'] = {'$value': True}
        obj['overrides'] = {'object.excludeFromNearbyObjectDestruction': {'field': 'object', 'type': 'GameObjectData', 'value': {
            'field': 'excludeFromNearbyObjectDestruction', 'type': 'Boolean', 'value': True}}}
        save['ebx'] = [dict(save['ebx'][0], partition=part)]
        rows = make_testcase.override_expectations(save)
        self.assertEqual([(r[4], r[5]) for r in rows], [('excludeFromNearbyObjectDestruction', True)])
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'x.lua')
            make_testcase.write_expect_lua(path, {}, [], rows)
            with open(path) as f:
                self.assertIn("'excludeFromNearbyObjectDestruction',true}", f.read())


if __name__ == '__main__':
    unittest.main()
