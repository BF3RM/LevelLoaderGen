import json
import os
import shutil

MOD_JSON_FILE = "mod.json"
SB_FOLDER = 'sb'


def copy_mod_files(out_dir: str):
	mod_source_path = os.path.join(os.path.dirname(__file__), 'LevelLoader')

	print("Copying mod files to " + out_dir)
	shutil.copytree(mod_source_path, out_dir, dirs_exist_ok=True)


def superbundles_on_disk(mod_dir: str) -> list:
	"""Every superbundle the mod folder actually contains, as mod.json names them.

	mod.json is DERIVED from the folder, not from what this run happened to build. A superbundle is
	only usable when mod.json declares it (the engine never registers an undeclared one, and
	MountSuperBundle still returns ok -- see vu-resource-mounting-gotchas), so a mod.json written
	from one run's list silently disabled every level that run did not build: building one map into
	an existing rm-levelloader, or copying a one-level build over it, turned the others off.
	"""
	sb_root = os.path.join(mod_dir, SB_FOLDER)
	names = []

	for root, _, files in os.walk(sb_root):
		for name in files:
			if not name.endswith('.toc'):
				continue
			stem = os.path.splitext(name)[0]
			if not os.path.exists(os.path.join(root, stem + '.sb')):
				continue
			rel = os.path.relpath(os.path.join(root, stem), sb_root)
			names.append(rel.replace(os.sep, '/'))

	return sorted(names)


def generate_mod_json(name: str, version: str, superbundles: list, out_dir: str):
	mod_json = {
		"Name": name,
		"Authors": ["RealityMod Dev Team"],
		"Description": "Load custom levels created using MapEditor",
		"URL": "https://github.com/BF3RM/CustomLevelLoader",
		"Version": version,
		"HasWebUI": False,
		"HasVeniceEXT": True,
		"Dependencies": {
			"veniceext": "^1.1.0"
		},
		"Superbundles": superbundles
	}

	print("Generating mod.json")

	with open(os.path.join(out_dir, MOD_JSON_FILE), "w", newline='\n') as mod_json_file:
		json.dump(mod_json, mod_json_file, indent=2)
		mod_json_file.write('\n')


def generate_mod(name: str, version: str, built: list, out_dir: str):
	copy_mod_files(out_dir)

	superbundles = superbundles_on_disk(out_dir)
	missing = [sb for sb in built if sb not in superbundles]

	if missing:
		raise RuntimeError('built but not found in %s: %s' % (out_dir, ', '.join(missing)))

	others = [sb for sb in superbundles if sb not in built]
	if others:
		print('Keeping %d superbundle(s) already in the mod folder: %s' % (len(others), ', '.join(others)))

	generate_mod_json(name, version, superbundles, out_dir)
