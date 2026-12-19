-- LevelLoaderProbe (client): measures the terrain at the level's stroke sites and reports to the server, so
-- the check reads one log. One NetEvent per site, once per level, after a 'client level=... sites=N' line (also
-- printed to the client's own log) that tells "no client" apart from "a client on another level key".
local Shared = require '__shared/ProbeShared'

local SETTLE = 8.0
local m_MeasureIn = nil

Events:Subscribe('Level:Loaded', function()
	m_MeasureIn = SETTLE
	print('[LLPROBE] client Level:Loaded level=' .. Shared.LevelKey())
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
	local s_Sites = Shared.TerrainSites(s_Key)
	local s_Hello = string.format('client level=%s sites=%d', s_Key, #s_Sites)
	print('[LLPROBE] ' .. s_Hello)
	NetEvents:Send('LLProbe:Terrain', s_Hello)

	for l_Index, l_Site in ipairs(s_Sites) do
		local s_Centre, s_Ring, s_Kind = Shared.Measure(l_Site)
		NetEvents:Send('LLProbe:Terrain', string.format(
			'terrain level=%s realm=client site=%d x=%.1f z=%.1f centre=%s ring=%s kind=%s want-delta=%.2f%s', s_Key, l_Index,
			l_Site[1], l_Site[2], tostring(s_Centre), tostring(s_Ring), s_Kind, l_Site[4], Shared.WantHeight(l_Site)))
	end
end)
