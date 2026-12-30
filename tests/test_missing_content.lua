-- MissingContent.lua against stubs of the VEXT globals it uses: lua5.4 tests/test_missing_content.lua (from the repo root)
local containers = {}
ResourceManager = { SearchForDataContainer = function(_, name) return containers[name] end }
local function cast(p_Instance) assert(p_Instance ~= nil, 'cast of nil'); return p_Instance end
SubWorldData, WorldPartData, ReferenceObjectData = cast, cast, cast

package.path = 'LevelLoader/ext/Shared/?.lua;' .. package.path
local MissingContent = require 'MissingContent'
local failures = 0
local function check(cond, what)
	if not cond then
		failures = failures + 1
		io.stderr:write('FAIL ' .. what .. '\n')
	end
end

local function level(...)
	return { objects = { { blueprint = { objects = { ... } } } } }
end

local loaded = { blueprint = { isLazyLoaded = false } }
local lazy = { blueprint = { isLazyLoaded = true } }
local none = {}
local name = 'CustomLevels/SP_Valley/ConquestLarge0'

containers[name] = level(loaded, loaded)
check(MissingContent.Check(name) == nil, 'everything loaded: silent')

containers[name] = level()
check(MissingContent.Check(name) == nil, 'a level without objects: silent')

containers[name] = level(loaded, lazy, none)
local warning = MissingContent.Check(name)
check(warning and warning:find('2 of 3 objects of ' .. name, 1, true), 'counts unresolved and absent blueprints')

containers[name] = nil
warning = MissingContent.Check(name)
check(warning and warning:find('did not load', 1, true), 'the custom level itself is not there')

io.write(failures == 0 and 'missing content: ok\n' or ('missing content: ' .. failures .. ' failure(s)\n'))
os.exit(failures == 0 and 0 or 1)
