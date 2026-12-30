#!/usr/bin/env python3
"""sha256 of every file under a directory, one 'hash  relative/path' line each, sorted by path.

The same list on every OS (forward slashes, byte order of the path, LF), so a Windows and a Linux build
can be compared with diff:  python tests/checksums.py build/mods > sha256.txt
"""
import hashlib
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
files = sorted((p.relative_to(root).as_posix(), p) for p in root.rglob('*') if p.is_file())
sys.stdout.buffer.write(''.join('%s  %s\n' % (hashlib.sha256(p.read_bytes()).hexdigest(), rel)
                                for rel, p in files).encode())
