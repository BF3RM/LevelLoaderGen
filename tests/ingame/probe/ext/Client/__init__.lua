-- LevelLoaderProbe (client): measures the terrain at the level's stroke sites and reports to the server,
-- because client Lua output reaches no readable log. One NetEvent per site, once per level.
local Shared = require '__shared/ProbeShared'

local SETTLE = 8.0
local m_MeasureIn = nil

Events:Subscribe('Level:Loaded', function()
	m_MeasureIn = SETTLE
end)

Events:Subscribe('Level:Destroy', function()
	m_MeasureIn = nil
end)

Events:Subscribe('Engine:Update', function(p_DeltaTime, p_SimulationDeltaTime)
	if m_MeasureIn == nil then
		return
	end

	m_MeasureIn = m_MeasureIn - p_DeltaTime

	if m_MeasureIn > 0 then
		return
	end

	m_MeasureIn = nil
	local s_Key = Shared.LevelKey()

	for l_Index, l_Site in ipairs(Shared.TerrainSites(s_Key)) do
		local s_Centre, s_Ring, s_Kind = Shared.Measure(l_Site)
		NetEvents:Send('LLProbe:Terrain', string.format(
			'terrain level=%s realm=client site=%d x=%.1f z=%.1f centre=%s ring=%s kind=%s want-delta=%.2f%s', s_Key, l_Index,
			l_Site[1], l_Site[2], tostring(s_Centre), tostring(s_Ring), s_Kind, l_Site[4], Shared.WantHeight(l_Site)))
	end
end)
