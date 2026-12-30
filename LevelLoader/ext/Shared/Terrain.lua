---Terrain height edits made in MapEditor's terrain mode, applied while the level loads.
---
---They are not EBX. VU changes terrain heights only through its TerrainEditing library
---(VEXT build 20939+), at runtime, in each process separately, so the generator ships the strokes as
---data (Levels/<map>/<map>_<gamemode>_Terrain.lua) and this applies them, on the server and on every
---client, in Level:LoadResources: before the level loads, so the level comes up with them.
---
---The stroke format is MapEditor's (ext/Shared/Modules/TerrainEdits.lua): {id, op, dabs}, where dabs
---is "x,z,radius,delta;x,z,radius,delta;..." in metres. A dab is one circular raise/lower with a
---smoothstep falloff; dabs are additive, so the order they are applied in does not change the result.
---
---THE ENGINE LIMIT. TerrainEditing changes the terrain only on the FIRST level a game process loads
---(measured in MapEditor, docs/terrain-editing.md): after any later level load (round restart, map
---change) ApplyHeightEdit/RevertAll still return ids and true and change nothing. And edits that still
---exist when that first level is destroyed are re-applied by the engine to the NEXT level and frozen
---there, whatever map it is. So:
---
---  * a server shows a level's terrain edits only when that level is the first one it loads after
---    starting, and a client only when it is the first level it loads after launching;
---  * nothing is reverted in Level:Destroy. RevertAll there makes the dying level's heightfield write
---    its saved tile baselines back while the level is being torn down: the client (and sometimes the
---    server) then died ~5-17 s into the NEXT map's load (read fault in lua.dll as VU unloads the
---    mods), on every map change away from a level with strokes. Bisected on XP1_002 -> XP1_001 under
---    RealityMod: no strokes, or strokes without that revert, survive; strokes with it die. Measured
---    the same way, the edit did not reappear on the next map (XP1_001 at the stroke's spot: no raise);
---  * the server tells each client whether its own terrain is edited, and a client whose edits took
---    while the server's did not reverts them: a player standing on ground the server does not have
---    would be corrected (rubber-banded) by the server all round. The opposite case (server edited,
---    client not, because the client had already loaded a level before joining) cannot be fixed from
---    here and is logged.
---
---Restart the server on the map whose terrain was edited to have it in effect.
local Terrain = {}

local NET_SERVER_LIVE = 'LevelLoader:TerrainLive'

local m_LevelLoads = 0       -- levels this process has started loading (the engine limit above)
local m_Applied = {}         -- engine ids of the dabs applied for the current level
local m_Live = false         -- did this process apply edits that the engine will honour
local m_Strokes = 0

local function Log(p_Message, p_IsWarning)
	print((p_IsWarning and 'WARNING: ' or '') .. '[Terrain] ' .. p_Message)
end

---@param p_Text string
---@return table[]|nil dabs, string|nil error
function Terrain.DecodeDabs(p_Text)
	if type(p_Text) ~= 'string' then
		return nil, 'dabs is not a string'
	end

	local s_Dabs = {}

	for l_Dab in string.gmatch(p_Text, "[^;]+") do
		local x, z, r, d = string.match(l_Dab, "^%s*([-%d%.eE]+),([-%d%.eE]+),([-%d%.eE]+),([-%d%.eE]+)%s*$")
		x, z, r, d = tonumber(x), tonumber(z), tonumber(r), tonumber(d)

		if x == nil or z == nil or r == nil or d == nil or r <= 0 then
			return nil, 'bad dab "' .. tostring(l_Dab) .. '"'
		end

		s_Dabs[#s_Dabs + 1] = { x, z, r, d }
	end

	if #s_Dabs == 0 then
		return nil, 'stroke has no dabs'
	end

	return s_Dabs
end

local function Available()
	return TerrainEditing ~= nil and TerrainEditing.ApplyHeightEdit ~= nil
end

local function RevertApplied()
	if #m_Applied == 0 or not Available() then
		m_Applied = {}
		return
	end

	-- RevertAll rather than id by id: nothing else in this mod edits terrain, and RevertAll is the call
	-- measured to work inside the first level's Level:Destroy.
	pcall(function() TerrainEditing:RevertAll() end)
	m_Applied = {}
end

---@param p_Strokes table[]|nil decoded Levels/<map>/<map>_<mode>_Terrain.lua
---@param p_LevelLabel string for the log
function Terrain.OnLoadResources(p_Strokes, p_LevelLabel)
	m_LevelLoads = m_LevelLoads + 1
	m_Live = false
	m_Strokes = p_Strokes and #p_Strokes or 0

	if m_Strokes == 0 then
		return
	end

	if not Available() then
		Log(p_LevelLabel .. ': ' .. m_Strokes .. ' terrain stroke(s) NOT applied: this VU build has no TerrainEditing', true)
		return
	end

	if m_LevelLoads > 1 then
		Log(p_LevelLabel .. ': ' .. m_Strokes .. ' terrain stroke(s) NOT applied: VU applies terrain edits on the ' ..
			'first level a process loads only, and this is level ' .. m_LevelLoads .. '. Restart the server on this map.', true)
		return
	end

	local s_Dabs, s_Failed = 0, 0

	for l_Index, l_Stroke in ipairs(p_Strokes) do
		local s_Decoded, s_Error = Terrain.DecodeDabs(l_Stroke.dabs)

		if s_Decoded == nil then
			Log('stroke ' .. tostring(l_Stroke.id or l_Index) .. ' skipped: ' .. tostring(s_Error), true)
			s_Failed = s_Failed + 1
		else
			for _, l_Dab in ipairs(s_Decoded) do
				local s_Id = TerrainEditing:ApplyHeightEdit(l_Dab[1], l_Dab[2], l_Dab[3], l_Dab[4])

				if s_Id == nil or s_Id < 0 then
					s_Failed = s_Failed + 1
				else
					m_Applied[#m_Applied + 1] = s_Id
					s_Dabs = s_Dabs + 1
				end
			end
		end
	end

	m_Live = s_Dabs > 0
	Log(string.format('%s: applied %d stroke(s), %d dab(s), %d failed', p_LevelLabel, m_Strokes, s_Dabs, s_Failed),
		s_Failed > 0)
end

function Terrain.OnLevelDestroy()
	-- No engine call here: see the header (a RevertAll during Level:Destroy kills the next level's load).
	m_Applied = {}
	m_Live = false
	m_Strokes = 0
end

---@return boolean live, integer strokes, integer levelLoads
function Terrain.State()
	return m_Live, m_Strokes, m_LevelLoads
end

if SharedUtils:IsServerModule() then
	local function Tell(p_Player)
		if m_Strokes > 0 then
			NetEvents:SendTo(NET_SERVER_LIVE, p_Player, m_Live)
		end
	end

	Events:Subscribe('Player:Authenticated', function(p_Player) Tell(p_Player) end)
	Events:Subscribe('Level:Loaded', function()
		if m_Strokes > 0 then
			NetEvents:Broadcast(NET_SERVER_LIVE, m_Live)
		end
	end)
else
	-- The server's word arrives on Player:Authenticated, BEFORE this client has loaded the level and
	-- applied anything, so it is judged only once this client's own level has loaded.
	local m_ServerLive = nil
	local m_Loaded = false

	local function Judge()
		if not m_Loaded or m_ServerLive == nil or m_ServerLive == m_Live then
			return
		end

		if not m_ServerLive then
			RevertApplied()
			m_Live = false
			Log('the server could not apply this level\'s terrain edits (it is not on its first level), ' ..
				'so they were taken back out here too', true)
		else
			Log('the server has this level\'s terrain edits but this client could not apply them (it is not on ' ..
				'its first level since launch): the ground here differs from the server\'s. Restart the game.', true)
		end
	end

	NetEvents:Subscribe(NET_SERVER_LIVE, function(p_ServerLive)
		m_ServerLive = p_ServerLive
		Judge()
	end)

	Events:Subscribe('Level:Loaded', function()
		m_Loaded = true
		Judge()
	end)

	Events:Subscribe('Level:Destroy', function()
		m_Loaded = false
		m_ServerLive = nil
	end)
end

return Terrain
