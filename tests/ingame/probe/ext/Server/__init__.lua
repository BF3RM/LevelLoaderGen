-- LevelLoaderProbe (server): checks that what a save asked for is what the engine actually built.
--
-- Test-only. make_testcase.py writes ext/Server/Expect/<map>_<mode>.lua from the same save the level was
-- generated from; this mod watches every blueprint the engine instantiates while the level loads and,
-- a few game seconds after Level:Loaded, prints one [LLPROBE] line per category:
--
--   placed by ReferenceObjectData: the save's own guid is the parent ROD of a created blueprint, at the
--                                  saved position (custom objects, moved level objects, moved prefab children)
--   placed by blueprint+position:  custom prefab children, which the parent prefab instantiates
--   absent:                        the original ROD of a moved/deleted level object never instantiates
--   override:                      the instance in the per-object override partition carries the saved value,
--                                  and the object's ROD instantiated that partition's blueprint
--   terrain:                       ground height at each stroke centre against a ring just outside it,
--                                  on the server here and on the client over a NetEvent
--
-- EntityFactory:CreateFromBlueprint hands over the WORLD transform and the parent ReferenceObjectData,
-- the same two things MapEditor records into a save, so the comparison is like for like.

local Shared = require '__shared/ProbeShared'

local TOLERANCE = 0.15        -- metres between saved and instantiated position
local SETTLE = 5.0            -- game seconds after Level:Loaded before evaluating (physics up for the raycast)
local MAX_MISSES = 5          -- miss lines printed per category

local m_ByRod = {}            -- parent ROD guid -> { {x,y,z,bpPartition}, ... }
local m_ByBp = {}             -- blueprint guid -> { {x,y,z}, ... }
local m_PartitionCount = {}   -- blueprint partition guid -> instantiations (shared-prefab report)
local m_Created = 0
local m_Expect = nil
local m_Key = nil
local m_EvaluateIn = nil

local function Out(p_Line)
	print('[LLPROBE] ' .. p_Line)
end

local function Upper(p_Guid)
	return p_Guid ~= nil and tostring(p_Guid):upper() or nil
end

local function Near(p_List, x, y, z)
	if p_List == nil then
		return nil
	end

	for _, l_P in ipairs(p_List) do
		if math.abs(l_P[1] - x) <= TOLERANCE and math.abs(l_P[2] - y) <= TOLERANCE and math.abs(l_P[3] - z) <= TOLERANCE then
			return l_P
		end
	end

	return nil
end

local function Reset()
	m_ByRod, m_ByBp, m_PartitionCount = {}, {}, {}
	m_Created = 0
	m_Expect, m_Key, m_EvaluateIn = nil, nil, nil
end

Hooks:Install('EntityFactory:CreateFromBlueprint', 1, function(p_HookCtx, p_Blueprint, p_Transform, p_Variation, p_Parent)
	m_Created = m_Created + 1
	local s_Trans = p_Transform.trans
	local x, y, z = s_Trans.x, s_Trans.y, s_Trans.z
	local s_BpGuid = Upper(p_Blueprint.instanceGuid)
	local s_BpPartition = nil

	pcall(function() s_BpPartition = Upper(p_Blueprint.partition.guid) end)

	local s_List = m_ByBp[s_BpGuid]
	if s_List == nil then
		s_List = {}
		m_ByBp[s_BpGuid] = s_List
	end
	s_List[#s_List + 1] = { x, y, z }

	if s_BpPartition ~= nil then
		m_PartitionCount[s_BpPartition] = (m_PartitionCount[s_BpPartition] or 0) + 1
	end

	if p_Parent ~= nil then
		local s_Rod = Upper(p_Parent.instanceGuid)
		local s_RodList = m_ByRod[s_Rod]
		if s_RodList == nil then
			s_RodList = {}
			m_ByRod[s_Rod] = s_RodList
		end
		s_RodList[#s_RodList + 1] = { x, y, z, s_BpPartition }
	end
end)

Events:Subscribe('Level:LoadResources', function()
	Reset()
	m_Key = Shared.LevelKey()
	local s_Ok, s_Expect = pcall(require, 'Expect/' .. m_Key)

	if s_Ok and type(s_Expect) == 'table' then
		m_Expect = s_Expect
	end
end)

local function Report(p_Category, p_Expected, p_Found, p_Misses, p_MissTypes)
	Out(string.format('level=%s category=%s expected=%d found=%d', m_Key, p_Category, p_Expected, p_Found))

	if p_MissTypes ~= nil and next(p_MissTypes) ~= nil then
		local s_Parts = {}
		for l_Type, l_Count in pairs(p_MissTypes) do
			s_Parts[#s_Parts + 1] = l_Type .. ':' .. l_Count
		end
		table.sort(s_Parts)
		Out(string.format('misstypes level=%s category=%s %s', m_Key, p_Category, table.concat(s_Parts, ' ')))
	end

	for l_Index = 1, math.min(#p_Misses, MAX_MISSES) do
		Out(string.format('miss level=%s category=%s %s', m_Key, p_Category, p_Misses[l_Index]))
	end
end

local function CheckPlacedByRod(p_Category, p_Entries)
	local s_Found, s_Misses, s_Types = 0, {}, {}

	for _, l_E in ipairs(p_Entries) do
		local s_List = m_ByRod[l_E[1]]

		if Near(s_List, l_E[2], l_E[3], l_E[4]) then
			s_Found = s_Found + 1
		else
			s_Types[l_E[5] or '?'] = (s_Types[l_E[5] or '?'] or 0) + 1
			s_Misses[#s_Misses + 1] = string.format('rod=%s want=(%.2f,%.2f,%.2f) seen=%d', l_E[1], l_E[2], l_E[3], l_E[4],
				s_List and #s_List or 0)
		end
	end

	Report(p_Category, #p_Entries, s_Found, s_Misses, s_Types)
end

local function CheckPlacedByBlueprint(p_Category, p_Entries)
	local s_Found, s_Misses, s_Types = 0, {}, {}

	for _, l_E in ipairs(p_Entries) do
		local s_List = m_ByBp[l_E[1]]

		if Near(s_List, l_E[2], l_E[3], l_E[4]) then
			s_Found = s_Found + 1
		else
			s_Types[l_E[5] or '?'] = (s_Types[l_E[5] or '?'] or 0) + 1
			s_Misses[#s_Misses + 1] = string.format('bp=%s want=(%.2f,%.2f,%.2f) instances=%d', l_E[1], l_E[2], l_E[3],
				l_E[4], s_List and #s_List or 0)
		end
	end

	Report(p_Category, #p_Entries, s_Found, s_Misses, s_Types)
end

local function CheckAbsent(p_Category, p_Entries)
	-- "found" counts the originals that are correctly GONE, so found == expected is a pass in every category.
	local s_Gone, s_Misses = 0, {}

	for _, l_Rod in ipairs(p_Entries) do
		local s_List = m_ByRod[l_Rod]

		if s_List == nil then
			s_Gone = s_Gone + 1
		else
			local s_P = s_List[1]
			s_Misses[#s_Misses + 1] = string.format('rod=%s still instantiated %d time(s), first at (%.2f,%.2f,%.2f)', l_Rod,
				#s_List, s_P[1], s_P[2], s_P[3])
		end
	end

	Report(p_Category, #p_Entries, s_Gone, s_Misses)
end

local function CheckOverrides(p_Entries)
	local s_Found, s_Misses = 0, {}

	for _, l_E in ipairs(p_Entries) do
		-- { objectGuid, partitionGuid, instanceGuid, typeName, field, value }
		local s_Value, s_Error = nil, nil
		local s_Ok = pcall(function()
			local s_Instance = ResourceManager:FindInstanceByGuid(Guid(l_E[2]), Guid(l_E[3]))

			if s_Instance == nil then
				s_Error = 'override instance not loaded'
				return
			end

			s_Value = _G[l_E[4]](s_Instance)[l_E[5]]
		end)

		local s_Rods = m_ByRod[l_E[1]]
		local s_UsesOverride = false

		for _, l_P in ipairs(s_Rods or {}) do
			if l_P[4] == l_E[2] then
				s_UsesOverride = true
			end
		end

		local s_Equal = false

		if type(l_E[6]) == 'boolean' then
			s_Equal = s_Value == l_E[6]
		elseif type(s_Value) == 'number' then
			s_Equal = math.abs(s_Value - l_E[6]) < 1e-3
		end

		if s_Ok and s_Equal and s_UsesOverride then
			s_Found = s_Found + 1
		else
			s_Misses[#s_Misses + 1] = string.format('object=%s %s.%s=%s want=%s rod-uses-override=%s %s', l_E[1], l_E[4], l_E[5],
				tostring(s_Value), tostring(l_E[6]), tostring(s_UsesOverride), s_Error or (s_Ok and '' or 'lookup raised'))
		end

		Out(string.format('override level=%s object=%s field=%s.%s value=%s expected=%s rod-uses-override=%s', m_Key,
			l_E[1], l_E[4], l_E[5], tostring(s_Value), tostring(l_E[6]), tostring(s_UsesOverride)))
	end

	Report('override', #p_Entries, s_Found, s_Misses)
end

local function Evaluate()
	local s_E = m_Expect
	Out(string.format('evaluate level=%s blueprints-instantiated=%d', m_Key, m_Created))

	CheckPlacedByRod('custom', s_E.custom or {})
	CheckPlacedByRod('vanilla-moved', s_E.vanillaMoved or {})
	CheckPlacedByRod('vanilla-prefab-child-moved', s_E.prefabChildMoved or {})
	CheckPlacedByBlueprint('custom-child', s_E.customChild or {})
	CheckAbsent('original-gone', s_E.originalGone or {})
	CheckAbsent('custom-removed-gone', s_E.customRemoved or {})

	if s_E.overrides and #s_E.overrides > 0 then
		CheckOverrides(s_E.overrides)
	end

	-- How many instances of each prefab the level holds whose child the save excluded. LevelLoader
	-- excludes a prefab child's ReferenceObjectData in the shared prefab partition, i.e. in EVERY
	-- instance of that prefab, so instances > edited means other instances lost that child too.
	for _, l_S in ipairs(s_E.sharedPrefabs or {}) do
		Out(string.format('shared-prefab level=%s partition=%s instances=%d edited-in-save=%d', m_Key, l_S[1],
			m_PartitionCount[l_S[1]] or 0, l_S[2]))
	end

	for l_Index, l_Site in ipairs(Shared.TerrainSites(m_Key)) do
		local s_Centre, s_Ring, s_Kind = Shared.Measure(l_Site)
		Out(string.format('terrain level=%s realm=server site=%d x=%.1f z=%.1f centre=%s ring=%s kind=%s want-delta=%.2f%s', m_Key,
			l_Index, l_Site[1], l_Site[2], tostring(s_Centre), tostring(s_Ring), s_Kind, l_Site[4], Shared.WantHeight(l_Site)))
	end

	Out('done level=' .. m_Key)
end

Events:Subscribe('Level:Loaded', function()
	if m_Key == nil then
		m_Key = Shared.LevelKey()
	end

	if m_Expect == nil then
		Out('no expectations for level=' .. tostring(m_Key) .. ' blueprints-instantiated=' .. m_Created)
		return
	end

	m_EvaluateIn = SETTLE
end)

Events:Subscribe('Engine:Update', function(p_DeltaTime, p_SimulationDeltaTime)
	if m_EvaluateIn == nil then
		return
	end

	m_EvaluateIn = m_EvaluateIn - p_SimulationDeltaTime

	if m_EvaluateIn <= 0 then
		m_EvaluateIn = nil
		local s_Ok, s_Error = pcall(Evaluate)

		if not s_Ok then
			Out('error level=' .. tostring(m_Key) .. ' ' .. tostring(s_Error))
		end
	end
end)

Events:Subscribe('Level:Destroy', Reset)

NetEvents:Subscribe('LLProbe:Terrain', function(p_Player, p_Line)
	Out(tostring(p_Line))
end)
