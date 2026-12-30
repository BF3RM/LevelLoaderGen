"""Offline tests: no Rime, no game. python -m unittest discover -s tests"""
import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import ebx_json  # noqa: E402
import ebx_to_rime  # noqa: E402
import report  # noqa: E402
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
        self.assertEqual(rods, {g + n for n in ('01', '02', '03', '04', '06', '0f', '14', '16')})
        gone = {i.lower() for v in excluded.values() for i in v}
        self.assertEqual(gone, {'f1c70000-00e0-0000-0000-00000000000%d' % n for n in (1, 2, 3, 4)})
        # the moved prefab child is excluded in ITS prefab's partition, not the level's
        self.assertIn('F1C70000-00B0-0000-0000-000000000007', excluded)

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

    def test_other_instances_of_a_changed_prefab_child_are_restored(self):
        # changing a child of a placed prefab (EBX fields, variation) makes it an object of its own that names
        # the ReferenceObjectData it came from. That one is excluded in every instance of the prefab, so the
        # same child of the other instance must be built on its own, or it is gone without a word.
        save = load('MP_001_Synthetic.json')
        g = 'f1c70000-0000-0000-0000-0000000000'
        changed = next(o for o in save['data'] if o['guid'].endswith('0A'))
        changed['origin'] = save_model.ORIGIN_CUSTOM
        ebx, excluded = self.bake(save)
        self.assertIn(changed['originalRef']['instanceGuid'], excluded[changed['originalRef']['partitionGuid']])
        self.assertIn(g + '0a', ebx['Instances'])
        self.assertIn(g + '0b', ebx['Instances'])

    def test_changed_parts_come_from_the_prefabs_own_blueprint(self):
        save = load('MP_001_Synthetic.json')
        g = 'f1c70000-0000-0000-0000-0000000000'
        copies = 'F1C70000-00F0-0000-0000-00000000000'
        replaced = next(o for o in save['data'] if o['guid'].endswith('0F'))
        # another placed instance of the prefab, with the part that is replaced in the first one
        other = next(o for o in save['data'] if o['guid'].endswith('02'))
        other['blueprintCtrRef'] = next(o for o in save['data'] if o['guid'].endswith('06'))['blueprintCtrRef']
        next(o for o in save['data'] if o['guid'].endswith('0A'))['originalRef'] = replaced['originalRef']
        ebx, excluded = self.bake(save)
        prefab = ebx['Instances'][g + '06']
        self.assertEqual(prefab['Blueprint']['InstanceGuid'], g + '06')
        # the moved and the deleted one are built, or not, by the prefab; the replaced one is an object
        self.assertNotIn(g + '0d', ebx['Instances'])
        self.assertNotIn(g + '0e', ebx['Instances'])
        self.assertIn(g + '0f', ebx['Instances'])
        # nothing is taken out of the shared prefab, so the other instance still has all its parts
        self.assertNotIn(replaced['originalRef']['partitionGuid'], excluded)
        self.assertNotIn(g + '0a', ebx['Instances'])
        registry = next(i for i in ebx['Instances'].values() if i['$type'] == 'RegistryContainer')
        registered = [r['InstanceGuid'].upper() for r in registry['ReferenceObjectRegistry']]
        self.assertEqual([registered.count(copies + n) for n in '234'], [1, 1, 1])

    def test_a_disabled_prefab_leaves_nothing(self):
        ebx, _ = self.bake(load('MP_001_Synthetic.json'))
        self.assertNotIn('f1c70000-0000-0000-0000-000000000007', ebx['Instances'])
        self.assertNotIn('f1c70000-0000-0000-0000-000000000010', ebx['Instances'])

    def test_a_part_change_that_is_not_in_the_blueprint_refuses(self):
        def refuses(change, reason='custom-child-edited'):
            save = load('MP_001_Synthetic.json')
            row = next(e for e in save['ebx'] if '$parts' in e['partition'])
            change(save, row)
            with self.assertRaisesRegex(ebx_json.UnrepresentableObjects, reason):
                self.bake(save)

        def reference(row, n):
            return row['partition']['$instances'][n]['$fields']

        refuses(lambda save, row: save['ebx'].remove(row))          # saved by an older MapEditor
        refuses(lambda save, row: row['partition'].pop('$parts'))
        refuses(lambda save, row: reference(row, 1)['BlueprintTransform']['$value']['trans']['$value']['x'].update({'$value': 1}))
        refuses(lambda save, row: reference(row, 2)['Excluded'].update({'$value': False}))
        # a blueprint-wide edit of the same prefab would be missing in the copy
        prefab = next(o for o in load('MP_001_Synthetic.json')['data'] if o['guid'].endswith('06'))['blueprintCtrRef']
        refuses(lambda save, row: save['ebx'].append({'objectGuid': '', 'name': 'x', 'partition': {
            '$guid': prefab['partitionGuid'], '$primaryInstance': prefab['instanceGuid'], '$instances': [
                {'$type': 'SpatialPrefabBlueprint', '$guid': prefab['instanceGuid'], '$fields': {}}]}}), 'changed-parts-of-an-edited-blueprint')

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


def new_format_save():
    """A save version 0.3.0 with one of each record the generator does not build."""
    save = load('XP1_001_Synthetic.json')
    save['header']['saveVersion'] = '0.3.0'
    obj = save['data'][0]
    obj['overrides'] = {'set:object.excluded': {'op': 'set', 'path': ['object', 'excluded'], 'type': 'Boolean',
                                                'value': True}}
    save['gameplayEdits'] = [{'kind': 'set', 'label': 'Synthetic/Rifle', 'path': ['damage'], 'value': 5}]
    save['blueprintRecords'] = [{'op': 'set', 'path': ['object', 'mass'], 'value': 5,
                                 'target': {'partitionGuid': obj['blueprintCtrRef']['partitionGuid'].lower()}}]
    save['dependencies'] = [{'id': 'F1C70000-00DD-0000-0000-000000000001', 'name': 'Synthetic/OtherLevel/Crate'}]
    return save


class UnbuiltRecords(unittest.TestCase):
    def generate(self, save, *flags):
        """generate.py's own path up to Rime, in a scratch directory: (error or None, what it printed, level)."""
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'in', 'map_saves'))
            with open(os.path.join(d, 'in', 'map_saves', 'Save.json'), 'w') as f:
                json.dump(save, f)
            out, error, result = io.StringIO(), None, None
            os.chdir(d)
            try:
                with contextlib.redirect_stdout(out):
                    try:
                        ebx_json.generate_ebx_json('in', 'mod', *flags)
                    except ebx_json.UnrepresentableObjects as e:
                        error = str(e)
                if error is None:
                    result = report.run('in', 'mod', 'intermediate')
            finally:
                os.chdir(cwd)
        return error, out.getvalue(), result

    def test_new_format_save_is_refused_by_name(self):
        error, _, _ = self.generate(new_format_save())
        self.assertIsNotNone(error)
        for text in ('Save.json: 4 record(s)', '1 object-field-edit:', 'object.excluded', '1 gameplay-edit:',
                     'Synthetic/Rifle damage', '1 shared-blueprint-edit:', '1 dependency:',
                     'Synthetic/OtherLevel/Crate', '--allow-drops'):
            self.assertIn(text, error)
        obj = new_format_save()['data'][0]
        self.assertIn('%s (%s)' % (obj['name'], obj['guid']), error)
        self.assertIn(obj['blueprintCtrRef']['name'] + ' object.mass', error)   # named by the blueprint it changes

    def test_allow_drops_builds_and_the_report_counts_them(self):
        error, printed, result = self.generate(new_format_save(), True)
        self.assertIsNone(error)
        self.assertIn('4 record(s) this generator does not build', printed)
        rows = result[0]['rows']
        self.assertEqual(rows['custom']['dropped'], 0)
        dropped = {kind: row['dropped'] for kind, row in rows.items() if row['dropped']}
        self.assertEqual(dropped, {'object-field-edit': 1, 'gameplay-edit': 1, 'shared-blueprint-edit': 1,
                                   'dependency': 1})
        self.assertIn('Synthetic/OtherLevel/Crate', report.markdown(result))

    def test_unknown_section_is_refused(self):
        save = load('XP1_001_Synthetic.json')
        save['futureThings'] = [{'name': 'One'}, {'name': 'Two'}]
        error, _, _ = self.generate(save)
        self.assertIn("2 unknown section 'futureThings':", error or '')
        save['futureThings'] = {}   # Lua writes an empty list like this
        self.assertIsNone(self.generate(save)[0])

    def test_newer_save_version_is_refused(self):
        save = load('XP1_001_Synthetic.json')
        for version in ('0.3.1', '0.10.0', '1.0', 'next'):
            save['header']['saveVersion'] = version
            error, _, _ = self.generate(save)
            self.assertIn(version, error or '')
            self.assertIn(save_model.NEWEST_KNOWN_SAVE_VERSION, error)
        error, printed, result = self.generate(save, True)
        self.assertIsNone(error)
        self.assertIn('save version', printed)
        self.assertTrue(result[0]['version_problem'])

    def test_known_versions_without_unbuilt_records_build(self):
        save = load('MP_001_Synthetic.json')   # its override has an ebx partition, so it is built
        for version in (None, '0.1.1', '0.1.3', '0.2.0', '0.3.0'):
            save['header']['saveVersion'] = version
            error, _, result = self.generate(save)
            self.assertIsNone(error)
            self.assertEqual(sum(row['dropped'] for row in result[0]['rows'].values()), 0)

    def test_sections_carried_by_ebx_are_refused_only_without_it(self):
        save = load('MP_001_Synthetic.json')
        lamp = next(o for o in save['data'] if o['guid'].endswith('04'))
        save['blueprintLayer'] = [{'blueprintGuid': lamp['blueprintCtrRef']['instanceGuid'], 'name': 'Synthetic/Layer'}]
        save['assets'] = [{'name': 'Tower', 'recipe': {}}]
        save['ebx'].append(dict(save['ebx'][0], objectGuid='', name='MapEditorAssets/Tower'))
        self.assertEqual(save_model.unbuilt_records(save), {})
        del save['ebx'], lamp['overrides']
        self.assertEqual(save_model.unbuilt_records(save), {'shared-blueprint-edit': ['Synthetic/Layer'],
                                                            'asset': ['Tower']})

    def test_terrain_strokes_that_are_not_heights_are_not_shipped_as_heights(self):
        save = load('MP_001_Synthetic.json')
        heights = [s['id'] for s in save['terrainEdits']]
        save['terrainEdits'] += [{'id': 'p1', 'op': 'paint', 'layer': 2, 'dabs': '10,10,8,1'},
                                 {'id': 'h1', 'op': 'heightmap', 'source': 'ab.r16', 'dabs': ''},
                                 {'id': 'f1', 'op': 'flatten', 'dabs': '10,10,8,1;10,10,8,1,52.5'}]
        error, _, _ = self.generate(save)
        self.assertIn('3 terrain-stroke-not-height:', error or '')
        self.assertIn('paint stroke p1', error)
        error, _, result = self.generate(save, True)
        self.assertIsNone(error)
        self.assertEqual(result[0]['rows']['terrain-stroke'], {'save': len(heights), 'built': len(heights), 'dropped': 0})
        self.assertEqual(result[0]['rows']['terrain-stroke-not-height']['dropped'], 3)

    def test_report_exits_nonzero(self):
        # the command RMLevelLoaderGen's build runs, on a build made with --allow-drops
        newer = load('XP1_001_Synthetic.json')
        newer['header']['saveVersion'] = '9.0.0'
        for save, code in ((load('XP1_001_Synthetic.json'), 0), (new_format_save(), 1), (newer, 1)):
            with tempfile.TemporaryDirectory() as d:
                os.makedirs(os.path.join(d, 'in', 'map_saves'))
                with open(os.path.join(d, 'in', 'map_saves', 'Save.json'), 'w') as f:
                    json.dump(save, f)
                subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, sys.argv[1]); import ebx_json; '
                                'ebx_json.generate_ebx_json("in", "mod", True)', ROOT],
                               cwd=d, check=True, capture_output=True)
                run = subprocess.run([sys.executable, os.path.join(ROOT, 'report.py'), '-i', 'in', '-m', 'mod'],
                                     cwd=d, capture_output=True, text=True)
                self.assertEqual(run.returncode, code, run.stdout + run.stderr)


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



class InGameTestcase(unittest.TestCase):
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
