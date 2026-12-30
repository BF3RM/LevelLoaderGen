# LevelLoaderGen

Generates a level loader mod from MapEditor save files: one superbundle per map, holding everything the
mapper made, plus the Lua that loads it. It runs on Linux and Windows, and two builds of the same saves are
byte-identical.

## Pre-requisites

- [Python](https://www.python.org/downloads/) 3.9 or newer (standard library only)
- git and a [.NET SDK](https://dotnet.microsoft.com/download) matching Rime's `TargetFramework` (currently .NET 10),
  to build Rime

## Install

With [pipx](https://pipx.pypa.io), without a checkout:

```bash
pipx install git+https://github.com/BF3RM/LevelLoaderGen.git
```

This adds one command, `levelloader-gen`. It works in the current directory, like the scripts below:

| Installed | In a checkout |
|---|---|
| `levelloader-gen <mod_name> <mod_version>` | `python generate.py <mod_name> <mod_version>` |
| `levelloader-gen rime build` | `python rime.py build` |
| `levelloader-gen report` | `python report.py` |
| `levelloader-gen install <mod> <Admin/Mods>` | `python install.py <mod> <Admin/Mods>` |

## Rime

The bundles are compiled by [Rime](https://github.com/ModdersLink/Rime), built from source at the commit pinned
in [`RIME_VERSION`](RIME_VERSION):

```bash
python rime.py build          # clones the pinned commit into ./rime/src and builds it (~20 s)
python rime.py pinned         # prints the pinned repository and commit
```

`generate.py` looks for it in `./rime` (`--rimepath` points elsewhere: a Rime build folder holding
`RimeREPL.dll`, or a folder holding a prebuilt `RimeREPL.exe`). Bumping Rime is a one-line change to
`RIME_VERSION`, reviewed like any other.

## Usage

Put MapEditor saves in `in/map_saves` (`.json`; the file names don't matter). To reuse a save for more
gamemodes than its own, add `in/gamemode_map.json`:

```json
{
	"XP1_002/ConquestLarge0": [
		"XP1_002/ConquestSmall0",
		"XP1_002/TeamDeathMatchC0"
	]
}
```

Then:

```bash
python generate.py <mod_name> <mod_version>            # Linux / macOS
bin\levelloader-gen.bat <mod_name> <mod_version>       # Windows
```

The mod is written to `mods/<mod_name>`. Install it with

```bash
python install.py mods/<mod_name> "<Server>/Admin/Mods"
```

which merges it into an existing install and rewrites `mod.json`'s `Superbundles` from the superbundles that
are actually on disk. **Don't `cp -r` a build over an install:** the build's `mod.json` lists only the levels
in this build, so copying it over an install that holds more levels makes the server stop mounting them
(they are still on disk, and nothing says why they are gone).

`generate.py -o <dir>` builds straight into `<dir>/<mod_name>`, with the same merge.

## The map loads, but the objects are not there

A build holds where the objects stand, not the objects themselves. Their blueprints stay in the bundles of
the map they come from, and the level loader does not load those. An object from another map, or from a part
of a campaign map that the level does not load, is left out by the game without an error.

After each load of a custom level the level loader counts these objects and prints a warning, also with the
logger off:

> WARNING: 12 of 340 objects of CustomLevels/MP_001/ConquestLarge0 are not in the map

To fix it, load the bundles the objects come from, on the server and the client, the same way as while the
map was made in MapEditor. [RMBundleLoader](https://github.com/BF3RM/RMBundleLoader) shows how.

## What a build contains, and the report

Every object category a save can hold, and what the build does with it:

| Category | In the build |
|---|---|
| custom object | a ReferenceObjectData with the save's guid, blueprint, transform and variation |
| custom prefab child | nothing of its own: the parent prefab's ReferenceObjectData instantiates it (see below) |
| custom prefab child moved/deleted/disabled | the prefab gets its own blueprint with that change in it; the other instances keep the shared one |
| custom object deleted/disabled | nothing |
| level object moved | the level's original excluded, and a ReferenceObjectData at the new transform |
| level object deleted/disabled | the level's original excluded |
| child of a level prefab, moved/deleted | the same, with the original excluded in the prefab's own partition |
| per-instance EBX override | its own partition; only that instance's ReferenceObjectData points at it |
| blueprint-wide EBX override | its own partition; every ReferenceObjectData this build emits for that blueprint points at it |
| terrain stroke | `Levels/<map>/<map>_<mode>_Terrain.lua`, applied at runtime (see below) |

The generator **refuses** to build a save holding something it cannot express (a changed custom
child whose change is not in its prefab's own blueprint, an unknown variation, more objects than `IndexInBlueprint` can number)
instead of shipping a level that silently differs from what the mapper saw. `--allow-drops` builds the rest
and lists what was left out.

The same goes for everything else a save can hold. These are named with their counts, refused by the
generator and counted as dropped by the report:

- an object's field edit (`overrides`) without a cloned blueprint in the save's `ebx` section, which is how
  MapEditor's save version 0.3.0 stores them;
- the sections `gameplayEdits`, `blueprintRecords`, `dependencies`, `levelConnections`, `vehicleParts`,
  `shaders`, `weaponModels`, `weaponMotions`, `map` and `projectObjects`, and any section the generator has
  never heard of;
- entries of `blueprintLayer` and `assets` whose built blueprint is missing from the `ebx` section;
- terrain strokes that are not height edits (paint, color, material, heightmap), and flatten strokes with a
  target height, which the runtime cannot read.

A save whose version is newer than `NEWEST_KNOWN_SAVE_VERSION` in `save_model.py` is refused too. When
MapEditor's save format moves on, list its new sections there and raise that version. `--allow-drops` builds
these saves as well, but the report still fails on them.

`report.py` checks a build against its saves independently of the generator and prints a table per map and
category, exiting non-zero on any drop:

```bash
python report.py -i in -m mods/<mod_name> --intermediate intermediate [--json report.json]
```

### Custom prefab children

MapEditor saves every child of every custom prefab (origin `CustomChild`), edited or not, because its
`IsUserModified` is true for all of them. They are **not** lost content: the parent prefab's blueprint
instantiates them, which is why the build emits nothing for them. A child whose parent was deleted (an orphan)
or whose prefab was deleted or disabled is left out, as in MapEditor itself.

A child that was moved, disabled or deleted differs from the shared blueprint. MapEditor saves such a prefab with
a blueprint of its own (an `ebx` entry, see below) in which the ReferenceObjectData of that child has the new
place or is excluded. Its `$parts` says which ReferenceObjectData is which child. Only that instance changes. The
generator compares every changed child with its ReferenceObjectData and refuses the save when the change is not in
there: a save from an older MapEditor, or a prefab that also has a blueprint-wide edit, which its own blueprint
does not have. For saves that don't say what was changed it checks that each child sits where its prefab puts it
(its local transform is the same in every instance of that prefab).

A child whose fields or variation were changed is an object of its own in the save, which names the child it
came from. That one is excluded in its prefab's own blueprint too. In a save without one it is excluded in the
shared prefab, and the same child of the other placed instances is built on its own. Instances of that prefab
that the level itself places are not in the save and lose the child then, see below.

### Children of level prefabs

A level object that lives inside one of the level's prefabs is excluded in that prefab's partition. That
partition is shared by every instance of the prefab, so the exclusion applies to all of them, exactly as
MapEditor's own load-time injection does. Moving one lamp of a prefab that the level places three times
moves that lamp and removes the other two.

## Per-instance EBX overrides

A save may carry an `ebx` section alongside `header` and `data`:

```json
{
  "header": { ... },
  "data":   [ ... ],
  "ebx":    [ { "objectGuid": "<editor guid>", "name": "...", "partition": { ...serialized EBX... } } ]
}
```

Each entry is the *cloned blueprint* of one instance whose EBX fields were edited in MapEditor. Editing a
field clones that instance's blueprint so the change isolates to it, and the clone only exists at runtime,
so it travels inside the save or it is lost and the baked level silently falls back to the stock blueprint.

The generator emits each one as its own partition next to the level partition (its guid derived from the
object's guid, so rebuilds are stable) and repoints **only that instance's** ReferenceObjectData at it.
Sibling instances of the same prefab keep resolving the stock blueprint.

An entry with an empty `objectGuid` is a blueprint-wide override (*Apply to Blueprint*). It is emitted as a
partition of its own, and every ReferenceObjectData this build emits for that blueprint is repointed at it.
Level objects the mapper never touched keep the stock blueprint: a later-loaded bundle does not override a
stock partition (tried and disproven in game), and the generator does not emit those objects.

## Terrain edits

MapEditor's terrain strokes (`terrainEdits` in a save) are not EBX. VU changes terrain heights only through
its `TerrainEditing` library (VEXT build 20939+), at runtime, in each process. The generator writes the
strokes, in MapEditor's own format (`dabs = "x,z,radius,delta;..."`), next to the level's other Lua data,
and the mod applies them in `Level:LoadResources`, on the server and every client
([`LevelLoader/ext/Shared/Terrain.lua`](LevelLoader/ext/Shared/Terrain.lua)).

**The engine applies terrain edits only on the first level a game process loads.** After that, the calls
succeed and change nothing. So:

- a server has a map's terrain edits only when that map is the first one it loads after starting;
  **restart the server on a map whose terrain was edited**;
- a client has them only on the first level it loads after launching the game;
- the mod reverts every edit when the level is destroyed, so one map's terrain never carries onto the next,
  and the server tells each client whether its terrain is edited: a client that applied edits the server
  could not apply takes them back out (otherwise the server would correct it all round). The opposite case
  (server edited, client not) cannot be fixed from a mod and is logged.

## Reproducible builds

Two builds of the same saves are byte-identical: every guid the generator invents is derived (uuid5) from the
bundle name and role, inputs are read in sorted order, and the one random value Rime writes (a superbundle
toc's `tag`, `Guid.NewGuid()` with no build option) is replaced by one derived from the superbundle name
([`toc.py`](toc.py)). Check it with

```bash
tests/reproducible.sh [input dir] [rime path]
```

## Tests

```bash
python -m unittest discover -s tests       # offline: classification, overrides, guids, toc tag
lua5.4 tests/test_terrain.lua              # the terrain runtime against stubs
lua5.4 tests/test_missing_content.lua      # the missing blueprint warning against stubs
tests/reproducible.sh                      # two builds, byte-identical (needs Rime)
```

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) builds Rime from the pinned source and runs all
of it on Linux, plus a generate on Windows, from the synthetic saves in `tests/fixtures` (invented guids,
no game data; `tests/fixtures/make_fixture.py` writes them).

[`tests/ingame`](tests/ingame) checks a build in the engine: `make_testcase.py` turns saves into generator
input plus `LevelLoaderProbe`, a test-only mod that records every blueprint the engine instantiates while
the level loads and compares it with the save (custom objects and children by position, excluded originals,
override values, terrain heights on the server and the client). Its `devenv/check` follows the
[vu-devenv](https://github.com/BF3RM/vu-devenv) mod contract. Levels built from other maps' content (RM's)
also need those maps' bundles loaded, e.g. with [RMBundles](https://github.com/BF3RM/RMBundles).
