"""What the mapper made vs what the build contains -- per map, per category.

	python report.py [-i in] [-m mods/rm-levelloader] [--intermediate intermediate] [--json out.json]

Reads the SAVES and the GENERATED OUTPUT (the level partitions Rime compiled, the excluded-ROD
lists and terrain data the mod ships) and checks every save object against them. It does not ask
the generator what it did: it classifies each object itself (save_model.py) and looks for the
result in the files, so a generator that drops something cannot also hide it.

Exit status 1 when anything is missing that should be there, including records of kinds the generator does not
build, or when a save's version is newer than any this repository knows. Run it against any build -- including
one made by an older generator, which is how the before/after numbers in the README were made.
"""
import argparse
import json
import os
import sys

import save_model as sm

LUA_LEVELS = os.path.join('ext', 'Shared', 'Levels')


def _lua_json(path):
	if not os.path.exists(path):
		return None
	with open(path, 'r', encoding='utf-8') as f:
		text = f.read().strip()
	if text.startswith('return [['):
		text = text[len('return [['):]
	if text.endswith(']]'):
		text = text[:-2]
	return json.loads(text)


def _close(a, b, tolerance=1e-3):
	return all(abs(a[axis][c] - b[axis][c]) <= tolerance
			   for axis in ('right', 'up', 'forward', 'trans') for c in ('x', 'y', 'z'))


def check_save(save, intermediate, mod_dir):
	header = save['header']
	map_name, mode = header['mapName'], header['gameModeName']
	data = save.get('data') or []
	by_guid = sm.index_save(data)

	level_path = os.path.join(intermediate, 'ebx_json', map_name, mode + '.json')
	level = None
	if os.path.exists(level_path):
		with open(level_path, 'r', encoding='utf-8') as f:
			level = json.load(f)

	rods = {}
	if level is not None:
		instances = {k.lower(): v for k, v in level['Instances'].items()}
		for inst in instances.values():
			if inst.get('$type') == 'WorldPartData':
				for ref in inst.get('Objects') or []:
					rods[ref['InstanceGuid'].lower()] = instances.get(ref['InstanceGuid'].lower())

	excluded_raw = _lua_json(os.path.join(mod_dir, LUA_LEVELS, map_name, '%s_%s.lua' % (map_name, mode))) or {}
	excluded = {(p.lower(), i.lower()) for p, insts in excluded_raw.items() for i in insts}

	override_dir = os.path.join(intermediate, 'ebx_json', map_name, mode + '.d')
	override_files = set(os.listdir(override_dir)) if os.path.isdir(override_dir) else set()

	rows = {}
	problems = []

	def count(category, ok, guid=None, why=None):
		row = rows.setdefault(category, {'save': 0, 'built': 0, 'dropped': 0})
		row['save'] += 1
		if ok:
			row['built'] += 1
		else:
			row['dropped'] += 1
			if len(problems) < 50:
				problems.append('%s %s: %s' % (category, guid, why))

	def built_instances(object_guid):
		if object_guid + '.json' not in override_files:
			return None
		with open(os.path.join(override_dir, object_guid + '.json'), 'r', encoding='utf-8') as f:
			return {k.lower(): v for k, v in json.load(f)['Instances'].items()}

	parts = sm.part_references(save, built_instances)
	categories = sm.categorize(data, by_guid, parts)

	for obj, category in zip(data, categories):
		guid = sm.guid_key(obj.get('guid'))
		original = sm.original_ref(obj)
		original_key = (sm.guid_key(original.get('partitionGuid')), sm.guid_key(original.get('instanceGuid')))

		if category in sm.EMITS_ROD:
			rod = rods.get(guid)
			if rod is None:
				count(category, False, guid, 'no ReferenceObjectData')
				continue
			why = None
			bp = rod.get('Blueprint') or {}
			stock = obj['blueprintCtrRef']
			repointed = sm.guid_key(bp.get('InstanceGuid')) != sm.guid_key(stock['instanceGuid'])
			if repointed and (guid + '.json') not in override_files and not any(
					f.startswith('bp_' + sm.guid_key(stock['instanceGuid'])) for f in override_files):
				why = 'points at %s, not its blueprint' % bp.get('InstanceGuid')
			transform = dict(obj['transform'])
			transform['right'] = transform.pop('left')
			if why is None and not _close(rod['BlueprintTransform'], transform):
				why = 'transform differs'
			if why is None and obj.get('variation') not in (None, 0) and not rod.get('ObjectVariation'):
				why = 'variation %s lost' % obj['variation']
			if why is None and sm.excludes_original(obj, category, by_guid, parts) and original_key not in excluded:
				why = 'original not excluded'
			count(category, why is None, guid, why)
		elif category in sm.EXCLUDES_ORIGINAL:
			ok = original_key in excluded and guid not in rods
			count(category, ok, guid, None if ok else 'original not excluded')
		elif category in (sm.CUSTOM_CHILD, sm.CUSTOM_CHILD_CHANGED, sm.CUSTOM_CHILD_REMOVED):
			parent = sm.parent_guid(obj)
			# Through any chain of children up to the custom object whose ROD carries the prefab.
			seen = set()
			while parent in by_guid and by_guid[parent].get('origin') == sm.ORIGIN_CUSTOM_CHILD and parent not in seen:
				seen.add(parent)
				parent = sm.parent_guid(by_guid[parent])
			why = None if parent in rods and guid not in rods else 'parent %s not built' % parent
			if why is None and category == sm.CUSTOM_CHILD and guid not in parts and sm.lost_to_exclusion(obj, by_guid, excluded):
				# its prefab carries it through a ReferenceObjectData the level loader excludes
				why = 'its prefab child ReferenceObjectData is excluded'
			count(category, why is None, guid, why)
		elif category in sm.INTENTIONALLY_ABSENT:
			ok = guid not in rods
			count(category, ok, guid, None if ok else 'built although it should not exist')
		else:
			count(category, False, guid, 'cannot be represented (%s)' % obj.get('name'))

	for entry in save.get('ebx') or []:
		object_guid = sm.guid_key(entry.get('objectGuid'))
		partition = entry.get('partition') or {}
		if object_guid:
			ok = (object_guid + '.json') in override_files and object_guid in rods
			count('ebx-override', ok, object_guid, None if ok else 'override partition or its ROD missing')
		else:
			primary = sm.guid_key(partition.get('$primaryInstance'))
			ok = ('bp_' + primary + '.json') in override_files
			count('ebx-blueprint-wide', ok, primary, None if ok else 'blueprint partition missing')

	strokes = [s for s in save.get('terrainEdits') or [] if sm.is_built_stroke(s)]
	if strokes:
		shipped = _lua_json(os.path.join(mod_dir, LUA_LEVELS, map_name, '%s_%s_Terrain.lua' % (map_name, mode))) or []
		shipped_dabs = {s.get('dabs') for s in shipped}
		for stroke in strokes:
			ok = stroke.get('dabs') in shipped_dabs
			count('terrain-stroke', ok, stroke.get('id'), None if ok else 'stroke not shipped')

	unbuilt = sm.unbuilt_records(save)
	for kind, names in unbuilt.items():
		rows[kind] = {'save': len(names), 'built': 0, 'dropped': len(names)}

	return {'map': map_name, 'mode': mode, 'level_built': level is not None, 'rows': rows, 'problems': problems,
			'unbuilt': unbuilt, 'version_problem': sm.save_version_problem(save)}


def run(in_dir, mod_dir, intermediate):
	saves_dir = os.path.join(in_dir, 'map_saves')
	results = []
	for name in sorted(os.listdir(saves_dir)):
		if not name.endswith('.json'):
			continue
		with open(os.path.join(saves_dir, name), 'r', encoding='utf-8') as f:
			save = json.load(f)
		result = check_save(save, intermediate, mod_dir)
		result['file'] = name
		results.append(result)
	return results


def markdown(results):
	categories = []
	for r in results:
		for c in r['rows']:
			if c not in categories:
				categories.append(c)

	lines = ['| map | ' + ' | '.join(categories) + ' |', '|---|' + '---|' * len(categories)]
	for r in results:
		cells = []
		for c in categories:
			row = r['rows'].get(c)
			if row is None:
				cells.append('')
			elif row['dropped']:
				cells.append('**%d/%d (-%d)**' % (row['built'], row['save'], row['dropped']))
			else:
				cells.append('%d' % row['save'])
		lines.append('| %s/%s | %s |' % (r['map'], r['mode'], ' | '.join(cells)))

	lines.append('')
	lines.append('A number is the count in the save, all accounted for in the build; **built/save (-dropped)** '
				 'marks a loss. What "accounted for" means per category:')
	lines.append('')
	explain = {
		sm.CUSTOM: 'a ReferenceObjectData with the same guid, blueprint, transform and variation',
		sm.VANILLA_MOVED: 'the level\'s original excluded, and a ReferenceObjectData at the new transform',
		sm.VANILLA_DELETED: 'the level\'s original excluded',
		sm.PREFAB_CHILD_MOVED: 'as vanilla-moved, for a child of one of the level\'s prefabs',
		sm.PREFAB_CHILD_DELETED: 'as vanilla-deleted, for a child of one of the level\'s prefabs',
		sm.CUSTOM_CHILD: 'its parent prefab\'s ReferenceObjectData is built (that instantiates it) and the child is '
						 'not built a second time',
		sm.CUSTOM_CHILD_RESTORED: 'a custom instance\'s child whose ReferenceObjectData in that same prefab is excluded for '
								  'another instance (a moved or deleted level prefab child): its own ReferenceObjectData '
								  'at its transform',
		sm.CUSTOM_CHILD_CHANGED: 'its place is in the blueprint its prefab got for itself',
		sm.CUSTOM_CHILD_REMOVED: 'excluded in the blueprint its prefab got for itself',
		sm.CUSTOM_CHILD_GONE: 'not built: ' + sm.INTENTIONALLY_ABSENT[sm.CUSTOM_CHILD_GONE],
		sm.CUSTOM_CHILD_ORPHAN: 'not built: ' + sm.INTENTIONALLY_ABSENT[sm.CUSTOM_CHILD_ORPHAN],
		sm.CUSTOM_REMOVED: 'not built: ' + sm.INTENTIONALLY_ABSENT[sm.CUSTOM_REMOVED],
		'ebx-override': 'its override partition is in the level bundle and its ReferenceObjectData is built',
		'ebx-blueprint-wide': 'the modified blueprint partition is in the level bundle',
		'terrain-stroke': 'the stroke is in the terrain data the mod applies',
	}
	for c in categories:
		if c in explain:
			lines.append('- `%s`: %s' % (c, explain[c]))
		elif any(c in r['unbuilt'] for r in results):
			lines.append('- `%s`: the generator does not build these' % c)

	for r in results:
		if not r['unbuilt'] and not r['version_problem']:
			continue
		lines += ['', '**%s** holds what this build does not:' % r['file'], '', '```']
		lines += ([r['version_problem']] if r['version_problem'] else []) + sm.describe_unbuilt(r['unbuilt'])
		lines.append('```')
	return '\n'.join(lines)


def main():
	ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	ap.add_argument('-i', '--input', default='in')
	ap.add_argument('-m', '--mod', default=os.path.join('mods', 'rm-levelloader'))
	ap.add_argument('--intermediate', default='intermediate')
	ap.add_argument('--json', help='also write the full result here')
	args = ap.parse_args()

	results = run(args.input, args.mod, args.intermediate)
	print(markdown(results))

	dropped = sum(row['dropped'] for r in results for row in r['rows'].values())
	unbuilt = [r['file'] for r in results if not r['level_built']]
	for r in results:
		for p in r['problems'][:10]:
			print('  %s: %s' % (r['file'], p), file=sys.stderr)

	if args.json:
		with open(args.json, 'w', newline='\n') as f:
			json.dump(results, f, indent=1)

	if unbuilt:
		print('NOT BUILT: %s' % ', '.join(unbuilt), file=sys.stderr)
	unknown_version = [r for r in results if r['version_problem']]
	for r in unknown_version:
		print('  %s: %s' % (r['file'], r['version_problem']), file=sys.stderr)
	print('\n%d object(s) dropped' % dropped)
	sys.exit(1 if dropped or unbuilt or unknown_version else 0)


if __name__ == '__main__':
	main()
