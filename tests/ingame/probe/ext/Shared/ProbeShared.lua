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

---Terrain height beneath occluders. Repeat the SAME ray with a larger hit budget, never
---step through geometry or substitute an object's surface for terrain. Bounded at 256 hits.
local function Height(x, z)
	local kind = 'none'
	for _, budget in ipairs({4, 16, 64, 256}) do
		local ok, hits = pcall(function()
			return RaycastManager:DetailedRaycast(Vec3(x, 1000, z), Vec3(x, -500, z), budget, 0, RAY_FLAGS)
		end)
		if not ok or hits == nil then return nil, 'query-failed' end
		local height = nil
		for _, hit in ipairs(hits) do
			local typeName = nil
			pcall(function() typeName = hit.rigidBody.typeInfo.name end)
			if typeName == TERRAIN_TYPE then
				if height == nil or hit.position.y > height then height = hit.position.y end
			else
				-- name what the ray met, so a site with no terrain hit says why (object over it, or none streamed)
				kind = 'object:' .. tostring(typeName) .. '@' .. string.format('%.1f', hit.position.y)
			end
		end
		if height ~= nil then return height, 'terrain' end
		if #hits < budget then return nil, kind end
	end
	return nil, 'hit-limit'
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
