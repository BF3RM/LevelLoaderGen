"""What a MapEditor save means, object by object.

The generator (ebx_json.py) and the drop report (report.py) both need to answer the same question
for every entry in a save's `data` list: what did the mapper make here, and what must the baked
level contain for it? Keeping that answer in one place is what lets the report check the generator
instead of repeating it.

Origins (MapEditor ext/Shared/Enums/Enums.lua, GameObjectOriginType):

	1 Vanilla      an object the level ships, saved only when the mapper moved or deleted it
	2 Custom       an object the mapper placed
	3 CustomChild  a sub-object of a Custom object's blueprint (a prefab's contents)
	4 NoHavok      a vanilla object from a NoHavok group, handled like Vanilla

CustomChild entries are written for EVERY child of every custom prefab (GameObject:IsUserModified
returns true for them unconditionally), not because the mapper touched them. The parent's
ReferenceObjectData instantiates its blueprint, and with it every child, so a child is already in
the baked level through its parent. Emitting it again would place it twice. A child the mapper did
change (moved, disabled, deleted) cannot come from the shared blueprint: MapEditor saves such a prefab
with a blueprint of its own that has the changes in it, and says which ReferenceObjectData in there is
which child (`$parts`). The generator checks that the change really is in there -- see categorize().
"""
import json

ORIGIN_VANILLA = 1
ORIGIN_CUSTOM = 2
ORIGIN_CUSTOM_CHILD = 3
ORIGIN_NOHAVOK = 4

ZERO_GUID = '00000000-0000-0000-0000-000000000000'

# Categories. Every save object lands in exactly one.
CUSTOM = 'custom'                              # placed by the mapper -> one ReferenceObjectData
CUSTOM_REMOVED = 'custom-removed'              # placed, then deleted/disabled -> nothing
CUSTOM_CHILD = 'custom-child'                  # part of a custom prefab -> carried by its parent
CUSTOM_CHILD_ORPHAN = 'custom-child-orphan'    # its parent is gone from the save -> nothing
CUSTOM_CHILD_GONE = 'custom-child-gone'        # the prefab it is in was deleted or disabled -> nothing
CUSTOM_CHILD_CHANGED = 'custom-child-changed'  # moved -> its place is in its prefab's own blueprint
CUSTOM_CHILD_REMOVED = 'custom-child-removed'  # deleted/disabled -> excluded in its prefab's own blueprint
CUSTOM_CHILD_EDITED = 'custom-child-edited'    # differs from its blueprint, which has no such change -> NOT representable
CUSTOM_CHILD_RESTORED = 'custom-child-restored'  # its prefab's child ROD is excluded for another instance -> own ROD
VANILLA_MOVED = 'vanilla-moved'                # level object moved -> original excluded + new ROD
VANILLA_DELETED = 'vanilla-deleted'            # level object deleted/disabled -> original excluded
PREFAB_CHILD_MOVED = 'vanilla-prefab-child-moved'      # same, for a child of a level prefab
PREFAB_CHILD_DELETED = 'vanilla-prefab-child-deleted'
UNKNOWN = 'unknown'

# What each category must leave behind in the generated output.
EMITS_ROD = {CUSTOM, VANILLA_MOVED, PREFAB_CHILD_MOVED, CUSTOM_CHILD_RESTORED}
EXCLUDES_ORIGINAL = {VANILLA_MOVED, VANILLA_DELETED, PREFAB_CHILD_MOVED, PREFAB_CHILD_DELETED}
# Nothing to emit, and that is correct -- each with the reason the report prints.
INTENTIONALLY_ABSENT = {
	CUSTOM_REMOVED: 'deleted or disabled by the mapper',
	CUSTOM_CHILD: 'instantiated by its parent prefab ReferenceObjectData',
	CUSTOM_CHILD_ORPHAN: 'its parent was deleted; MapEditor does not restore it either',
	CUSTOM_CHILD_GONE: 'the prefab it is in was deleted or disabled',
}
# A category the bake cannot express. The generator refuses these unless told to drop them.
UNREPRESENTABLE = {CUSTOM_CHILD_EDITED, UNKNOWN}

PREFAB_TYPES = ('PrefabBlueprint', 'SpatialPrefabBlueprint')


def guid_key(value) -> str:
	return str(value or '').strip().lower()


def original_ref(obj) -> dict:
	"""The level ReferenceObjectData an object replaced, or {} when it names none. MapEditor writes a
	missing one as the string 'nil' (Lua's tostring(nil)), which is not a guid: excluding it made the
	loader raise 'badly formatted GUID string' and stop registering that level's exclusions."""
	ref = obj.get('originalRef') or {}
	if not isinstance(ref, dict) or any(guid_key(ref.get(k)) in ('', 'nil') for k in ('partitionGuid', 'instanceGuid')):
		return {}
	return ref


def is_removed(obj) -> bool:
	"""Deleted, or disabled. A ReferenceObjectData has no 'disabled' state, so a disabled object
	is baked the way the mapper sees it in the editor: not there."""
	return bool(obj.get('isDeleted')) or obj.get('isEnabled') is False


def parent_guid(obj) -> str:
	return guid_key((obj.get('parentData') or {}).get('guid'))


def parent_type(obj) -> str:
	return (obj.get('parentData') or {}).get('typeName') or ''


def index_save(data):
	return {guid_key(o.get('guid')): o for o in data}


def in_removed_prefab(obj, by_guid) -> bool:
	"""Whether a prefab that an object is in, directly or further up, is not built."""
	seen = set()
	parent = by_guid.get(parent_guid(obj))
	while parent is not None and guid_key(parent.get('guid')) not in seen:
		if is_removed(parent):
			return True
		seen.add(guid_key(parent.get('guid')))
		parent = by_guid.get(parent_guid(parent))
	return False


def classify(obj, by_guid) -> str:
	"""The category of an object by its own record. categorize() decides the ones that depend on others."""
	origin = obj.get('origin')

	if origin == ORIGIN_CUSTOM:
		return CUSTOM_REMOVED if is_removed(obj) else CUSTOM

	if origin == ORIGIN_CUSTOM_CHILD:
		if parent_guid(obj) not in by_guid:
			return CUSTOM_CHILD_ORPHAN
		if in_removed_prefab(obj, by_guid):
			return CUSTOM_CHILD_GONE
		if is_removed(obj) or obj.get('overrides') or 'transform' in (obj.get('changedFields') or []):
			return CUSTOM_CHILD_EDITED
		return CUSTOM_CHILD

	if origin in (ORIGIN_VANILLA, ORIGIN_NOHAVOK):
		in_prefab = parent_type(obj) in PREFAB_TYPES
		if is_removed(obj):
			return PREFAB_CHILD_DELETED if in_prefab else VANILLA_DELETED
		return PREFAB_CHILD_MOVED if in_prefab else VANILLA_MOVED

	return UNKNOWN


# ------------------------------------------------------------------------------------------------
# Transforms. A save's `transform` is the WORLD transform, rows left/up/forward/trans, applied to
# row vectors (world = local * parent). Pure Python: the generator has no dependencies and CI
# should not grow one for a 4x4 inverse.

def to_matrix(t):
	return [
		[t['left']['x'], t['left']['y'], t['left']['z'], 0.0],
		[t['up']['x'], t['up']['y'], t['up']['z'], 0.0],
		[t['forward']['x'], t['forward']['y'], t['forward']['z'], 0.0],
		[t['trans']['x'], t['trans']['y'], t['trans']['z'], 1.0],
	]


def _mul(a, b):
	return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _inverse_affine(m):
	"""Inverse of an affine row-vector matrix (3x3 linear part + translation row)."""
	a, b, c = m[0][:3], m[1][:3], m[2][:3]
	det = (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
		   + a[2] * (b[0] * c[1] - b[1] * c[0]))
	if abs(det) < 1e-12:
		return None
	inv3 = [
		[(b[1] * c[2] - b[2] * c[1]) / det, (a[2] * c[1] - a[1] * c[2]) / det, (a[1] * b[2] - a[2] * b[1]) / det],
		[(b[2] * c[0] - b[0] * c[2]) / det, (a[0] * c[2] - a[2] * c[0]) / det, (a[2] * b[0] - a[0] * b[2]) / det],
		[(b[0] * c[1] - b[1] * c[0]) / det, (a[1] * c[0] - a[0] * c[1]) / det, (a[0] * b[1] - a[1] * b[0]) / det],
	]
	t = m[3][:3]
	it = [-(t[0] * inv3[0][j] + t[1] * inv3[1][j] + t[2] * inv3[2][j]) for j in range(3)]
	return [inv3[0] + [0.0], inv3[1] + [0.0], inv3[2] + [0.0], it + [1.0]]


def local_transform(child, parent):
	"""The child's transform relative to its parent, or None if the parent is degenerate."""
	inv = _inverse_affine(to_matrix(parent['transform']))
	if inv is None:
		return None
	return _mul(to_matrix(child['transform']), inv)


def child_consistency(data, by_guid, tolerance=0.02):
	"""Custom children whose local transform disagrees with other instances of the same prefab.

	A custom child is carried by its parent's blueprint, so its placement relative to the parent
	is the blueprint's and must be identical in every instance of that blueprint. A child that
	differs was moved in the editor, and a moved child cannot be expressed by a ReferenceObjectData
	pointing at the stock prefab. Returns (checked, groups, [inconsistent child guids]).

	Groups with a single instance cannot be compared; they are counted, not trusted blindly, and
	the report says how many children that covers.
	"""
	groups = {}

	for obj in data:
		if obj.get('origin') != ORIGIN_CUSTOM_CHILD:
			continue
		parent = by_guid.get(parent_guid(obj))
		if parent is None:
			continue
		local = local_transform(obj, parent)
		if local is None:
			continue
		key = (guid_key(parent['blueprintCtrRef']['instanceGuid']),
			   guid_key(original_ref(obj).get('instanceGuid')))
		groups.setdefault(key, []).append((guid_key(obj['guid']), local))

	inconsistent = []
	comparable = 0

	for members in groups.values():
		if len(members) < 2:
			continue
		comparable += len(members)

		def close(a, b):
			return max(abs(a[i][j] - b[i][j]) for i in range(4) for j in range(4)) <= tolerance

		# The blueprint's placement is the one most instances agree on; a moved child is the
		# odd one out, whichever position it happens to have in the save.
		ref = max((m[1] for m in members), key=lambda r: sum(close(r, o[1]) for o in members))
		inconsistent.extend(guid for guid, local in members if not close(local, ref))

	return comparable, len(groups), inconsistent


def part_references(json_save, instances_of) -> dict:
	"""{child guid: its ReferenceObjectData} for the prefabs that are saved with a blueprint of their own because
	of changes on their children. instances_of(object guid) gives the instances of that built partition, by guid
	key, or None: the generator passes what it converted, the report what it finds on disk."""
	parts = {}
	for entry in json_save.get('ebx') or []:
		named = (entry.get('partition') or {}).get('$parts')
		instances = instances_of(guid_key(entry.get('objectGuid'))) if isinstance(named, dict) else None
		for child, reference in (named or {}).items() if instances else ():
			if guid_key(reference) in instances:
				parts[guid_key(child)] = instances[guid_key(reference)]
	return parts


def part_problem(obj, by_guid, reference, tolerance=0.02):
	"""What a child's ReferenceObjectData in its prefab's own blueprint has wrong, or None."""
	if is_removed(obj) or obj.get('origin') == ORIGIN_CUSTOM:
		return None if reference.get('Excluded') is True else 'still built by its prefab'
	if reference.get('Excluded') is True:
		return 'not built by its prefab'
	local = local_transform(obj, by_guid[parent_guid(obj)])
	try:
		built = to_matrix({'left': reference['BlueprintTransform']['right'], **reference['BlueprintTransform']})
	except (KeyError, TypeError):
		return 'has no transform in its prefab'
	if local is None or max(abs(built[i][j] - local[i][j]) for i in range(4) for j in range(4)) > tolerance:
		return 'at another place in its prefab'
	return None


def excludes_original(obj, category, by_guid, parts) -> bool:
	"""Whether the ReferenceObjectData an object came from must go. A changed object (EBX fields, variation) is
	saved as Custom but still names the one it replaced: in the level, or in the prefab it is a child of. When
	that prefab has a blueprint of its own, the child is excluded in there and stays in the shared one."""
	if category in EXCLUDES_ORIGINAL:
		return True
	return obj.get('origin') == ORIGIN_CUSTOM and bool(original_ref(obj)) and not in_removed_prefab(obj, by_guid) \
		and not carried_by_prefab(obj, by_guid, parts)


def carried_by_prefab(obj, by_guid, parts) -> bool:
	guid = guid_key(obj.get('guid'))
	return guid in parts and part_problem(obj, by_guid, parts[guid]) is None


def excluded_refs(data, by_guid, parts=()) -> set:
	"""(partition, instance) of every ReferenceObjectData the save's edits exclude."""
	out = set()
	for obj in data:
		ref = original_ref(obj)
		if ref and excludes_original(obj, classify(obj, by_guid), by_guid, parts):
			out.add((guid_key(ref['partitionGuid']), guid_key(ref['instanceGuid'])))
	return out


def lost_to_exclusion(obj, by_guid, excluded) -> bool:
	"""A custom child the engine no longer builds because its ReferenceObjectData is excluded.

	Moving or deleting a child of one of the level's prefabs, or changing a child of any prefab, excludes that
	child's ReferenceObjectData in the prefab's partition, i.e. in EVERY instance of that blueprint, custom ones included. Only an
	instance of that very blueprint loses it: a different prefab (RealityMod's MEC_House_Medium_04_Prefab
	next to the level's ..._nongroupable_autogen) carries ReferenceObjectData with the SAME instance guids
	in its own partition, which nothing excludes, and MapEditor still records the level partition as the
	child's originalRef. So the parent's blueprint partition decides, not the originalRef alone (measured
	on XP1_001: 10 children lost, 19 that a guid-only rule would have built twice)."""
	ref = original_ref(obj)
	if not ref or (guid_key(ref['partitionGuid']), guid_key(ref['instanceGuid'])) not in excluded:
		return False
	parent = by_guid.get(parent_guid(obj)) or {}
	return guid_key((parent.get('blueprintCtrRef') or {}).get('partitionGuid')) == guid_key(ref['partitionGuid'])


def restored_children(data, by_guid, parts=()) -> set:
	"""Custom children lost to an edit of the same child elsewhere (lost_to_exclusion), by guid key: the save
	holds where each one is, so it is emitted as its own ReferenceObjectData instead (custom-child-restored).
	A child whose ReferenceObjectData is a copy in its prefab's own blueprint is not lost."""
	excluded = excluded_refs(data, by_guid, parts)
	if not excluded:
		return set()
	return {guid_key(obj['guid']) for obj in data
			if classify(obj, by_guid) == CUSTOM_CHILD and guid_key(obj['guid']) not in parts
			and lost_to_exclusion(obj, by_guid, excluded)}


def categorize(data, by_guid, parts) -> list:
	"""The category of every object, in the order of `data`."""
	# Not the children with a ReferenceObjectData of their own: those are checked against that one.
	_, _, moved = child_consistency([obj for obj in data if guid_key(obj.get('guid')) not in parts], by_guid)
	moved = set(moved)
	restored = restored_children(data, by_guid, parts)
	categories = []

	for obj in data:
		category = classify(obj, by_guid)
		guid = guid_key(obj.get('guid'))

		if category == CUSTOM_CHILD and guid in moved:
			category = CUSTOM_CHILD_EDITED
		elif category == CUSTOM_CHILD and guid in restored:
			category = CUSTOM_CHILD_RESTORED

		if category == CUSTOM_CHILD_EDITED and not obj.get('overrides') and carried_by_prefab(obj, by_guid, parts):
			category = CUSTOM_CHILD_REMOVED if is_removed(obj) else CUSTOM_CHILD_CHANGED

		categories.append(category)

	return categories


# ------------------------------------------------------------------------------------------------
# What a save can hold besides objects. Everything the generator does not build has a name here or is
# reported as an unknown section, so a save from a newer MapEditor never loses anything without a word.

# The newest header.saveVersion whose sections are all listed below (MapEditor ext/Server/ProjectManager.lua
# SAVE_VERSION). Knowing a section does not mean building it.
NEWEST_KNOWN_SAVE_VERSION = '0.3.0'

BUILT_SECTIONS = ('header', 'data', 'ebx', 'terrainEdits')

# Sections the generator does not build -> what one entry of it is called. A section that is not listed
# anywhere here is not built either, and is reported as an unknown section. The last two repeat what the
# ebx section holds (blueprint edits of saves before 0.2.0, recipes of assets made in the editor), so
# unbuilt_records() names only the entries whose ebx is missing.
UNBUILT_SECTIONS = {
	'gameplayEdits': 'gameplay-edit',
	'blueprintRecords': 'shared-blueprint-edit',
	'dependencies': 'dependency',
	'levelConnections': 'level-connection-edit',
	'vehicleParts': 'vehicle-parts',
	'shaders': 'shader-edit',
	'weaponModels': 'weapon-model',
	'weaponMotions': 'weapon-motion',
	'map': 'own-map',
	'projectObjects': 'project-object',
	'blueprintLayer': 'shared-blueprint-edit',
	'assets': 'asset',
}
OBJECT_FIELD_EDIT = 'object-field-edit'
UNBUILT_TERRAIN_STROKE = 'terrain-stroke-not-height'

# The strokes whose dabs are "x,z,radius,delta", the only thing LevelLoader/ext/Shared/Terrain.lua applies.
# Paint, color and material strokes have dabs of the same shape that are not heights.
TERRAIN_HEIGHT_OPS = ('raise', 'lower', 'flatten', 'smooth')


def _version_key(version):
	try:
		return tuple(int(part) for part in str(version).split('.'))
	except ValueError:
		return None


def save_version_problem(save):
	"""Why this save's version cannot be trusted to hold only known things, or None. Saves from before
	versioning have no version and are fine."""
	version = (save.get('header') or {}).get('saveVersion')
	if version in (None, ''):
		return None
	key = _version_key(version)
	if key is None:
		return 'save version %r is not a version this generator can read (newest known: %s)' % (
			version, NEWEST_KNOWN_SAVE_VERSION)
	if key > _version_key(NEWEST_KNOWN_SAVE_VERSION):
		return ('save version %s is newer than the newest one this generator knows (%s), so it may hold things '
				'the build would lose. Update LevelLoaderGen' % (version, NEWEST_KNOWN_SAVE_VERSION))
	return None


def is_built_stroke(stroke) -> bool:
	"""False for a stroke the runtime cannot apply as a height edit. A flatten dab of save version 0.3.0 has
	the target height as a fifth number, and the runtime skips a stroke with such a dab."""
	if not isinstance(stroke, dict):
		return True   # malformed, not unknown: save_lua_terrain_edits refuses it
	if stroke.get('op') and stroke['op'] not in TERRAIN_HEIGHT_OPS:
		return False
	return all(dab.count(',') <= 3 for dab in str(stroke.get('dabs') or '').split(';'))


def _entries(section) -> list:
	"""A section's records. MapEditor writes lists (and an empty one as {}); a map keyed by guid also counts
	per entry, and a plain value is one record."""
	if isinstance(section, dict):
		return list(section.values())
	return section if isinstance(section, list) else [section]


def _names(data) -> dict:
	"""guid -> readable name, for every guid the save itself puts a name to."""
	names = {}
	for obj in data:
		ref = obj.get('blueprintCtrRef') or {}
		for guid, name in ((ref.get('partitionGuid'), ref.get('name')), (ref.get('instanceGuid'), ref.get('name')),
						   (obj.get('guid'), obj.get('name'))):
			if guid and name:
				names[guid_key(guid)] = name
	return names


def _record_name(record, names) -> str:
	"""The best name a record of any section has: its own, else the one of the thing it points at, else the
	record itself, shortened."""
	if not isinstance(record, dict):
		return str(record)[:80]

	path = record.get('path')
	field = ' ' + '.'.join(str(p) for p in path) if isinstance(path, list) and path else ''

	for key in ('name', 'label'):
		if record.get(key):
			return str(record[key]) + field

	target = record.get('target')
	guids = [target] if isinstance(target, str) else []
	for holder in (target, record):
		if isinstance(holder, dict):
			guids += [holder.get(k) for k in ('instanceGuid', 'instance', 'blueprintGuid', 'partitionGuid', 'partition',
											  'guid', 'id', 'key') if isinstance(holder.get(k), (str, int))]
	for guid in guids:
		if guid_key(guid) in names:
			return names[guid_key(guid)] + field
	if guids:
		return str(guids[0]) + field
	return json.dumps(record, sort_keys=True)[:80]


def _override_field(key, override) -> str:
	path = override.get('path') if isinstance(override, dict) else None
	return '.'.join(str(p) for p in path) if isinstance(path, list) and path else str(key).lstrip('.')


def unbuilt_records(save) -> dict:
	"""{kind: [name, ...]} of everything in a save that the generator does not build, apart from objects
	(classify() covers those). Empty for a save that is built completely."""
	data = save.get('data') or []
	out = {}

	# An edited field reaches the level through the object's cloned blueprint in the ebx section. Without that
	# clone the object is built with its stock values.
	ebx = [e for e in save.get('ebx') or [] if e.get('partition')]
	cloned = {guid_key(e.get('objectGuid')) for e in ebx}
	by_guid = index_save(data)
	uncloned = [o for o in data if guid_key(o.get('guid')) not in cloned and classify(o, by_guid) in EMITS_ROD]
	for obj in uncloned:
		overrides = obj.get('overrides')
		if overrides:
			items = overrides.items() if isinstance(overrides, dict) else enumerate(overrides)
			out.setdefault(OBJECT_FIELD_EDIT, []).append('%s (%s): %s' % (
				obj.get('name'), obj.get('guid'), ', '.join(_override_field(k, v) for k, v in items)))

	for stroke in save.get('terrainEdits') or []:
		if not is_built_stroke(stroke):
			out.setdefault(UNBUILT_TERRAIN_STROKE, []).append('%s stroke %s' % (stroke.get('op'), stroke.get('id')))

	names = None
	for section in sorted(save):
		if section in BUILT_SECTIONS or save[section] in (None, [], {}, ''):
			continue
		records = _entries(save[section])
		if section == 'blueprintLayer':
			# MapEditor clones every instance of an edited blueprint, so an instance without a clone lost the edit
			stock = {guid_key((o.get('blueprintCtrRef') or {}).get('instanceGuid')) for o in uncloned}
			stock -= {guid_key(e['partition'].get('$primaryInstance')) for e in ebx if not guid_key(e.get('objectGuid'))}
			records = [r for r in records if guid_key(r.get('blueprintGuid')) in stock]
		elif section == 'assets':
			built = {e.get('name') for e in ebx}
			records = [r for r in records if 'MapEditorAssets/%s' % r.get('name') not in built]
		if not records:
			continue
		names = _names(data) if names is None else names
		out.setdefault(UNBUILT_SECTIONS.get(section, 'unknown section %r' % section), []).extend(
			_record_name(record, names) for record in records)

	return out


def describe_unbuilt(unbuilt, limit=20) -> list:
	"""One line per kind with its count, then the names."""
	lines = []
	for kind in sorted(unbuilt):
		lines.append('%d %s:' % (len(unbuilt[kind]), kind))
		lines += ['  ' + name for name in unbuilt[kind][:limit]]
		if len(unbuilt[kind]) > limit:
			lines.append('  ... and %d more' % (len(unbuilt[kind]) - limit))
	return lines
