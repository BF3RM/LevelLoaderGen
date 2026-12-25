---Says how many objects of a custom level cannot appear, because no loaded bundle holds their blueprint.
---The custom bundle only holds the placements: the blueprints come from the stock bundles, and an object
---whose blueprint is missing is left out by the engine without an error.
local MissingContent = {}

---@param p_WorldPart DataContainer the WorldPartData with the level's objects
---@return integer missing
---@return integer total
function MissingContent.Count(p_WorldPart)
	local s_Objects = WorldPartData(p_WorldPart).objects
	local s_Missing = 0

	for _, l_Object in ipairs(s_Objects) do
		local s_Blueprint = ReferenceObjectData(l_Object).blueprint

		if s_Blueprint == nil or s_Blueprint.isLazyLoaded then
			s_Missing = s_Missing + 1
		end
	end

	return s_Missing, #s_Objects
end

---@param p_BundleName string bundle of the custom level, which is also the name of its SubWorldData
---@return string|nil warning nil when everything the level places is loaded
function MissingContent.Check(p_BundleName)
	local s_Level = ResourceManager:SearchForDataContainer(p_BundleName)

	if s_Level == nil then
		return 'The custom level ' .. p_BundleName .. ' did not load, so none of its objects are in the map.'
	end

	local s_Reference = SubWorldData(s_Level).objects[1]
	local s_Missing, s_Total = MissingContent.Count(ReferenceObjectData(s_Reference).blueprint)

	if s_Missing == 0 then
		return nil
	end

	return s_Missing .. ' of ' .. s_Total .. ' objects of ' .. p_BundleName .. ' are not in the map: their ' ..
		'blueprints are in bundles that are not loaded. Load the bundles they come from, see the README of LevelLoaderGen.'
end

return MissingContent
