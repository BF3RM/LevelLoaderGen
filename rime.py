"""Find or build the Rime REPL that compiles the level partitions.

Rime is built from source at the commit pinned in RIME_VERSION, on Linux, macOS or Windows alike.
That replaces a RimeREPL.exe zip from a personal file host (2023): a binary nobody could rebuild,
that only ran on Windows, and that differed from every Rime anyone could read the source of.

	python rime.py build              clone + build into ./rime (needs git and a .NET SDK)
	python generate.py ... --rimepath <dir>

<dir> may be a Rime build output folder (bin/Release, holding RimeREPL.dll) or a folder holding a
RimeREPL.exe -- the latter still works, so an existing Windows setup keeps working unchanged.
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION_FILE = os.path.join(HERE, 'RIME_VERSION')


def pinned():
	"""(repository url, commit) from RIME_VERSION."""
	values = {}
	with open(VERSION_FILE, 'r') as f:
		for line in f:
			line = line.strip()
			if line and not line.startswith('#') and '=' in line:
				key, value = line.split('=', 1)
				values[key.strip()] = value.strip()
	return values['repository'], values['commit']


def default_path():
	return os.path.join(os.getcwd(), 'rime')


def _dotnet():
	root = os.environ.get('DOTNET_ROOT')
	if root:
		candidate = os.path.join(root, 'dotnet.exe' if os.name == 'nt' else 'dotnet')
		if os.path.exists(candidate):
			return candidate
	found = shutil.which('dotnet')
	if found:
		return found
	home = os.path.join(os.path.expanduser('~'), '.dotnet', 'dotnet')
	if os.path.exists(home):
		return home
	return None


def command(rime_path: str):
	"""The argv prefix that runs RimeREPL from rime_path, or raise with what is missing."""
	rime_path = os.path.abspath(rime_path)

	for candidate in (rime_path, os.path.join(rime_path, 'bin', 'Release'), os.path.join(rime_path, 'src', 'bin', 'Release')):
		dll = os.path.join(candidate, 'RimeREPL.dll')
		if os.path.exists(dll):
			dotnet = _dotnet()
			if dotnet is None:
				raise RuntimeError('found %s but no dotnet to run it (install a .NET SDK or set DOTNET_ROOT)' % dll)
			return [dotnet, dll], candidate

	exe = os.path.join(rime_path, 'RimeREPL.exe')
	if os.path.exists(exe):
		return [exe], rime_path

	raise RuntimeError('no RimeREPL.dll or RimeREPL.exe under %s -- run `python %s build` first'
					   % (rime_path, os.path.relpath(__file__)))


def build(target: str = None):
	"""Clone Rime at the pinned commit into <target>/src and build the REPL. Idempotent."""
	repository, commit = pinned()
	target = os.path.abspath(target or default_path())
	src = os.path.join(target, 'src')

	dotnet = _dotnet()
	if dotnet is None:
		raise RuntimeError('building Rime needs a .NET SDK (see the TargetFramework in %s)'
						   % 'Utils/RimeREPL/RimeREPL.csproj')

	if not os.path.isdir(os.path.join(src, '.git')):
		os.makedirs(target, exist_ok=True)
		subprocess.run(['git', 'init', '-q', src], check=True)
		subprocess.run(['git', '-C', src, 'remote', 'add', 'origin', repository], check=True)

	head = subprocess.run(['git', '-C', src, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
	if head != commit:
		# Fetch exactly the pinned commit: no branch name is trusted to still point at it.
		subprocess.run(['git', '-C', src, 'fetch', '-q', '--depth', '1', 'origin', commit], check=True)
		subprocess.run(['git', '-C', src, 'checkout', '-q', '--detach', commit], check=True)

	# The engine assemblies (RimeLib.*.Frostbite2_0) are loaded at runtime, not linked, and the
	# REPL project builds them as project references with ReferenceOutputAssembly=false, so this
	# one build produces everything the REPL loads.
	subprocess.run([dotnet, 'build', os.path.join(src, 'Utils', 'RimeREPL', 'RimeREPL.csproj'),
					'-c', 'Release', '-nologo', '-v', 'q'], check=True)

	argv, where = command(target)
	print('Rime %s built: %s' % (commit[:12], where))
	return where


if __name__ == '__main__':
	if len(sys.argv) >= 2 and sys.argv[1] == 'build':
		build(sys.argv[2] if len(sys.argv) > 2 else None)
	elif len(sys.argv) >= 2 and sys.argv[1] == 'pinned':
		print('%s %s' % pinned())
	else:
		print(__doc__)
		sys.exit(2)
