"""Install a generated level loader into a server's Admin/Mods, merging with what is there.

	python install.py mods/rm-levelloader <Server>/Admin/Mods

Copying a build over an installed rm-levelloader with `cp -r` merges the folders but REPLACES
mod.json, and mod.json is the list of superbundles the engine registers -- so installing a
one-level build used to switch every other level off, with no error anywhere. This copies the
build's files over the installed ones and then rewrites mod.json from the superbundles that are
actually in the installed folder.
"""
import json
import os
import shutil
import sys

import mod_generator


def install(built_mod: str, mods_dir: str) -> str:
	with open(os.path.join(built_mod, mod_generator.MOD_JSON_FILE), 'r') as f:
		built = json.load(f)

	target = os.path.join(mods_dir, built['Name'])
	os.makedirs(target, exist_ok=True)

	for entry in sorted(os.listdir(built_mod)):
		if entry == mod_generator.MOD_JSON_FILE:
			continue
		source = os.path.join(built_mod, entry)
		if os.path.isdir(source):
			shutil.copytree(source, os.path.join(target, entry), dirs_exist_ok=True)
		else:
			shutil.copy2(source, os.path.join(target, entry))

	superbundles = mod_generator.superbundles_on_disk(target)
	missing = [sb for sb in built.get('Superbundles', []) if sb not in superbundles]
	if missing:
		raise RuntimeError('installed, but these superbundles are not in %s: %s' % (target, ', '.join(missing)))

	built['Superbundles'] = superbundles
	with open(os.path.join(target, mod_generator.MOD_JSON_FILE), 'w', newline='\n') as f:
		json.dump(built, f, indent=2)
		f.write('\n')

	print('Installed %s %s into %s (%d superbundles)' % (built['Name'], built['Version'], target, len(superbundles)))
	return target


if __name__ == '__main__':
	if len(sys.argv) != 3:
		print(__doc__)
		sys.exit(2)
	install(sys.argv[1], sys.argv[2])
