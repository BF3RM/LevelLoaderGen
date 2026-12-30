#!/usr/bin/env bash
# Build the same saves twice, in two different directories, and require byte-identical mods.
#
#   tests/reproducible.sh [input dir, default tests/fixtures/in] [rime path, default ./rime]
#
# Two directories rather than one twice, so nothing can leak from one build into the next through a
# leftover intermediate file or an absolute path. Prints the sha256 of every file of the mod on success.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IN="$(cd "${1:-$ROOT/tests/fixtures/in}" && pwd)"
RIME="$(cd "${2:-$ROOT/rime}" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

for run in a b; do
	mkdir -p "$WORK/$run"
	cp -r "$IN" "$WORK/$run/in"
	(cd "$WORK/$run" && python3 "$ROOT/generate.py" -i in -o mods --rimepath "$RIME" repro-levelloader 1.0.0 > gen.log 2>&1) \
		|| { cat "$WORK/$run/gen.log"; echo "build $run failed" >&2; exit 1; }
done

if ! diff -r "$WORK/a/mods" "$WORK/b/mods"; then
	echo "NOT reproducible: the two builds differ (above)" >&2
	exit 1
fi
(cd "$WORK/a/mods" && find . -type f -print0 | sort -z | xargs -0 sha256sum)
echo "reproducible: $(find "$WORK/a/mods" -type f | wc -l) file(s) byte-identical across two builds"
