-- Run from the generator root with Lua 5.4.
local hooks, events, lines = {}, {}, {}
local function subscribe(_, name, fn) events[name] = fn end
Events = {Subscribe = subscribe}
NetEvents = Events
Hooks = {Install = function(_, name, _, fn) hooks[name] = fn end}
package.loaded['__shared/ProbeShared'] = {LevelKey = function() return 'test' end, TerrainSites = function() return {} end}
local realPrint = print
print = function(line) table.insert(lines, line) end
function ReferenceObjectData(instance) return instance end
dofile('tests/ingame/probe/ext/Server/__init__.lua')
local function start(expect)
	lines = {}
	package.loaded['Expect/test'] = expect
	events['Level:LoadResources']()
end
local function finish()
	events['Level:Loaded']()
	events['Engine:Update'](6, 6)
	events['Level:Destroy']()
	local log = table.concat(lines, '\n')
	assert(log:find('done level=test', 1, true), log)
	return log
end
local function spawn(x, parent)
	hooks['EntityFactory:CreateFromBlueprint'](nil, {instanceGuid='BP'}, {trans={x=x,y=0,z=0}}, nil, parent)
end
local function check(want, positions, found)
	local rows = {}
	for _,x in ipairs(want) do table.insert(rows, {'BP', x, 0, 0}) end
	start({customChild=rows})
	for _,x in ipairs(positions) do spawn(x) end
	local log = finish()
	assert(log:find('category=custom-child expected=' .. #rows .. ' found=' .. found, 1, true), log)
	return log
end
check({0,0}, {0}, 1)
assert(check({0,0}, {0,0}, 2):find('category=custom-child count=0', 1, true))
check({0.1,0}, {0,0.2}, 2) -- first child must give up its first match
assert(check({0}, {0,0}, 1):find('category=custom-child count=1', 1, true))

local function rod(guid, index)
	return {instanceGuid=guid, indexInBlueprint=index, Is=function() return true end,
		blueprintTransform={trans={x=1,y=0,z=0}}, blueprint={instanceGuid='BP'}}
end
local function partition(guid, children)
	events['Partition:Loaded']({guid=guid, primaryInstance={instanceGuid=guid, Is=function() return true end},
		instances=children})
end
local coincident = {custom={{'DIRECT',0,0,0}}, customChild={{'BP',0,0,0}}}
start(coincident)
spawn(0, rod('DIRECT',1))
assert(finish():find('category=custom-child expected=1 found=0',1,true))
start(coincident)
spawn(0, rod('DIRECT',1))
spawn(0, rod('CHILD',2))
local both = finish()
assert(both:find('category=custom-child expected=1 found=1',1,true))
assert(both:find('category=custom-child count=0',1,true))

local expected = {originalGone={{'MEMBER','A'}}, customUnobserved={{'EFFECT','EffectBlueprint','BP',1,0,0}}}
start(expected)
partition('A', {rod('MEMBER',1), rod('EFFECT',2)})
partition('B', {rod('MEMBER',3)})
spawn(0, rod('MEMBER',3))
local log = finish()
assert(log:find('category=original-gone expected=1 found=1',1,true) and not log:find('unattributed'), log)
assert(log:find('category=effect-reference expected=1 found=1',1,true), log)
start(expected)
partition('A', {rod('MEMBER',1)})
partition('B', {rod('MEMBER',3)})
spawn(0, rod('MEMBER',1))
log = finish()
assert(log:find('category=original-gone expected=1 found=0',1,true), log)
assert(log:find('category=effect-reference expected=1 found=0',1,true), log)
realPrint('PASS: placement multiplicity, overlapping tolerances, shared member IDs and per-level effect references')
