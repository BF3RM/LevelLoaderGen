-- Where the loader nests the custom level, against stubs of the VEXT globals it uses:
-- lua5.4 tests/test_nesting.lua (run from the repo root)
--
-- Levels/SubWorldParents.lua names a game-mode sub-world per level and mode: the custom level's
-- SubWorldReferenceObjectData goes into that sub-world (when the LevelData references it) and not into the
-- LevelData; without an entry, or when the LevelData does not reference it, into the LevelData as before.
local failures = 0
local function check(cond, what)
	if not cond then
		failures = failures + 1
		io.stderr:write('FAIL ' .. what .. '\n')
	end
end

-- ---- stubs -------------------------------------------------------------------------------------
local function list(items)
	local l = { items = items or {} }
	function l:add(v) table.insert(self.items, v) end
	l.__index = function(t, k) return t.items[k] end
	return setmetatable(l, { __index = function(t, k) return rawget(t, 'items')[k] end, __len = function(t) return #t.items end })
end
local function ipairs_list(l) return ipairs(l.items or l) end

local subscriptions, handlers = {}, {}
Events = { Subscribe = function(_, name, fn) subscriptions[name] = subscriptions[name] or {}; table.insert(subscriptions[name], fn) end }
Hooks = { Install = function() end }
NetEvents = { SendTo = function() end, Broadcast = function() end, Subscribe = function() end }
TerrainEditing = { ApplyHeightEdit = function() return 1 end, RevertAll = function() end }
StreamRealm = { StreamRealm_Both = 0 }
json = { decode = function(s)
	local t = {}
	for k, v in s:gmatch('"([^"]+)"%s*:%s*"([^"]+)"') do t[k] = v end
	return t
end }
Guid = function(s) return s end
LinearTransform = function() return {} end
LinkConnection = function() return {} end
RegistryContainer = function(r) return r end
ResourceManager = {
	MountSuperBundle = function() end,
	RegisterInstanceLoadHandlerOnce = function() end,
	RegisterInstanceLoadHandler = function() end,
}

local function object(fields)
	fields.typeInfo = { name = fields.kind or 'GameObjectData' }
	fields.Is = function(self, t) return self.kind == t end
	return fields
end
SubWorldReferenceObjectData = function(x) if type(x) == 'table' then return x end return object({ kind = 'SubWorldReferenceObjectData' }) end
GameObjectData = function(x) return x end
_G['GameObjectData'] = GameObjectData
local function world(name, objects)
	local partition = { name = name, instances = {} }
	function partition:AddInstance(i) table.insert(self.instances, i) end
	local w = { partition = partition, objects = list(objects), linkConnections = list(), registryContainer = nil }
	function w:MakeWritable() end
	partition.primaryInstance = w
	return w
end
LevelData = function(x) return x end
SubWorldData = function(x) return x end

local level, mode = 'Levels/XP5_002/XP5_002', 'ConquestLarge0'
SharedUtils = { GetLevelName = function() return level end, GetCurrentGameMode = function() return mode end, IsServerModule = function() return true end }

-- the mod's own require: __shared/X is LevelLoader/ext/Shared/X.lua; Levels/* from the table below
local files = {}
table.insert(package.searchers, 2, function(name)
	local rel = name:match('^__shared/(.*)$')
	if not rel then return nil end
	if files[rel] ~= nil then return function() return files[rel] end end
	local path = 'LevelLoader/ext/Shared/' .. rel:gsub('%.lua$', '') .. '.lua'
	local f = io.open(path)
	if not f then return '\n\tno ' .. path end
	f:close()
	return assert(loadfile(path)), path
end)
local real_ipairs = ipairs
ipairs = function(t) if type(t) == 'table' and rawget(t, 'items') then return real_ipairs(t.items) end return real_ipairs(t) end
local printed = {}
print = function(s) printed[#printed + 1] = tostring(s) end
dofile('LevelLoader/ext/Shared/__init__.lua')

local function fire(name, ...) for _, fn in real_ipairs(subscriptions[name] or {}) do fn(...) end end

local function swrod(bundle) return object({ kind = 'SubWorldReferenceObjectData', bundleName = bundle }) end
local function custom(w)
	for _, o in real_ipairs(w.objects.items) do
		if o.bundleName and o.bundleName:sub(1, 13) == 'CustomLevels/' then return o.bundleName end
	end
end

local function load_level(parents)
	files['Levels/SubWorldParents'] = parents
	package.loaded['__shared/Levels/SubWorldParents'] = nil
	fire('Level:LoadResources', level, mode, true)
	local cq, cql = swrod('Levels/XP5_002/Conquest'), swrod('Levels/XP5_002/CQL')
	local levelData = world('levels/xp5_002/xp5_002', { cq, cql })
	local cqlData = world('levels/xp5_002/cql', {})
	local cqData = world('levels/xp5_002/conquest', {})
	fire('Partition:Loaded', levelData.partition)
	fire('Partition:Loaded', cqData.partition)
	fire('Partition:Loaded', cqlData.partition)
	fire('Level:Loaded')
	local result = { level = custom(levelData), cq = custom(cqData), cql = custom(cqlData) }
	fire('Level:Destroy')
	return result
end

-- a ROD map file, so the loader treats the level as one of its own
files['Levels/XP5_002/XP5_002_ConquestLarge0'] = '{}'

local r = load_level('{ "xp5_002/conquestlarge0": "levels/xp5_002/cql" }')
check(r.cql == 'CustomLevels/XP5_002/ConquestLarge0', 'nested under the named game-mode sub-world (got ' .. tostring(r.cql) .. ')')
check(r.level == nil and r.cq == nil, 'and nowhere else')

r = load_level(nil)
check(r.level == 'CustomLevels/XP5_002/ConquestLarge0' and r.cql == nil, 'no table: in the LevelData, as before')

r = load_level('{ "xp5_002/rushlarge0": "levels/xp5_002/rush" }')
check(r.level ~= nil and r.cql == nil, 'no entry for this mode: in the LevelData')

local before = #printed
r = load_level('{ "xp5_002/conquestlarge0": "levels/xp5_002/tdm" }')
check(r.level ~= nil and r.cql == nil, 'a sub-world the level does not reference: in the LevelData')
local warned = false
for i = before + 1, #printed do warned = warned or printed[i]:find('references no sub%-world') ~= nil end
check(warned, 'with a warning')

if failures > 0 then
	os.exit(1)
end
io.write('test_nesting: all passed\n')
