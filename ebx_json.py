import uuid
import json
import os
import copy
import shutil

import ebx_to_rime
import save_model

from templates import subWorldDataTemp, objectBlueprintTemp, referenceObjectDataTemp, effectReferenceObjectDataTemp

BUNDLE_PREFIX = 'CustomLevels'
INTERMEDIATE_FOLDER_NAME = 'intermediate'
MAP_SAVES_FOLDER_NAME = 'map_saves'
EBX_FOLDER_NAME = 'ebx_json'
LUA_LEVELS_PATH = os.path.join('ext', 'Shared', 'Levels')

# Fixed namespace so re-baking a project yields the same partition guids for its overridden
# blueprints, which keeps rebuilt bundles diffable and reproducible.
OVERRIDE_PARTITION_NS = uuid.UUID('6f9619ff-8b86-d011-b42d-00c04fc964ff')

# Namespace for every guid the generator invents for a level partition (the partition itself, its
# SubWorldData, descriptor, registry and WorldPart). Derived from the bundle name, so the same save
# always bakes to the same bytes and two levels can never collide. Changing it changes every guid
# in every level, so don't.
LEVEL_PARTITION_NS = uuid.UUID('3b1f2c8e-5d4a-4e6b-9c1d-7a2e8f6b0c41')

# IndexInBlueprint is a UInt16 and 65535 is the engine's "none" sentinel (see
# vu-level-content-must-be-in-level-sb): an index past it makes Rime abort the build.
FIRST_OBJECT_INDEX = 30001
MAX_OBJECT_INDEX = 65534


def build_override_partitions(json_save, map_name, allow_drops=False):
	"""EBX overrides -> ({objectGuid: (partitionGuid, name, partition)}, {stockGuid: (name, partition)}).

	MapEditor clones an instance's blueprint the first time one of its EBX fields is edited, so
	that the edit isolates to that instance. The clone only exists at runtime, so the save carries
	it serialized; without this it is dropped and the baked level silently uses the stock blueprint.

	Each overridden instance gets its OWN partition and only its own ReferenceObjectData is
	repointed, which is what keeps sibling instances of the same prefab on the stock blueprint.
	"""
	overrides = {}
	blueprint_wide = {}
	# References the serializer could not place: it writes a container whose partition VEXT does not report
	# (one reached through another container, like a blueprint's Mesh or PhysicsData) with the zero
	# partition guid, which reads as "this partition", where it does not exist. Stripping them leaves an
	# object with no mesh and no physics: the server runs it, a client never finishes loading the level
	# (measured 2026-12-17). That is a loss, not a lossy-but-loadable outcome.
	lost = []

	for entry in json_save.get('ebx') or []:
		object_guid = str(entry.get('objectGuid') or '').strip().lower()
		partition = entry.get('partition')

		if not partition:
			continue

		if not object_guid:
			# Apply-to-Blueprint: emit the modified partition under the STOCK partition's own guid
			# and name, so the custom bundle SHADOWS it. Every reference picks it up, including the
			# vanilla ReferenceObjectDatas this generator never emits and therefore could never
			# repoint. It also keeps the blueprint's identity and registration intact, which a new
			# blueprint does not.
			# Apply-to-Blueprint. Emitting this under the STOCK partition's own name so the bundle
			# shadows it was implemented and DISPROVEN in game — a later-loaded bundle does not
			# override a stock partition, and nothing changed. So emit it as an ordinary custom
			# partition instead and repoint every ROD we emit that uses that blueprint, which is
			# the same mechanism per-instance overrides already use and which is known to work.
			stock_guid = str(partition.get('$guid') or '').strip()
			stock_primary = str(partition.get('$primaryInstance') or '').strip()

			if not stock_guid or not stock_primary:
				print('  ! blueprint-wide override has no partition guid/primary instance; skipped')
				continue

			new_guid = str(uuid.uuid5(OVERRIDE_PARTITION_NS, 'blueprint:' + stock_guid))
			new_name = BUNDLE_PREFIX + '/' + map_name + '/bp_' + stock_guid.lower()
			converted = ebx_to_rime.convert_partition(partition, new_guid, new_name)
			pruned = ebx_to_rime.strip_dangling_references(converted)

			if pruned:
				lost.append((new_name, pruned))

			# Keyed by the STOCK primary instance guid: any object whose blueprintCtrRef points at
			# it gets repointed at this copy instead.
			blueprint_wide[stock_primary.lower()] = (new_guid, new_name, converted)
			continue

		partition_guid = str(uuid.uuid5(OVERRIDE_PARTITION_NS, object_guid))
		partition_name = BUNDLE_PREFIX + '/' + map_name + '/' + object_guid
		converted = ebx_to_rime.convert_partition(partition, partition_guid, partition_name)

		pruned = ebx_to_rime.strip_dangling_references(converted)
		if pruned:
			lost.append((entry.get('name') or object_guid, pruned))
		dangling = ebx_to_rime.dangling_references(converted)
		if dangling:
			# Compiles fine, fails at load — worth saying before it ships.
			print('  ! %d dangling internal reference(s) in override for %s (first: %s)'
				  % (len(dangling), object_guid, dangling[0][1]))

		overrides[object_guid] = (partition_guid, partition_name, converted)

	if lost:
		message = '%s: %d EBX override partition(s) reference containers that are not in them and name no ' \
				  'other partition (saved by a MapEditor that wrote the zero partition guid for them):\n%s' % (
					  map_name, len(lost), '\n'.join('  %s: %d reference(s)' % l for l in lost))
		if not allow_drops:
			raise UnrepresentableObjects(message + '\n(re-save the project with a current MapEditor; '
											 '--allow-drops bakes them without those references)')
		print('  ! ' + message)

	return overrides, blueprint_wide


def level_guid(bundle_name: str, role: str) -> str:
	return str(uuid.uuid5(LEVEL_PARTITION_NS, bundle_name.lower() + ':' + role))


def create_initial_partition_struct(name, bundle_name):
	ebx = copy.deepcopy(subWorldDataTemp)
	partition_guid = level_guid(bundle_name, 'partition')
	ebx['PartitionGuid'] = partition_guid

	sub_world_data_guid = level_guid(bundle_name, 'subworld')
	descriptor_guid = level_guid(bundle_name, 'descriptor')
	registry_guid = level_guid(bundle_name, 'registry')
	world_part_data_guid = level_guid(bundle_name, 'worldpart')
	world_part_rod_guid = level_guid(bundle_name, 'worldpart-reference')
	ebx['PrimaryInstanceGuid'] = sub_world_data_guid

	# recreate the dict with the generated guids as keys
	new_dict = {
		sub_world_data_guid: ebx['Instances']['SubWorldDataGuid'],
		descriptor_guid: ebx['Instances']['DescriptorGuid'],
		registry_guid: ebx['Instances']['RegistryGuid'],
		world_part_data_guid: ebx['Instances']['WorldPartDataGuid'],
		world_part_rod_guid: ebx['Instances']['WorldPartRODGuid']
	}

	new_dict[sub_world_data_guid]['Descriptor']['InstanceGuid'] = descriptor_guid
	new_dict[sub_world_data_guid]['Descriptor']['PartitionGuid'] = partition_guid
	new_dict[sub_world_data_guid]['RegistryContainer']['InstanceGuid'] = registry_guid
	new_dict[sub_world_data_guid]['RegistryContainer']['PartitionGuid'] = partition_guid

	new_dict[registry_guid]['BlueprintRegistry'][0]['PartitionGuid'] = partition_guid
	new_dict[registry_guid]['BlueprintRegistry'][0]['InstanceGuid'] = sub_world_data_guid
	new_dict[registry_guid]['BlueprintRegistry'][1]['PartitionGuid'] = partition_guid
	new_dict[registry_guid]['BlueprintRegistry'][1]['InstanceGuid'] = world_part_data_guid

	new_dict[world_part_rod_guid]['Blueprint']['PartitionGuid'] = partition_guid
	new_dict[world_part_rod_guid]['Blueprint']['InstanceGuid'] = world_part_data_guid

	new_dict[sub_world_data_guid]['Objects'][0]['PartitionGuid'] = partition_guid
	new_dict[sub_world_data_guid]['Objects'][0]['InstanceGuid'] = world_part_rod_guid
	new_dict[registry_guid]['ReferenceObjectRegistry'][0]['PartitionGuid'] = partition_guid
	new_dict[registry_guid]['ReferenceObjectRegistry'][0]['InstanceGuid'] = world_part_rod_guid

	new_dict[world_part_data_guid]['Name'] = name

	ebx['Instances'] = new_dict
	return ebx


class UnrepresentableObjects(Exception):
	"""The save holds something the baked level cannot contain. Raised rather than printed: the
	whole point of the generator is that the level ships what the mapper made, and a warning in a
	CI log is how the original generator lost thousands of objects without anyone noticing."""


def _exclude(vanilla_rods: dict, ref: dict):
	partition = ref['partitionGuid']
	instance = ref['instanceGuid']
	instances = vanilla_rods.setdefault(partition, [])
	if instance not in instances:
		instances.append(instance)


# The placements of transient bangers go after every other placement (in/transient_bangers.json: "<Level>/<GameMode>"
# -> {blueprint partition guid: {Name, TimeToLive}}, written by MapEditor's tools/content_mod.py from Rime
# find_transient_bangers: a blueprint whose Object is a BangerEntityData and which has no connections). The level
# spawns its placements in this order. Observed on XP3_Shield and XP5_002 layouts: every static banger the level
# spawned after the first transient one never reached a client that joined later (the client held the two vehicle
# wrecks placed ahead of the first AH6 wreck, and none of the six bangers after it); with the transient ones spawned last,
# the client holds them all. The game's own levels place no transient bangers, so their static ones always come first.
def emit_order(data: list, transient: dict = None) -> list:
	if not transient:
		return data
	late = {str(k).lower() for k in transient}
	is_late = lambda obj: str((obj.get('blueprintCtrRef') or {}).get('partitionGuid', '')).lower() in late
	deferred = [obj for obj in data if is_late(obj)]
	if deferred:
		print('Emitting %d transient banger placement(s) after the other %d' % (len(deferred), len(data) - len(deferred)))
	return [obj for obj in data if not is_late(obj)] + deferred


def process_save_file(json_save: dict, world_part_data_name: str, variation_map: dict,
					  overrides: dict = None, blueprint_wide: dict = None, allow_drops: bool = False,
					  bundle_name: str = None, transient: dict = None):
	"""The level partition for one save, and the level ReferenceObjectDatas to exclude.

	bundle_name seeds the partition's guids (level_guid). The generator passes the level's bundle name; a
	caller that does not (MapEditor's offline tests, written against the older signature, whose positional
	parameters are kept) gets guids seeded from world_part_data_name, still deterministic.

	transient is the blueprints (by partition guid) whose placements the server keeps as transient bangers
	(in/transient_bangers.json, see emit_order); their placements are emitted after every other placement.
	"""
	bundle_name = bundle_name or world_part_data_name
	vanilla_rods = {}
	overrides = overrides or {}
	blueprint_wide = blueprint_wide or {}
	# Create structure
	ebx = create_initial_partition_struct(world_part_data_name, bundle_name)

	# clean up
	swd = ebx['Instances'][ebx['PrimaryInstanceGuid']]
	rc = ebx['Instances'][swd['RegistryContainer']['InstanceGuid']]
	wprod = ebx['Instances'][swd['Objects'][0]['InstanceGuid']]
	wpd = ebx['Instances'][wprod['Blueprint']['InstanceGuid']]

	data = json_save.get('data') or []
	by_guid = save_model.index_save(data)
	registered_blueprints = set()
	unrepresentable = []

	# A custom child moved away from where its prefab puts it cannot be expressed by pointing at
	# the stock prefab. MapEditor cannot do that today (it saves children but never moves them),
	# so this is a guard, not a feature: if it ever happens the build says so instead of shipping
	# the child where the prefab, not the mapper, put it.
	_, _, moved_children = save_model.child_consistency(data, by_guid)
	moved_children = set(moved_children)
	restored = save_model.restored_children(data, by_guid)

	for obj in emit_order(data, transient):
		category = save_model.classify(obj, by_guid)

		if category == save_model.CUSTOM_CHILD and save_model.guid_key(obj['guid']) in moved_children:
			category = save_model.CUSTOM_CHILD_EDITED
		elif category == save_model.CUSTOM_CHILD and save_model.guid_key(obj['guid']) in restored:
			category = save_model.CUSTOM_CHILD_RESTORED

		if category in save_model.UNREPRESENTABLE:
			unrepresentable.append((category, obj.get('guid'), obj.get('name')))
			continue

		# Every ReferenceObjectData the level ships that the mapper changed is excluded, and (unless
		# it was deleted) re-emitted below at its new transform. That includes children of the
		# level's own prefabs: their ReferenceObjectData lives in the prefab's partition, and is
		# excluded there, exactly as MapEditor's LevelInjector patches it on a project load.
		#
		# A vanilla object that was EDITED (variation, overrides) comes through as Custom but still
		# names the level ReferenceObjectData it replaced. Exclude that original whatever the origin
		# says, or the baked level keeps the untouched vanilla object AND adds ours on top of it --
		# which looks exactly like "my override did nothing".
		original = save_model.original_ref(obj)
		if category in save_model.EXCLUDES_ORIGINAL or (
				obj.get('origin') == save_model.ORIGIN_CUSTOM and original.get('instanceGuid')):
			if original.get('partitionGuid') and original.get('instanceGuid'):
				_exclude(vanilla_rods, original)
			elif category in save_model.EXCLUDES_ORIGINAL:
				unrepresentable.append(('vanilla-without-originalRef', obj.get('guid'), obj.get('name')))
				continue

		if category not in save_model.EMITS_ROD:
			continue

		reference_object_data_guid = obj['guid'].lower()

		reference_object_data = None

		# Use effectROD if it's an effect
		if obj['blueprintCtrRef']['typeName'] == 'EffectBlueprint':
			reference_object_data = copy.deepcopy(effectReferenceObjectDataTemp)
		else:
			reference_object_data = copy.deepcopy(referenceObjectDataTemp)

		# An instance with EBX overrides points at its OWN cloned blueprint instead of the stock
		# one. Every other instance of the same prefab is untouched and still resolves the stock
		# blueprint, which is what makes the override per-instance rather than global.
		override = overrides.get(reference_object_data_guid)

		# A blueprint-wide override applies to EVERY instance of that blueprint, so any object we
		# emit which uses it points at the modified copy -- unless this instance also has its own
		# per-instance override, which is more specific and wins.
		bp_wide = None

		if override is None:
			bp_key = str(obj['blueprintCtrRef'].get('instanceGuid', '')).lower()
			bp_wide = blueprint_wide.get(bp_key)

		def register(partition_guid, instance_guid):
			# Once per blueprint: the registry is a set as far as the engine is concerned, and
			# registry DUPLICATION is one of the things a level is checked for
			# (bf3-emitted-level-must-match-game-shape).
			key = (partition_guid.lower(), instance_guid.lower())
			if key in registered_blueprints:
				return
			registered_blueprints.add(key)
			rc['BlueprintRegistry'].append({'PartitionGuid': partition_guid, 'InstanceGuid': instance_guid})

		if bp_wide is not None:
			bp_guid, _, bp_partition = bp_wide
			reference_object_data['Blueprint']['InstanceGuid'] = bp_partition['PrimaryInstanceGuid']
			reference_object_data['Blueprint']['PartitionGuid'] = bp_guid
			register(bp_guid, bp_partition['PrimaryInstanceGuid'])
		elif override is not None:
			override_partition_guid, _, override_partition = override
			reference_object_data['Blueprint']['InstanceGuid'] = override_partition['PrimaryInstanceGuid']
			reference_object_data['Blueprint']['PartitionGuid'] = override_partition_guid

			# A blueprint the level points at must ALSO be registered, exactly as the generator
			# registers the SubWorldData and WorldPartData it creates. Without this the
			# ReferenceObjectData resolves to nothing and the object simply does not appear in the
			# world -- no error, it is just missing. (Observed: every overridden light pole vanished
			# from the baked level while unoverridden ones were fine.)
			register(override_partition_guid, override_partition['PrimaryInstanceGuid'])
		else:
			reference_object_data['Blueprint']['InstanceGuid'] = obj['blueprintCtrRef']['instanceGuid']
			reference_object_data['Blueprint']['PartitionGuid'] = obj['blueprintCtrRef']['partitionGuid']

		index = len(wpd['Objects']) + FIRST_OBJECT_INDEX
		if index > MAX_OBJECT_INDEX:
			raise UnrepresentableObjects('%s: more than %d objects do not fit IndexInBlueprint (UInt16)'
										 % (bundle_name, MAX_OBJECT_INDEX - FIRST_OBJECT_INDEX + 1))
		reference_object_data['IndexInBlueprint'] = index
		reference_object_data['IsEventConnectionTarget'] = 3  # Realm.Realm_None
		reference_object_data['IsPropertyConnectionTarget'] = 3
		reference_object_data['CastSunShadowEnable'] = True
		reference_object_data['Excluded'] = False

		# handle variation
		variation = None

		if obj.get('variation') not in (None, 0):
			variation = variation_map.get(str(obj['variation']))

			if variation is None:
				# Dropping it would bake the object with its DEFAULT look, silently.
				unrepresentable.append(('unknown-variation-' + str(obj['variation']), obj.get('guid'), obj.get('name')))
				continue

		if variation is not None:
			reference_object_data['ObjectVariation'] = {
				'PartitionGuid': variation[0],
				'InstanceGuid': variation[1]
			}

		# `transform` is the WORLD transform, and the level's WorldPart sits at the origin, so it
		# is also the right BlueprintTransform -- for a moved prefab child too, whose original
		# lived in its prefab's space and has been excluded above.
		transform = copy.deepcopy(obj['transform'])

		# Fix left/right difference
		transform['right'] = transform.pop('left')
		reference_object_data['BlueprintTransform'] = transform

		ref = {
			'PartitionGuid': ebx['PartitionGuid'],
			'InstanceGuid': reference_object_data_guid
		}

		if reference_object_data_guid in ebx['Instances']:
			unrepresentable.append(('duplicate-guid', obj.get('guid'), obj.get('name')))
			continue

		# Add to dictionary in root, add reference in worlpartdata.objects and registrycontainer.referenceobjectregistry
		ebx['Instances'][reference_object_data_guid] = reference_object_data
		rc['ReferenceObjectRegistry'].append(ref)
		wpd['Objects'].append(ref)

	if unrepresentable:
		lines = ['  %s %s %s' % entry for entry in unrepresentable[:20]]
		message = ('%s: %d object(s) cannot be baked as the mapper made them:\n%s'
				   % (bundle_name, len(unrepresentable), '\n'.join(lines)))
		if not allow_drops:
			raise UnrepresentableObjects(message + '\n(--allow-drops bakes the rest and leaves these out)')
		print('  ! ' + message)

	return ebx, vanilla_rods


# Outputs a lua file with the gamemode maps, allowing LevelLoader to work with custom bundles and use the same bundle for
# multiple gamemodes. Supports custom gamemodes too
def save_bundles_lua_map(bundles_lua_map: dict, out_dir: str):
	if bundles_lua_map:
		lua_out_path = os.path.join(out_dir, LUA_LEVELS_PATH)
		if not os.path.exists(lua_out_path):
			os.makedirs(lua_out_path)

		bundles_lua_map_json = json.dumps(bundles_lua_map, indent=1)
		bundles_lua_map_json = 'return [[\n' + bundles_lua_map_json + '\n]]'

		with open(os.path.join(lua_out_path, 'BundlesMap.lua'), "w", newline='\n') as f:
			f.write(bundles_lua_map_json)


# Outputs the game-mode sub-world each custom level is nested under (in/subworld_parents.json: "<Level>/<GameMode>"
# -> the sub-worlds' bundles from the LevelData down to it, each referencing the next, e.g.
# "XP5_002/ConquestLarge0": ["Levels/XP5_002/Conquest", "Levels/XP5_002/CQL"]; a single name for one the LevelData
# references itself). A sub-world sees only the compartments above it, so nested there the custom level sees those
# game-mode bundles' content as well as the main bundle's. Without an entry it is nested in the LevelData, as before.
def save_subworld_parents_lua(parents: dict, out_dir: str):
	lua_out_path = os.path.join(out_dir, LUA_LEVELS_PATH)
	path = os.path.join(lua_out_path, 'SubWorldParents.lua')
	if not parents:
		# a build without parents into an earlier build's folder must not keep its table
		if os.path.exists(path):
			os.remove(path)
	else:
		os.makedirs(lua_out_path, exist_ok=True)
		table = {k.replace(' ', '_').lower(): [x.lower() for x in ([v] if isinstance(v, str) else v)]
				 for k, v in sorted(parents.items())}
		with open(path, "w", newline='\n') as f:
			f.write('return [[\n' + json.dumps(table, indent=1, sort_keys=True) + '\n]]')


# Adds the registry entries the content a custom level carries needs (in/content_registry.json: "<Level>/<GameMode>"
# -> {"RegistryContainer.<Kind>": [{PartitionGuid, InstanceGuid}]}, written by MapEditor's tools/content_mod.py) to its
# sub-world's RegistryContainer. A client resolves the entities the server ghosts through the registries the level
# and its sub-worlds list, and the content a custom level carries (a vehicle wreck from another game mode) is listed in
# no other: XP3_Shield and XP5_002 ran on the server and every joining client exited 5 at deploy. A game sub-world lists
# the same entries for the blueprints it ships. Entries already listed are not listed twice.
def add_content_registry(ebx: dict, entries: dict) -> int:
	swd = ebx['Instances'][ebx['PrimaryInstanceGuid']]
	rc = ebx['Instances'][swd['RegistryContainer']['InstanceGuid']]
	added = 0
	for kind, refs in sorted(entries.items()):
		field = kind.split('.')[-1]
		listed = rc.setdefault(field, [])
		have = {(str(r['PartitionGuid']).lower(), str(r['InstanceGuid']).lower()) for r in listed}
		for ref in refs:
			key = (str(ref['PartitionGuid']).lower(), str(ref['InstanceGuid']).lower())
			if key in have:
				continue
			have.add(key)
			listed.append({'PartitionGuid': ref['PartitionGuid'], 'InstanceGuid': ref['InstanceGuid']})
			added += 1
	return added


# Save EBX in JSON files to be later compiled by Rime
def save_ebx_json(ebx: dict, map_name: str, gamemode_name: str):
	ebx_out_path = os.path.join(
		os.getcwd(), INTERMEDIATE_FOLDER_NAME, EBX_FOLDER_NAME, map_name)
	if not os.path.exists(ebx_out_path):
		os.makedirs(ebx_out_path)

	with open(os.path.join(ebx_out_path, gamemode_name + '.json'), "w", newline='\n') as f:
		json.dump(ebx, f, indent=2)


def save_override_partitions(overrides: dict, map_name: str, gamemode_name: str):
	"""Write each overridden instance's blueprint next to the level partition.

	bundles.py adds EVERY file in the map's intermediate folder to the bundle, so writing them
	here is all that is needed to get them compiled in.
	"""
	if not overrides:
		return

	# Into a "<gamemode>.d" sidecar folder, NOT next to the gamemode partition. bundles.py builds
	# one bundle per FILE, and the level is patched with a SubWorldReferenceObjectData naming a
	# single bundle — so a partition in its own bundle is never loaded, and an object pointing at
	# it silently disappears (its vanilla original is excluded, and the replacement never resolves).
	# The sidecar tells bundles.py to put these in the SAME bundle as the level partition.
	ebx_out_path = os.path.join(os.getcwd(), INTERMEDIATE_FOLDER_NAME, EBX_FOLDER_NAME,
								map_name, gamemode_name + '.d')

	if not os.path.exists(ebx_out_path):
		os.makedirs(ebx_out_path)

	for object_guid, (_, _, partition) in overrides.items():
		with open(os.path.join(ebx_out_path, object_guid + '.json'), 'w', newline='\n') as f:
			json.dump(partition, f, indent=2)


def save_blueprint_wide_partitions(blueprint_wide: dict, map_name: str, gamemode_name: str):
	"""Blueprint-wide overrides, written into the same sidecar the per-instance overlays use."""
	if not blueprint_wide:
		return

	out_path = os.path.join(os.getcwd(), INTERMEDIATE_FOLDER_NAME, EBX_FOLDER_NAME,
							map_name, gamemode_name + '.d')

	if not os.path.exists(out_path):
		os.makedirs(out_path)

	for stock_primary, (new_guid, _, partition) in blueprint_wide.items():
		with open(os.path.join(out_path, 'bp_' + stock_primary + '.json'), 'w', newline='\n') as f:
			json.dump(partition, f, indent=2)


def save_lua_vanilla_modifications(vanillaRODs: dict, map_name: str, gamemode_name: str, out_dir: str):
	# Save list of modified vanilla RODs in Lua tables
	vanillaRODsJSON = json.dumps(vanillaRODs, indent=1)
	vanillaRODsJSON = 'return [[\n' + vanillaRODsJSON + '\n]]'

	out_file_name = map_name + '_' + gamemode_name
	lua_out_path = os.path.join(out_dir, LUA_LEVELS_PATH, map_name)
	if not os.path.exists(lua_out_path):
		os.makedirs(lua_out_path)

	with open(os.path.join(lua_out_path, out_file_name + '.lua'), "w", newline='\n') as f:
		f.write(vanillaRODsJSON)
	f.close()


##############################################


def save_lua_terrain_edits(strokes: list, map_name: str, gamemode_name: str, out_dir: str):
	"""Terrain strokes for the runtime to apply (LevelLoader/ext/Shared/Terrain.lua).

	Terrain height edits are not EBX: VU applies them through its TerrainEditing library at runtime,
	so they ship as data next to the excluded-ROD lists and the mod applies them while the level
	loads. The stroke format is MapEditor's own (ext/Shared/Modules/TerrainEdits.lua):
	{id, op, author, dabs}, dabs being "x,z,radius,delta;..." in metres. It is passed through
	untouched so both sides decode exactly the same text.
	"""
	if not strokes:
		return

	clean = []
	for i, stroke in enumerate(strokes):
		dabs = stroke.get('dabs') if isinstance(stroke, dict) else None
		if not isinstance(dabs, str) or not dabs.strip():
			raise UnrepresentableObjects('terrain stroke %d of %s/%s has no dabs' % (i, map_name, gamemode_name))
		if ']]' in dabs:
			raise UnrepresentableObjects('terrain stroke %d of %s/%s is not a dab list' % (i, map_name, gamemode_name))
		clean.append({'id': str(stroke.get('id', i)), 'op': str(stroke.get('op', '')), 'dabs': dabs})

	lua_out_path = os.path.join(out_dir, LUA_LEVELS_PATH, map_name)
	os.makedirs(lua_out_path, exist_ok=True)

	with open(os.path.join(lua_out_path, map_name + '_' + gamemode_name + '_Terrain.lua'), 'w', newline='\n') as f:
		f.write('return [[\n' + json.dumps(clean, indent=1) + '\n]]\n')


def generate_ebx_json(in_dir: str, out_dir: str, allow_drops: bool = False):
	with open(os.path.join(os.path.dirname(__file__), 'VariationMap.json'), 'r') as f:
		variation_map = json.load(f)

	map_saves_path = os.path.join(in_dir, MAP_SAVES_FOLDER_NAME)

	# Load gamemode maps (for supporting custom gamemode names)
	gamemode_map_path = os.path.join(in_dir, 'gamemode_map.json')
	gamemode_map = None
	if os.path.exists(gamemode_map_path):
		with open(gamemode_map_path, 'r') as f:
			gamemode_map = json.load(f)

	bundles_lua_map = {}

	content_registry_path = os.path.join(in_dir, 'content_registry.json')
	content_registry = {}
	if os.path.exists(content_registry_path):
		with open(content_registry_path, 'r') as f:
			content_registry = {k.lower(): v for k, v in json.load(f).items()}

	transient_path = os.path.join(in_dir, 'transient_bangers.json')
	transient_bangers = {}
	if os.path.exists(transient_path):
		with open(transient_path, 'r') as f:
			transient_bangers = {k.lower(): v for k, v in json.load(f).items()}

	# Remove intermediate folder
	if os.path.exists(os.path.join(os.getcwd(), INTERMEDIATE_FOLDER_NAME)):
		shutil.rmtree(os.path.join(os.getcwd(), INTERMEDIATE_FOLDER_NAME))

	seen = {}
	regenerated_maps = set()

	# SORTED: os.listdir order is whatever the filesystem returns, and it decides the order levels
	# are written in. A build must not depend on which machine ran it.
	for filename in sorted(os.listdir(map_saves_path)):
		file_path = os.path.join(map_saves_path, filename)

		if not os.path.isfile(file_path):
			continue

		extension = os.path.splitext(filename)[1]

		if extension != '.json':
			continue

		with open(file_path, 'r', encoding='utf-8') as f:
			json_save = json.load(f)

		print('Processing file ' + filename)

		map_name = json_save['header']['mapName']
		gamemode_name = json_save['header']['gameModeName']

		# Two saves for one level would silently overwrite each other's partition.
		level_key = (map_name + '/' + gamemode_name).lower()
		if level_key in seen:
			raise UnrepresentableObjects('%s and %s both bake %s/%s' % (seen[level_key], filename, map_name, gamemode_name))
		seen[level_key] = filename

		# A level's Lua is rewritten from scratch, so files from an earlier build of it (a gamemode
		# that is no longer in the save, terrain that was removed) cannot linger in an output folder
		# that is being built into again.
		if map_name not in regenerated_maps:
			shutil.rmtree(os.path.join(out_dir, LUA_LEVELS_PATH, map_name), ignore_errors=True)
			regenerated_maps.add(map_name)

		# Save the gamemodes that this bundle will be loaded in a new
		# lua map: key -> map+gamemode loaded, value -> bundle to load
		# Basically it inverts the provided gamemode map
		if gamemode_map:
			bundle_path = map_name + '/' + gamemode_name
			if bundle_path in gamemode_map:
				for x in gamemode_map[bundle_path]:
					bundles_lua_map[x] = bundle_path

		bundle_name = BUNDLE_PREFIX + "/" + map_name + '/' + gamemode_name
		partition_name = bundle_name.lower()
		world_part_data_name = BUNDLE_PREFIX + "/" + map_name + '/' + 'Main'

		overrides, blueprint_wide = build_override_partitions(json_save, map_name, allow_drops)

		if overrides:
			print('Baking %d per-instance EBX override(s)' % len(overrides))

		if blueprint_wide:
			print('Baking %d blueprint-wide override(s)' % len(blueprint_wide))

		ebx, vanilla_rods = process_save_file(json_save, world_part_data_name, variation_map,
											  overrides, blueprint_wide, allow_drops, bundle_name=bundle_name,
											  transient=transient_bangers.get(level_key))

		carried = content_registry.get(level_key)
		if carried:
			print('Registering %d entr(ies) for the content %s/%s carries' % (add_content_registry(ebx, carried), map_name, gamemode_name))

		ebx['Name'] = partition_name
		swd = ebx['Instances'][ebx['PrimaryInstanceGuid']]
		swd['Name'] = bundle_name

		# Save EBX in JSON files
		save_ebx_json(ebx, map_name, gamemode_name)
		save_override_partitions(overrides, map_name, gamemode_name)
		save_blueprint_wide_partitions(blueprint_wide, map_name, gamemode_name)

		save_lua_vanilla_modifications(vanilla_rods, map_name, gamemode_name, out_dir)
		save_lua_terrain_edits(json_save.get('terrainEdits'), map_name, gamemode_name, out_dir)

		strokes = len(json_save.get('terrainEdits') or [])
		if strokes:
			print('Shipping %d terrain stroke(s)' % strokes)

	save_bundles_lua_map(bundles_lua_map, out_dir)

	parents_path = os.path.join(in_dir, 'subworld_parents.json')
	parents = None
	if os.path.exists(parents_path):
		with open(parents_path, 'r') as f:
			parents = json.load(f)
	save_subworld_parents_lua(parents, out_dir)
