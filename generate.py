import argparse
import os
import sys

import ebx_json
import bundles
import mod_generator
import rime

if __name__ == "__main__":
	try:
		# set it up
		parser = argparse.ArgumentParser(
			description='Generate a level loader mod from MapEditor saves')
		parser.add_argument("name", type=str, help="Name of the generated level loader mod, eg. rm-levelloader")
		parser.add_argument("version", type=str, help="Version of the generated level loader mod, eg. 1.0.0")
		parser.add_argument("-i", "--input", type=str, help="Path that contains the input files")
		parser.add_argument("-o", "--output", type=str,
							help="Path where the generated mod should be placed. A mod already there is "
								 "built INTO: its other levels are kept and stay in mod.json")
		parser.add_argument("--rimepath", type=str,
							help="Rime build folder (holding RimeREPL.dll) or a folder holding RimeREPL.exe. "
								 "Default ./rime; `python rime.py build` creates it from the pinned source")
		parser.add_argument("--allow-drops", action="store_true",
							help="Bake what can be baked when a save holds objects or records the level cannot "
								 "contain, or is of a newer save version, instead of failing. They are listed, "
								 "and will be missing in game")

		# get it
		args = parser.parse_args()
		rime_path = args.rimepath or rime.default_path()

		mod_name = args.name
		mod_version = args.version
		in_dir = args.input
		out_dir = args.output

		if in_dir is None:
			in_dir = os.path.join(os.getcwd(), 'in')

		if out_dir is None:
			out_dir = os.path.join(os.getcwd(), 'mods', args.name)
		else:
			out_dir = os.path.join(out_dir, args.name)

		out_dir = os.path.abspath(out_dir)

		# Fail before generating anything if there is no Rime to compile with.
		rime.command(rime_path)

		print("Generating mod {} of version {} in {}".format(mod_name, mod_version, out_dir))

		ebx_json.generate_ebx_json(in_dir, out_dir, args.allow_drops)
		superbundle_names = bundles.generate_bundles(rime_path, out_dir)
		mod_generator.generate_mod(mod_name, mod_version, superbundle_names, out_dir)

		print("You can find your generated mod here {}".format(out_dir))
	except KeyboardInterrupt:
		print('User has exited the program')
	except (ebx_json.UnrepresentableObjects, RuntimeError) as e:
		print('ERROR: %s' % e, file=sys.stderr)
		sys.exit(1)
