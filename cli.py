"""The `levelloader-gen` command of an installed LevelLoaderGen.

	levelloader-gen <mod_name> <mod_version> [options]     generate a mod, like generate.py
	levelloader-gen rime build                             build the pinned Rime into ./rime
	levelloader-gen report [options]                       check a build against its saves
	levelloader-gen install <built mod> <Admin/Mods>       merge a build into a server

Every script reads and writes under the current directory, so an installed command and a checkout
behave the same.
"""
import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = ('rime', 'report', 'install')


def main():
	script = 'generate'
	if len(sys.argv) > 1 and sys.argv[1] in SCRIPTS:
		script = sys.argv.pop(1)

	# The scripts import each other by their plain names, as they do in a checkout.
	sys.path.insert(0, HERE)
	runpy.run_path(os.path.join(HERE, script + '.py'), run_name='__main__')


if __name__ == '__main__':
	main()
