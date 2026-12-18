-- Terrain.lua against stubs of the VEXT globals it uses: lua5.4 tests/test_terrain.lua (run from the repo root)
local applied, reverts, subscriptions = {}, 0, {}
SharedUtils = { IsServerModule = function() return true end }
Events = { Subscribe = function(_, name, fn) subscriptions[name] = fn end }
NetEvents = { SendTo = function() end, Broadcast = function() end, Subscribe = function() end }
TerrainEditing = {
	ApplyHeightEdit = function(_, x, z, r, d) applied[#applied + 1] = { x, z, r, d }; return #applied end,
	RevertAll = function() reverts = reverts + 1 end,
}
local printed = {}
print = function(s) printed[#printed + 1] = s end

package.path = 'LevelLoader/ext/Shared/?.lua;' .. package.path
local Terrain = require 'Terrain'
local failures = 0
local function check(cond, what)
	if not cond then
		failures = failures + 1
		io.stderr:write('FAIL ' .. what .. '\n')
	end
end

local dabs = Terrain.DecodeDabs('10,10,8,2;-40.5,7.25,12,-1.5;1e1,2,3,4')
check(dabs and #dabs == 3 and dabs[2][1] == -40.5 and dabs[2][4] == -1.5 and dabs[3][1] == 10, 'decode')
check(Terrain.DecodeDabs('1,2,3') == nil, 'too few numbers refused')
check(Terrain.DecodeDabs('1,2,0,4') == nil, 'zero radius refused')
check(Terrain.DecodeDabs('') == nil, 'empty refused')
check(Terrain.DecodeDabs(nil) == nil, 'nil refused')

local strokes = { { id = 's1', dabs = '10,10,8,2;12,10,8,2' }, { id = 'bad', dabs = 'x' }, { id = 's2', dabs = '0,0,5,1' } }
Terrain.OnLoadResources(strokes, 'MP_001 ConquestLarge0')
check(#applied == 3, 'first level applies every good dab (got ' .. #applied .. ')')
local live, count, loads = Terrain.State()
check(live and count == 3 and loads == 1, 'state after first level')

Terrain.OnLevelDestroy()
check(reverts == 0, 'no engine call at level destroy (a RevertAll there kills the next level load)')

Terrain.OnLoadResources(strokes, 'MP_001 ConquestLarge0')
check(#applied == 3, 'second level applies nothing (engine limit)')
live = Terrain.State()
check(not live, 'second level not live')
local warned = false
for _, line in ipairs(printed) do
	if line:find('NOT applied') and line:find('first level') then warned = true end
end
check(warned, 'second level warns')

Terrain.OnLevelDestroy()
check(reverts == 0, 'still no engine call at the second destroy')

-- client: the server's word comes on Player:Authenticated, before the client has loaded the level
package.loaded['Terrain'] = nil
SharedUtils = { IsServerModule = function() return false end }
local netSubs = {}
NetEvents = { Subscribe = function(_, name, fn) netSubs[name] = fn end }
subscriptions, printed, applied = {}, {}, {}
local Client = require 'Terrain'
local function warnings()
	local n = 0
	for _, line in ipairs(printed) do
		if line:find('WARNING') then n = n + 1 end
	end
	return n
end
netSubs['LevelLoader:TerrainLive'](true)                   -- before the client's own load
check(warnings() == 0, 'client: no verdict before its own level has loaded')
Client.OnLoadResources({ strokes[1] }, 'MP_001 ConquestLarge0')
subscriptions['Level:Loaded']()
check(select(1, Client.State()) and warnings() == 0, 'client: applied like the server, no warning')
subscriptions['Level:Destroy']()
Client.OnLevelDestroy()                                    -- __init__.lua does this on Level:Destroy
netSubs['LevelLoader:TerrainLive'](false)
subscriptions['Level:Loaded']()
check(warnings() == 0, 'client: nothing live on either side: no warning')
netSubs['LevelLoader:TerrainLive'](true)
check(warnings() == 1, 'client: server live, client not, after the load: warned once')

io.write(failures == 0 and 'terrain: ok\n' or ('terrain: ' .. failures .. ' failure(s)\n'))
os.exit(failures == 0 and 0 or 1)
