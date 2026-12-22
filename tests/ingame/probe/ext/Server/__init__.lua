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
local m_Effects, m_EffectRefs, m_RodIndices = {}, {}, {}
local m_DirectPlacements = {}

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

-- Partition GUIDs, recorded as partitions load. The creation hook must not read `.partition` on the
-- blueprint or parent it is handed: doing that made the CLIENT die at the next map change (read fault
-- in lua.dll ~10-17 s into the next load), and `partitionGuid` does not exist in the shipped build (nil).
-- Plain strings only: nothing here holds an engine object past the event.
local m_PartitionOf = {}      -- primary instance guid (a blueprint) -> partition guid
local m_RodPartition = {}     -- ReferenceObjectData guid -> partition guid, false when several partitions hold it

Events:Subscribe('Partition:Loaded', function(p_Partition)
	pcall(function()
		local s_Partition = Upper(p_Partition.guid)
		local s_Primary = p_Partition.primaryInstance

		if s_Partition == nil or s_Primary == nil then
			return
		end

		local s_PrimaryGuid = Upper(s_Primary.instanceGuid)

		if s_PrimaryGuid ~= nil then
			m_PartitionOf[s_PrimaryGuid] = s_Partition
		end

		-- RODs live in levels, sub-worlds and prefabs, all of them Blueprints (LevelData included)
		if not s_Primary:Is('Blueprint') then
			return
		end

		for _, l_Instance in ipairs(p_Partition.instances) do
			if l_Instance:Is('ReferenceObjectData') then
				local s_Rod = Upper(l_Instance.instanceGuid)

				if s_Rod ~= nil then
					if m_Effects[s_Rod] then
						local s_Ref = ReferenceObjectData(l_Instance)
						local s_Pos = s_Ref.blueprintTransform.trans
						if not s_Ref.excluded and s_Ref.blueprint then
							m_EffectRefs[s_Rod] = { s_Pos.x, s_Pos.y, s_Pos.z, Upper(s_Ref.blueprint.instanceGuid) }
						end
					end
					local s_Indices = m_RodIndices[s_Rod]
					if s_Indices then
						local s_Index = ReferenceObjectData(l_Instance).indexInBlueprint
						local s_Previous = s_Indices[s_Index]
						if s_Previous == nil then
							s_Indices[s_Index] = s_Partition
						elseif s_Previous ~= s_Partition then
							s_Indices[s_Index] = false
						end
					end
					local s_Was = m_RodPartition[s_Rod]

					if s_Was == nil then
						m_RodPartition[s_Rod] = s_Partition
					elseif s_Was ~= s_Partition then
						m_RodPartition[s_Rod] = false
					end
				end
			end
		end
	end)
end)

local function Reset()
	m_ByRod, m_ByBp, m_PartitionCount = {}, {}, {}
	m_Created = 0
	m_Effects, m_EffectRefs, m_RodIndices = {}, {}, {}
	m_DirectPlacements = {}
	m_Expect, m_Key, m_EvaluateIn = nil, nil, nil
end

Hooks:Install('EntityFactory:CreateFromBlueprint', 1, function(p_HookCtx, p_Blueprint, p_Transform, p_Variation, p_Parent)
	m_Created = m_Created + 1
	local s_Trans = p_Transform.trans
	local x, y, z = s_Trans.x, s_Trans.y, s_Trans.z
	local s_BpGuid = Upper(p_Blueprint.instanceGuid)
	local s_BpPartition = nil

	if s_BpGuid ~= nil then
		s_BpPartition = m_PartitionOf[s_BpGuid]
	end

	-- Runtime blueprints need not have an instance GUID. They cannot be indexed by blueprint,
	-- but their parent ROD (when named) is still useful evidence.
	-- A direct placement may coincide with a child of another prefab.
	-- Its ROD is checked separately and cannot also satisfy a child.
	local s_Rod = p_Parent and Upper(p_Parent.instanceGuid)
	if s_BpGuid ~= nil and not m_DirectPlacements[s_Rod] then
		local s_List = m_ByBp[s_BpGuid]
		if s_List == nil then
			s_List = {}
			m_ByBp[s_BpGuid] = s_List
		end
		s_List[#s_List + 1] = { x, y, z }
	end

	if s_BpPartition ~= nil then
		m_PartitionCount[s_BpPartition] = (m_PartitionCount[s_BpPartition] or 0) + 1
	end

	if s_Rod ~= nil then
		local s_RodPartition = nil
		-- A spatial prefab and the generated prefab can share a GUID but
		-- use different member indices. Never read .partition in the hook.
		s_RodPartition = m_RodPartition[s_Rod]
		local s_Indices = m_RodIndices[s_Rod]
		if s_RodPartition == false and s_Indices and p_Parent:Is('ReferenceObjectData') then
			s_RodPartition = s_Indices[ReferenceObjectData(p_Parent).indexInBlueprint] or false
		end
		local s_RodList = m_ByRod[s_Rod]
		if s_RodList == nil then
			s_RodList = {}
			m_ByRod[s_Rod] = s_RodList
		end
		s_RodList[#s_RodList + 1] = { x, y, z, s_BpPartition, s_RodPartition }
	end
end)

Events:Subscribe('Level:LoadResources', function()
	Reset()
	m_Key = Shared.LevelKey()
	local s_Ok, s_Expect = pcall(require, 'Expect/' .. m_Key)

	if s_Ok and type(s_Expect) == 'table' then
		m_Expect = s_Expect
		for _, l_List in ipairs({ s_Expect.custom or {}, s_Expect.vanillaMoved or {}, s_Expect.prefabChildMoved or {} }) do
			for _, l_Entry in ipairs(l_List) do m_DirectPlacements[l_Entry[1]] = true end
		end
		for _, l_E in ipairs(s_Expect.originalGone or {}) do
			if type(l_E) == 'table' then m_RodIndices[l_E[1]] = {} end
		end
		for _, l_E in ipairs(s_Expect.customUnobserved or {}) do
			if l_E[3] then m_Effects[l_E[1]] = true end
		end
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

local function CountNear(p_List, x, y, z)
	local s_Count = 0

	for _, l_P in ipairs(p_List or {}) do
		if math.abs(l_P[1] - x) <= TOLERANCE and math.abs(l_P[2] - y) <= TOLERANCE and math.abs(l_P[3] - z) <= TOLERANCE then
			s_Count = s_Count + 1
		end
	end

	return s_Count
end

-- Match each observed child at most once. When tolerance boxes overlap,
-- reassign earlier matches so a valid pairing does not depend on iteration order.
local function MatchChild(p_List, p_Entry, p_Matches, p_Visited)
	for l_Index, l_Pos in ipairs(p_List or {}) do
		if not p_Visited[l_Index] and math.abs(l_Pos[1] - p_Entry[2]) <= TOLERANCE
			and math.abs(l_Pos[2] - p_Entry[3]) <= TOLERANCE and math.abs(l_Pos[3] - p_Entry[4]) <= TOLERANCE then
			p_Visited[l_Index] = true
			if not p_Matches[l_Index] or MatchChild(p_List, p_Matches[l_Index], p_Matches, p_Visited) then
				p_Matches[l_Index] = p_Entry
				return true
			end
		end
	end
	return false
end

local function CheckPlacedByBlueprint(p_Category, p_Entries)
	local s_Matches = {}
	local s_Found, s_Misses, s_Types = 0, {}, {}
	local s_Doubled, s_SaveDoubled, s_Saved = 0, 0, {}

	-- the save itself can hold two of a blueprint at one spot, or within TOLERANCE of each other (a row of
	-- sandbags 4 cm apart): an entry is a duplicate only when more are built near it than the save puts there
	for _, l_E in ipairs(p_Entries) do
		s_Saved[l_E[1]] = s_Saved[l_E[1]] or {}
		table.insert(s_Saved[l_E[1]], { l_E[2], l_E[3], l_E[4] })
	end

	for _, l_E in ipairs(p_Entries) do
		local s_List = m_ByBp[l_E[1]]
		local s_Want = CountNear(s_Saved[l_E[1]], l_E[2], l_E[3], l_E[4])

		if s_Want > 1 then
			s_SaveDoubled = s_SaveDoubled + 1
		end
		local s_Built = CountNear(s_List, l_E[2], l_E[3], l_E[4])
		if s_Built > s_Want then
			s_Doubled = s_Doubled + 1
			if s_Doubled <= 5 then   -- where, to tell a duplicate build from a prefab that places the same thing
				Out(string.format('miss level=%s category=%s-doubled bp=%s at=(%.2f,%.2f,%.2f) built=%d saved=%d', m_Key,
					p_Category, l_E[1], l_E[2], l_E[3], l_E[4], s_Built, s_Want))
			end
		end

		s_Matches[l_E[1]] = s_Matches[l_E[1]] or {}
		if MatchChild(s_List, l_E, s_Matches[l_E[1]], {}) then
			s_Found = s_Found + 1
		else
			s_Types[l_E[5] or '?'] = (s_Types[l_E[5] or '?'] or 0) + 1
			s_Misses[#s_Misses + 1] = string.format('bp=%s want=(%.2f,%.2f,%.2f) instances=%d', l_E[1], l_E[2], l_E[3],
				l_E[4], s_List and #s_List or 0)
		end
	end

	Report(p_Category, #p_Entries, s_Found, s_Misses, s_Types)
	-- the same blueprint built twice at one saved spot (and the save does not ask for that): a duplicate
	Out(string.format('doubled level=%s category=%s count=%d save-doubled=%d', m_Key, p_Category, s_Doubled,
		s_SaveDoubled))
end

local function CheckAbsent(p_Category, p_Entries)
	-- "found" counts the originals that are correctly GONE, so found == expected is a pass in every category.
	-- An entry is a rod guid, or {rod, partition[, x, y, z]}: only that partition's ReferenceObjectData counts
	-- (another prefab can carry one with the same instance guid), and an instantiation where the edit placed
	-- the object instead is the edit's own copy, not the original.
	local s_Gone, s_Misses = 0, {}

	for _, l_Entry in ipairs(p_Entries) do
		local l_Rod = type(l_Entry) == 'table' and l_Entry[1] or l_Entry
		local s_Left = {}
		local s_Unattributed = 0

		for _, l_P in ipairs(m_ByRod[l_Rod] or {}) do
			local s_Other = type(l_Entry) == 'table' and l_P[5] and l_Entry[2] ~= nil and l_P[5] ~= l_Entry[2]
			local s_Edit = type(l_Entry) == 'table' and l_Entry[3] ~= nil and Near({ l_P }, l_Entry[3], l_Entry[4], l_Entry[5])
			if not s_Other and not s_Edit then
				if l_P[5] == false and type(l_Entry) == 'table' and l_Entry[2] ~= nil then
					s_Unattributed = s_Unattributed + 1
				else
					s_Left[#s_Left + 1] = l_P
				end
			end
		end

		if s_Unattributed > 0 then
			Out(string.format('unattributed level=%s category=%s rod=%s partition=%s instantiations=%d', m_Key, p_Category,
				l_Rod, tostring(l_Entry[2]), s_Unattributed))
		end

		if #s_Left == 0 then
			s_Gone = s_Gone + 1
		else
			local s_At = {}
			for l_Index = 1, math.min(#s_Left, 4) do
				s_At[#s_At + 1] = string.format('(%.2f,%.2f,%.2f)', s_Left[l_Index][1], s_Left[l_Index][2], s_Left[l_Index][3])
			end
			s_Misses[#s_Misses + 1] = string.format('rod=%s still instantiated %d time(s) at %s', l_Rod, #s_Left,
				table.concat(s_At, ' '))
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

	if s_E.customUnobserved and #s_E.customUnobserved > 0 then
		local s_Types, s_Missing = {}, {}
		local s_Expected, s_Found = 0, 0
		for _, l_E in ipairs(s_E.customUnobserved) do
			if l_E[3] then
				s_Expected = s_Expected + 1
				local s_Ref = m_EffectRefs[l_E[1]]
				if s_Ref and s_Ref[4] == l_E[3] and Near({s_Ref}, l_E[4], l_E[5], l_E[6]) then
					s_Found = s_Found + 1
				else
					table.insert(s_Missing, 'rod=' .. l_E[1] .. ' blueprint=' .. l_E[3])
				end
			end
			s_Types[l_E[2]] = (s_Types[l_E[2]] or 0) + 1
		end
		Report('effect-reference', s_Expected, s_Found, s_Missing)
		-- A valid placement does not establish that the effect played.
		for l_Type, l_Count in pairs(s_Types) do
			Out(string.format('unobserved level=%s category=custom type=%s count=%d', m_Key, l_Type, l_Count))
		end
	end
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
