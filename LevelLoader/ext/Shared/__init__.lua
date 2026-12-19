---@class CustomLevelLoaderConfig
---@field LOGGER_ENABLED boolean
---@field CLIENT_TIMEOUT number
Config = require "__shared/Config"
local Terrain = require "__shared/Terrain"

BUNDLE_PREFIX = 'CustomLevels'

local print = function(p_Message, p_IsWarning)
	if Config.LOGGER_ENABLED or p_IsWarning then
		if p_IsWarning then
			p_Message = 'WARNING: ' .. p_Message
		end

		print(p_Message)
	end
end

-- Where the custom level is nested decides what it can see, so every nesting decision reaches the log,
-- whatever LOGGER_ENABLED says.
local function report(p_Message)
	_G.print('[LevelLoader] nest: ' .. p_Message)
end

---@type table?
local m_LevelRODMap = {}
-- The sub-worlds (partition names, lower case) from the LevelData down to the one the custom level's sub-world
-- is nested under in the level loading now, each referencing the next, or nil: nested in the LevelData itself.
---@type string[]|nil
local m_Chain = nil
-- How far down m_Chain the loaded sub-worlds have been found to reference each other.
local m_Reached = 0
local m_Patched = false

---Finds and returns the bundle name associated with the level and gamemode (@p_Path) loaded in the 
---case that there is a gamemode map file, and in case the map file does not exist or the path does 
---not have an entry it returns @p_Path
---@param p_Path string
---@return string
local function GetBundlePath(p_Path)
	local _, s_BundlesMapJson = pcall(require, '__shared/Levels/BundlesMap.lua')
	
	if not s_BundlesMapJson then
		return p_Path
	end

	local s_BundlesMap = json.decode(s_BundlesMapJson)

	-- Replace spaces in case of custom gamemodes with spaces in their names
	p_Path = p_Path:gsub(' ', '_')
	
	
	if s_BundlesMap and s_BundlesMap[p_Path] then
		print('Found custom bundle ' .. s_BundlesMap[p_Path] .. ' for gamemode ' .. p_Path .. ' in bundle map file')
		return s_BundlesMap[p_Path]
	end

	return p_Path
end

---@param p_LevelName string
---@param p_GameModeName string
---@return table|nil
local function GetLevelRODMap(p_LevelName, p_GameModeName)
	p_LevelName = p_LevelName:gsub(".*/", "")
	
	local s_FileName = GetBundlePath(p_LevelName .. '/' .. p_GameModeName)

	-- File name uses _ instead of /
	s_FileName = s_FileName:gsub('/', '_')

	local s_Path = '__shared/Levels/' .. p_LevelName .. '/' .. s_FileName

	local s_Ok, s_LevelRODMapJson = pcall(require, s_Path)
	s_LevelRODMapJson = s_Ok and s_LevelRODMapJson or nil

	if not s_LevelRODMapJson then
		print('Couldn\'t find ROD map file in path ' .. s_Path)
		return nil
	end

	local s_LevelRODMap = json.decode(s_LevelRODMapJson)

	if not s_LevelRODMap then
		error('Couldn\'t decode json ROD map')
		return nil
	end

	print("ROD map file found for Level: " .. p_LevelName .. " - GameMode: " .. p_GameModeName)

	return s_LevelRODMap
end

---Terrain strokes for the level and gamemode, or nil when the save had none
---@param p_LevelName string
---@param p_GameModeName string
---@return table|nil
local function GetLevelTerrainStrokes(p_LevelName, p_GameModeName)
	p_LevelName = p_LevelName:gsub(".*/", "")

	local s_FileName = GetBundlePath(p_LevelName .. '/' .. p_GameModeName):gsub('/', '_')
	local s_Ok, s_Json = pcall(require, '__shared/Levels/' .. p_LevelName .. '/' .. s_FileName .. '_Terrain')

	if not s_Ok or not s_Json then
		return nil
	end

	local s_Strokes = json.decode(s_Json)

	if type(s_Strokes) ~= 'table' then
		print('Could not decode the terrain strokes of ' .. s_FileName, true)
		return nil
	end

	return s_Strokes
end

---The sub-worlds the custom level of @p_LevelName / @p_GameModeName is nested under, from the optional
---Levels/SubWorldParents.lua (json: "<level>/<gamemode>" -> the sub-worlds' partition names from the LevelData
---down, each referencing the next; a single name for a sub-world the LevelData references itself), or nil. Only
---the first is used: the custom level goes no deeper than the sub-world the LevelData references.
---
---A sub-world loads into a compartment of its own, a child of the compartment of the sub-world that references
---it, and resolves references only up that chain. Nested under the LevelData, the custom level sees the level's
---main bundle; nested under a game-mode sub-world, it sees that game-mode bundle and every sub-world above it,
---so what the save places from them resolves without a copy. Only the save's own game mode can name a chain: a
---mode the gamemode map serves the save in may not load those bundles.
---@param p_LevelName string
---@param p_GameModeName string
---@return string[]|nil
local function GetSubWorldChain(p_LevelName, p_GameModeName)
	local s_Ok, s_Json = pcall(require, '__shared/Levels/SubWorldParents')

	if not s_Ok or type(s_Json) ~= 'string' then
		return nil
	end

	local s_Parents = json.decode(s_Json)
	local s_Key = (p_LevelName:gsub(".*/", "") .. '/' .. p_GameModeName):gsub(' ', '_'):lower()
	local s_Entry = type(s_Parents) == 'table' and s_Parents[s_Key] or nil

	if type(s_Entry) == 'string' then
		s_Entry = { s_Entry }
	end

	if type(s_Entry) ~= 'table' or #s_Entry == 0 then
		return nil
	end

	-- Only the game-mode sub-world the LevelData references itself: a custom level nested a level deeper (XP3_Shield
	-- CONQUEST > ConquestLarge0, XP5_002 Conquest > CQL) loads on the server, but a client dies creating the first
	-- networked reference object as it joins. Nested one level, as the game nests its own sub-worlds, clients load.
	if #s_Entry > 1 then
		report('chain ' .. table.concat(s_Entry, ' > ') .. ' is deeper than the game-mode sub-world the level references;'
			.. ' nesting in ' .. tostring(s_Entry[1]):lower() .. ' (a client cannot join a deeper nesting)')
	end

	return { tostring(s_Entry[1]):lower() }
end

Hooks:Install('ResourceManager:LoadBundles', 100, function(p_Hook, p_Bundles, p_Compartment)
	print(p_Compartment)
	print(p_Bundles[1])
end)

-- nº 1 in calling order
Events:Subscribe('Level:LoadResources', function(p_LevelName, p_GameMode, p_IsDedicatedServer)
	print("-----Loading resources")

	local s_SuperBundleName = string.gsub(p_LevelName, 'Levels', BUNDLE_PREFIX)
	print("MountSuperBundle: " .. s_SuperBundleName)
	ResourceManager:MountSuperBundle(s_SuperBundleName)

	Terrain.OnLoadResources(GetLevelTerrainStrokes(p_LevelName, p_GameMode), p_LevelName .. ' ' .. p_GameMode)

	m_Chain = GetSubWorldChain(p_LevelName, p_GameMode)
	m_Reached = 0
	m_LevelRODMap = GetLevelRODMap(p_LevelName, p_GameMode)

	if m_LevelRODMap == nil then
		print('Could not get the level, level name: ' .. p_LevelName .. ', gamemode: ' .. p_GameMode, true)
		return
	end

	for l_PartitionGuid, l_Instances in pairs(m_LevelRODMap) do
		for _, l_InstanceGuid in ipairs(l_Instances) do
			ResourceManager:RegisterInstanceLoadHandlerOnce(Guid(l_PartitionGuid), Guid(l_InstanceGuid), function(p_Instance) 
				p_Instance = _G[p_Instance.typeInfo.name](p_Instance)
				p_Instance:MakeWritable()
				p_Instance.excluded = true
			end)
		end
	end
end)

local function _GetHighestIndexInPartition(s_Partition)
	local s_HighestIndexInPartition = 0

	for _, l_Instance in ipairs(s_Partition.instances) do
		if l_Instance:Is("GameObjectData") then
			l_Instance = GameObjectData(l_Instance)

			if l_Instance.indexInBlueprint > s_HighestIndexInPartition and l_Instance.indexInBlueprint ~= 65535 then
				s_HighestIndexInPartition = l_Instance.indexInBlueprint
			end
		end
	end

	return s_HighestIndexInPartition
end

---Patches @p_Data (the LevelData, or the game-mode SubWorldData it is nested under), adding a
---SubWorldReferenceObjectData that references the SubWorld in the custom bundle
---@param p_Data SubWorldData
---@param p_LevelName string
local function _PatchLevel(p_Data, p_LevelName)
	local s_Data = p_Data
	s_Data:MakeWritable()

	local s_SWROD = SubWorldReferenceObjectData(Guid('6a724d44-4efd-4f7e-9249-2230121d7ecc'))

	local s_Path = GetBundlePath(p_LevelName:gsub(".*/", "") .. '/' .. SharedUtils:GetCurrentGameMode())
	
	s_SWROD.bundleName = BUNDLE_PREFIX .. '/' .. s_Path
	s_SWROD.blueprintTransform = LinearTransform()
	s_SWROD.blueprint = nil
	s_SWROD.objectVariation = nil
	s_SWROD.streamRealm = StreamRealm.StreamRealm_Both
	s_SWROD.castSunShadowEnable = true
	s_SWROD.excluded = false
	s_SWROD.inclusionSettings = nil
	s_SWROD.autoLoad = true
	s_SWROD.isWin32SubLevel = true
	s_SWROD.isXenonSubLevel = true
	s_SWROD.isPs3SubLevel = true
	s_SWROD.isEventConnectionTarget  = 2
	s_SWROD.isPropertyConnectionTarget  = 3

	local s_Partition = s_Data.partition

	if not s_Partition then
		print('Partition was nil', true)
		return
	end

	s_Partition:AddInstance(s_SWROD)

	local s_HighestIndexInPartition = _GetHighestIndexInPartition(s_Partition)
	s_SWROD.indexInBlueprint = s_HighestIndexInPartition + 1

	if s_Data.registryContainer ~= nil then
		s_Data.registryContainer:MakeWritable()
		local s_Registry = RegistryContainer(s_Data.registryContainer)
		s_Registry.referenceObjectRegistry:add(s_SWROD)
	end

	local s_LinkConnection = LinkConnection()
	s_LinkConnection.target = s_SWROD

	s_Data.linkConnections:add(s_LinkConnection)
	s_Data.objects:add(s_SWROD)
	m_Patched = true
	report('added ' .. s_SWROD.bundleName .. ' (SWROD ' .. tostring(s_SWROD.instanceGuid) .. ') to ' .. tostring(s_Partition.name)
		.. ', now ' .. #s_Data.objects .. ' objects')
end

---Patches @p_Data once the blueprints it references lazily have loaded.
---@param p_Data SubWorldData
---@param p_LevelName string
local function _PatchWhenLoaded(p_Data, p_LevelName)
	local s_Pending = 0

	for _, l_Object in ipairs(p_Data.objects) do
		l_Object = _G[l_Object.typeInfo.name](l_Object)

		if l_Object.blueprint and l_Object.blueprint.isLazyLoaded then
			s_Pending = s_Pending + 1
			print("LazyLoadedCount " .. s_Pending)

			l_Object.blueprint:RegisterLoadHandlerOnce(function (p_Instance)
				s_Pending = s_Pending - 1
				if s_Pending == 0 then _PatchLevel(p_Data, p_LevelName) end
			end)
		end
	end

	if s_Pending == 0 then _PatchLevel(p_Data, p_LevelName) end
end

---Whether the SubWorldData (or LevelData) references the sub-world @p_Name (a partition name, lower case) directly.
---@param p_Data SubWorldData
---@param p_Name string
---@return boolean
local function _References(p_Data, p_Name)
	for _, l_Object in ipairs(p_Data.objects) do
		if l_Object:Is('SubWorldReferenceObjectData') then
			local s_Name = SubWorldReferenceObjectData(l_Object).bundleName

			if s_Name and s_Name:lower() == p_Name then
				return true
			end
		end
	end

	return false
end

-- The engine reads a sub-world's objects once its bundle has loaded and then loads the sub-worlds they reference,
-- so a sub-world patched as its partition loads (the LevelData, then each sub-world below it, in order) loads the
-- custom level with it. Down the chain, each sub-world is checked to reference the next as it loads; the custom
-- level goes into the last one, or, where a link is missing, into the deepest one reached, whose objects the
-- engine has not read yet. It always lands in exactly one of them.
Events:Subscribe('Partition:Loaded', function(p_Partition)
	local s_LevelName = SharedUtils:GetLevelName()

	if not s_LevelName then return end

	local s_Name = p_Partition.name

	if s_Name == s_LevelName:lower() then
		local s_LevelData = LevelData(p_Partition.primaryInstance)

		report('level ' .. s_Name .. ', chain ' .. (m_Chain and table.concat(m_Chain, ' > ') or '(none)'))

		if m_Chain ~= nil and not _References(s_LevelData, m_Chain[1]) then
			print('The level references no sub-world ' .. m_Chain[1] .. '; nesting the custom level in the level itself', true)
			m_Chain = nil
		end

		if m_Chain == nil then
			report('patching the level ' .. s_Name)
			_PatchWhenLoaded(s_LevelData, s_LevelName)
		else
			report(s_Name .. ' references ' .. m_Chain[1])
			m_Reached = 1
		end
	elseif m_Chain ~= nil and m_Reached > 0 and s_Name == m_Chain[m_Reached] then
		local s_Data = SubWorldData(p_Partition.primaryInstance)
		local s_Next = m_Chain[m_Reached + 1]

		if s_Next == nil then
			report('patching sub-world ' .. s_Name .. ', the end of the chain')
			_PatchWhenLoaded(s_Data, s_LevelName)
			m_Chain = nil
		elseif _References(s_Data, s_Next) then
			report(s_Name .. ' references ' .. s_Next)
			m_Reached = m_Reached + 1
		else
			print('Sub-world ' .. s_Name .. ' references no sub-world ' .. s_Next .. '; nesting the custom level in ' .. s_Name, true)
			_PatchWhenLoaded(s_Data, s_LevelName)
			m_Chain = nil
		end
	end
end)

Events:Subscribe('Level:Loaded', function()
	if m_LevelRODMap ~= nil and not m_Patched then
		print('The custom level was never added: ' .. (m_Chain and m_Chain[m_Reached] or 'its sub-world') .. ' never loaded', true)
	end
end)

Events:Subscribe('Level:Destroy', function()
	m_Chain = nil
	m_Reached = 0
	m_Patched = false

	-- Forget this level's terrain edit ids; no engine call during the destroy (see Terrain.lua).
	Terrain.OnLevelDestroy()

	-- TODO: remove all custom objects from level registry and leveldata if next round is
	-- the same map but a different save, once that is implemented. If it's a different map
	-- there is no need to clear anything, as the leveldata will be unloaded and a new one loaded
end)

-- Increase timeout 
ResourceManager:RegisterInstanceLoadHandler(Guid('C4DCACFF-ED8F-BC87-F647-0BC8ACE0D9B4'), Guid('B479A8FA-67FF-8825-9421-B31DE95B551A'), function(p_Instance)
	p_Instance = ClientSettings(p_Instance)
	p_Instance:MakeWritable()
	p_Instance.loadedTimeout = math.max(Config.LOADING_TIMEOUT, p_Instance.loadedTimeout or 0)
	p_Instance.loadingTimeout = math.max(Config.LOADING_TIMEOUT, p_Instance.loadingTimeout or 0)
	p_Instance.ingameTimeout = math.max(Config.LOADING_TIMEOUT, p_Instance.ingameTimeout or 0)
	print("Changed ClientSettings")
end)

ResourceManager:RegisterInstanceLoadHandler(Guid('C4DCACFF-ED8F-BC87-F647-0BC8ACE0D9B4'), Guid('818334B3-CEA6-FC3F-B524-4A0FED28CA35'), function(p_Instance)
	p_Instance = ServerSettings(p_Instance)
	p_Instance:MakeWritable()
	p_Instance.loadingTimeout = math.max(Config.LOADING_TIMEOUT, p_Instance.loadingTimeout or 0)
	p_Instance.ingameTimeout = math.max(Config.LOADING_TIMEOUT, p_Instance.ingameTimeout or 0)
	p_Instance.timeoutTime = math.max(Config.LOADING_TIMEOUT, p_Instance.timeoutTime or 0)
	print("Changed ServerSettings")
end)

