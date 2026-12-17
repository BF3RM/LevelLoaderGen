-- Shared helpers of LevelLoaderProbe: the level key and the terrain height measurement, which both realms run.
local Shared = {}

local TERRAIN_TYPE = 'TerrainPhysicsEntity'
local RAY_FLAGS = 52 -- DontCheckWater (4) + DontCheckRagdoll (16) + DontCheckCharacter (32), as MapEditor's TerrainEdits

---"XP1_001_ConquestAssaultLarge0"
function Shared.LevelKey()
	local s_Level = SharedUtils:GetLevelName() or ''
	local s_Map = s_Level:match('([^/]+)$') or s_Level
	return s_Map .. '_' .. tostring(SharedUtils:GetCurrentGameMode())
end

---{ {x, z, radius, delta}, ... } for the level, from ext/Shared/Terrain/<key>.lua
function Shared.TerrainSites(p_Key)
	local s_Ok, s_Sites = pcall(require, '__shared/Terrain/' .. p_Key)
	return (s_Ok and type(s_Sites) == 'table') and s_Sites or {}
end

---' want-height=Y' for a site that also names the height the ground must have there (a point measured
---on the server the edit was made on), else ''.
function Shared.WantHeight(p_Site)
	return p_Site[5] ~= nil and string.format(' want-height=%.3f', p_Site[5]) or ''
end

---Terrain height at (x, z): the first terrain hit of a vertical ray, under up to three objects.
local function Height(x, z)
	local s_Hits = nil
	local s_Ok = pcall(function()
		s_Hits = RaycastManager:DetailedRaycast(Vec3(x, 1000, z), Vec3(x, -500, z), 4, 0, RAY_FLAGS)
	end)

	if not s_Ok or s_Hits == nil then
		return nil, 'none'
	end

	local s_Kind = 'none'

	for _, l_Hit in ipairs(s_Hits) do
		local s_Type = nil
		pcall(function() s_Type = l_Hit.rigidBody.typeInfo.name end)

		if s_Type == TERRAIN_TYPE then
			return l_Hit.position.y, 'terrain'
		end

		s_Kind = 'object'
	end

	return nil, s_Kind
end

---Centre height and the median height of 8 points at twice the radius (outside the dab), so
---centre - ring is the raise the edit made on locally flat ground. Reported raw as well, for the
---comparison against a build without the edit.
---@return number|nil centre, number|nil ring, string kind
function Shared.Measure(p_Site)
	local x, z, r = p_Site[1], p_Site[2], p_Site[3]
	local s_Centre, s_Kind = Height(x, z)
	local s_Ring = {}

	for k = 0, 7 do
		local a = 2 * math.pi * k / 8
		local s_H = Height(x + 2 * r * math.cos(a), z + 2 * r * math.sin(a))

		if s_H ~= nil then
			s_Ring[#s_Ring + 1] = s_H
		end
	end

	table.sort(s_Ring)
	local s_Median = nil

	if #s_Ring > 0 then
		s_Median = s_Ring[math.floor((#s_Ring + 1) / 2)]
	end

	local function Round(v)
		return v ~= nil and math.floor(v * 100 + 0.5) / 100 or nil
	end

	return Round(s_Centre), Round(s_Median), s_Kind
end

return Shared
