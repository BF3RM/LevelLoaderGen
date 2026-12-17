import json
import os
import subprocess

import rime
import toc

WIN32_PREFIX = 'Win32'
BUNDLE_PREFIX = 'CustomLevels'
FROSTBITE_VER = 'Frostbite2_0'
INTERMEDIATE_FOLDER_NAME = 'intermediate'
EBX_JSON_FOLDER_NAME = 'ebx_json'
SB_OUTPUT_FOLDER_NAME = 'sb'

# Everything Rime prints for these commands when they succeed. Rime's REPL keeps going after a
# failed command and exits 0 either way, so its output is the only place a failure shows up --
# and an unread failure ships a mod with a level missing.
RIME_SUCCESS_LINES = {
	'Building bundle. Please wait...',
	'Bundle successfully built and added to superbundle!',
	'Building superbundle. Please wait...',
	'Superbundle successfully built!',
}


def _sorted_dir(path):
	# os.listdir order is the filesystem's, and it decides command order, i.e. the bytes of the
	# superbundle. Sorted, a build does not depend on which machine ran it.
	return sorted(os.listdir(path))


def generate_bundles(rime_path: str, out_dir: str, levels: list = None):
	input_path = os.path.join(
		os.getcwd(), INTERMEDIATE_FOLDER_NAME, EBX_JSON_FOLDER_NAME)
	# ABSOLUTE, because this path is handed to Rime and Rime is run with cwd=rime_path (see the
	# subprocess call at the end of this function). A relative -o/--output therefore resolved
	# against Rime's own directory: the superbundle was written to <rime>/mods/<name>/sb/ and the
	# generated mod shipped with an EMPTY sb/ -- a level loader with no content, and no error
	# anywhere, since Rime reported "Superbundle successfully built!" for the copy it did write.
	output_path = os.path.abspath(os.path.join(out_dir, SB_OUTPUT_FOLDER_NAME))

	if not os.path.exists(output_path):
		os.makedirs(output_path)
	commands = []

	super_bundle_names = []
	bundle_count = 0
	print('Superbundles:')

	commands_path = os.path.join(os.getcwd(), INTERMEDIATE_FOLDER_NAME, 'commands.txt')

	for mapName in _sorted_dir(input_path):
		# build superbundle
		sb_name = WIN32_PREFIX + '/' + BUNDLE_PREFIX + '/' + mapName + '/' + mapName
		commands.append('build_sb ' + sb_name + ' ' +
						FROSTBITE_VER + ' \"' + output_path + '\"\n')

		for file in _sorted_dir(os.path.join(input_path, mapName)):
			file_name = os.path.splitext(file)[0]  # Remove extension
			file_path = os.path.join(input_path, mapName, file)

			if not os.path.isfile(file_path):
				continue

			# build bundle. The Win32/ prefix is not optional: without it the toc records a bundle
			# id the engine cannot resolve and the server wedges on level load, after a build that
			# reported success (build-bundle-needs-the-win32-prefix).
			bundle_name_w32 = WIN32_PREFIX + '/' + BUNDLE_PREFIX + '/' + mapName + '/' + file_name
			commands.append('build_bundle ' + bundle_name_w32 + '\n')
			bundle_count += 1

			partition_name = BUNDLE_PREFIX + '/' + mapName + '/' + file_name

			# add partition to bundle and build bundle
			commands.append('add_json_partition ' + partition_name.lower() + ' \"' + file_path + '\"\n')

			# Extra partitions that must live in THIS bundle rather than one of their own -- the
			# level is patched with a SubWorldReferenceObjectData naming a single bundle, so
			# anything in a separate bundle is never loaded and objects referencing it vanish.
			sidecar_path = os.path.join(input_path, mapName, file_name + '.d')

			if os.path.isdir(sidecar_path):
				for sidecar_file in _sorted_dir(sidecar_path):
					if not sidecar_file.endswith('.json'):
						continue

					sidecar_partition = BUNDLE_PREFIX + '/' + mapName + '/' + os.path.splitext(sidecar_file)[0]
					commands.append('add_json_partition ' + sidecar_partition.lower() + ' \"'
									+ os.path.join(sidecar_path, sidecar_file) + '\"\n')

			# Shadow partitions replace a STOCK partition, so they keep its own name rather than
			# getting a CustomLevels one -- that is what makes every existing reference resolve to
			# ours. The name lives in the file (Name), since a partition name contains slashes and
			# cannot be carried in a filename.
			shadow_path = os.path.join(input_path, mapName, file_name + '.shadow.d')

			if os.path.isdir(shadow_path):
				for shadow_file in _sorted_dir(shadow_path):
					if not shadow_file.endswith('.json'):
						continue

					shadow_full = os.path.join(shadow_path, shadow_file)

					with open(shadow_full, 'r') as f:
						shadow_name = json.load(f).get('Name', '')

					if not shadow_name:
						continue

					commands.append('add_json_partition ' + shadow_name.lower() + ' \"' + shadow_full + '\"\n')

			commands.append('build\n')

		# build superbundle
		commands.append('build\n\n')
		super_bundle_names.append(sb_name)
		print(sb_name)

	# save commands in commands.txt
	with open(commands_path, "w", newline='\n') as f:
		f.writelines(commands)

	print('Attempting to compile with Rime...')

	argv, rime_dir = rime.command(rime_path)

	# execute commands with rime
	result = subprocess.run(argv + [commands_path], cwd=rime_dir, capture_output=True, text=True)
	output = (result.stdout or '') + (result.stderr or '')

	unexpected = [line for line in output.splitlines() if line.strip() and line.strip() not in RIME_SUCCESS_LINES]
	built = output.count('Superbundle successfully built!')
	bundles_built = output.count('Bundle successfully built and added to superbundle!')

	if result.returncode != 0 or unexpected or built != len(super_bundle_names) or bundles_built != bundle_count:
		print(output)
		raise RuntimeError('Rime failed: exit %d, %d/%d superbundles, %d/%d bundles, %d unexpected line(s), first: %r'
						   % (result.returncode, built, len(super_bundle_names), bundles_built, bundle_count,
							  len(unexpected), unexpected[0] if unexpected else None))

	print('Rime built %d superbundle(s), %d bundle(s)' % (built, bundles_built))

	for sb_name in super_bundle_names:
		toc_path = os.path.join(output_path, *sb_name.split('/')) + '.toc'
		toc.set_deterministic_tag(toc_path, sb_name)

	return super_bundle_names
