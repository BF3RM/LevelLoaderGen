-- A game mode that is missing in the bundle map file loads the level's bundle, if the level has only one.
-- Run from the repository root: lua tests/test_unknown_gamemode.lua
local m_Map = {
	["XP5_004/AdvanceAndSecureStd"] = "XP5_004/ConquestLarge0",
	["XP5_004/SkirmishStd"] = "XP5_004/ConquestLarge0",
	["XP5_0045/SkirmishStd"] = "XP5_0045/Other",
	["MP_001/A"] = "MP_001/One",
	["MP_001/B"] = "MP_001/Two"
}
local m_Asked, m_Handlers = {}, {}

json = { decode = function(p_Value) return p_Value end }
Config = nil
Guid = function(p_Value) return p_Value end
ResourceManager = {
	MountSuperBundle = function() end,
	RegisterInstanceLoadHandler = function() end,
	RegisterInstanceLoadHandlerOnce = function() end
}
Hooks = { Install = function() end }
Events = { Subscribe = function(_, p_Name, p_Function) m_Handlers[p_Name] = p_Function end }

function require(p_Path)
	if p_Path == "__shared/Config" then return { LOGGER_ENABLED = false, LOADING_TIMEOUT = 1 } end
	if p_Path == "__shared/Levels/BundlesMap.lua" then return m_Map end
	-- the loader's own modules (terrain edits, missing content) do nothing here
	if not p_Path:find("^__shared/Levels/") then
		return setmetatable({}, { __index = function() return function() end end })
	end
	-- the terrain file is asked for separately and most levels have none
	if p_Path:find("_Terrain$") then error("no such file") end
	m_Asked[#m_Asked + 1] = p_Path
	return {}
end

local m_Print = print
print = function() end
dofile("LevelLoader/ext/Shared/__init__.lua")

local m_Failed = 0
local function Check(p_Level, p_GameMode, p_Expected)
	m_Asked = {}
	m_Handlers["Level:LoadResources"]("Levels/" .. p_Level .. "/" .. p_Level, p_GameMode, true)
	local s_IsOk = m_Asked[1] == "__shared/Levels/" .. p_Level .. "/" .. p_Expected
	m_Failed = m_Failed + (s_IsOk and 0 or 1)
	m_Print((s_IsOk and "ok    " or "FAIL  ") .. p_Level .. " " .. p_GameMode .. ": " .. tostring(m_Asked[1]))
end

Check("XP5_004", "SkirmishStd", "XP5_004_ConquestLarge0")
Check("XP5_004", "InsurgencyStd", "XP5_004_ConquestLarge0")
Check("MP_001", "B", "MP_001_Two")
-- two bundles: nobody can know which one, so as before
Check("MP_001", "C", "MP_001_C")
-- a level this build knows nothing about, as before
Check("XP9_001", "SkirmishStd", "XP9_001_SkirmishStd")
os.exit(m_Failed == 0)
