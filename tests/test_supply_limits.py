"""Imports per vector and self-sufficiency per supply region (PyPSA-Eur-CANEU caps)."""

import pandas as pd
import pypsa
import pytest

from pypsa2html.extract.supply_limits import SupplyBalance, regions


def network():
    """BE (PatEx "EU" region) and GB, two snapshots of 12 h; flows set by hand."""
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2040-01-01", periods=2, freq="12h"))
    n.snapshot_weightings.loc[:, :] = 12.0
    for ct in ("BE", "GB"):
        n.add("Bus", f"{ct}0 0", carrier="AC", country=ct, location=f"{ct}0 0")
        n.add("Bus", f"{ct}0 0 gas", carrier="gas", country=ct, location=f"{ct}0 0")
        n.add("Generator", f"{ct}0 0 gas", bus=f"{ct}0 0 gas", carrier="gas")
        n.add("Generator", f"{ct}0 0 onwind", bus=f"{ct}0 0", carrier="onwind")
    n.add("Link", "GB-BE gas pipeline", bus0="GB0 0 gas", bus1="BE0 0 gas",
          carrier="gas pipeline")
    n.add("Line", "BE-GB", bus0="BE0 0", bus1="GB0 0", x=0.1, s_nom=100)
    n.add("GlobalConstraint", "import limit gas EU", type="import_limit",
          carrier_attribute="gas|EU:BE", constant=24 * 300.0, sense="<=", mu=-5.0)
    n.add("GlobalConstraint", "import limit gas GB", type="import_limit",
          carrier_attribute="gas|GB", constant=24 * 200.0, sense="<=", mu=0.0)
    idx = n.snapshots
    n.generators_t.p = pd.DataFrame(
        {"BE0 0 gas": [100.0, 100.0], "GB0 0 gas": [150.0, 150.0],
         "BE0 0 onwind": [50.0, 50.0], "GB0 0 onwind": [100.0, 100.0]}, index=idx)
    # 200 MW of gas from GB to BE
    n.links_t.p0 = pd.DataFrame({"GB-BE gas pipeline": [200.0, 200.0]}, index=idx)
    n.links_t.p1 = pd.DataFrame({"GB-BE gas pipeline": [-200.0, -200.0]}, index=idx)
    # electricity: BE -> GB 30 MW, then GB -> BE 10 MW
    n.lines_t.p0 = pd.DataFrame({"BE-GB": [30.0, -10.0]}, index=idx)
    n.lines_t.p1 = pd.DataFrame({"BE-GB": [-30.0, 10.0]}, index=idx)
    return n


def test_regions_from_constraints():
    names = [r.name for r in regions(network())]
    assert names == ["EU", "GB"]


def test_imports_pipeline_inflow_and_cap_use():
    b = SupplyBalance(network())
    t = b.table()
    nyears = 24 / 8760
    eu, gb = t.loc[("EU", "gas")], t.loc[("GB", "gas")]
    twh = lambda mwh: mwh / 1e6 / nyears  # noqa: E731
    assert eu["imports from outside the model"] == pytest.approx(twh(2400))
    assert eu["inflow from modelled regions"] == pytest.approx(twh(4800))
    assert eu["cap use [%]"] == pytest.approx(100.0)  # 7200 MWh = cap
    assert eu["cap dual [EUR/MWh]"] == pytest.approx(5.0)
    assert gb["exports to modelled regions"] == pytest.approx(twh(4800))
    assert gb["cap use [%]"] == pytest.approx(75.0)  # 3600 / 4800



def test_trade_outside_caps_reported_but_not_counted():
    """A fuel in the run's `import_limits.trade_outside_caps`: inflow from GB is still
    reported, but cap use counts only imports from outside the model."""
    n = network()
    n.meta = {"import_limits": {"trade_outside_caps": ["gas"]}}
    eu = SupplyBalance(n).table().loc[("EU", "gas")]
    nyears = 24 / 8760
    assert eu["inflow from modelled regions"] == pytest.approx(4800 / 1e6 / nyears)
    assert eu["cap use [%]"] == pytest.approx(100.0 * 2400 / 7200)

def test_electricity_hourly_parts_and_self_sufficiency():
    b = SupplyBalance(network())
    t = b.table()
    nyears = 24 / 8760
    elc = t.loc[("GB", "electricity")]
    assert elc["total imports"] == pytest.approx(30 * 12 / 1e6 / nyears)
    assert elc["exports to modelled regions"] == pytest.approx(10 * 12 / 1e6 / nyears)
    assert elc["max import [GW]"] == pytest.approx(0.03)
    ss = b.self_sufficiency()
    # GB: domestic 2400 MWh wind; imports 3600 gas + 360 elc; exports 4800 gas + 120 elc;
    # a net exporter is above 100 %
    assert ss.at["GB", "primary self-sufficiency [%]"] == pytest.approx(
        100 * 2400 / (2400 + 3960 - 4920)
    )
    # BE: domestic 1200 wind; imports 2400 + 4800 gas + 120 elc; exports 360 elc
    assert ss.at["EU", "primary self-sufficiency [%]"] == pytest.approx(
        100 * 1200 / (1200 + 7320 - 360)
    )


def test_electricity_and_molecules_indicators_are_separate():
    b = SupplyBalance(network())
    ss = b.self_sufficiency()
    # electricity: domestic = wind (GB 2400 MWh), imports 360, exports 120 (MWh)
    assert ss.at["GB", "electricity domestic"] == pytest.approx(2400 / 1e6 / (24 / 8760))
    assert ss.at["GB", "electricity self-sufficiency [%]"] == pytest.approx(
        100 * 2400 / (2400 + 360 - 120))
    # molecules: no domestic fuel, gas imports 3600, exports to BE 4800 (transit)
    assert ss.at["EU", "molecules self-sufficiency [%]"] == pytest.approx(0.0)
    flows = b.electricity_flows()
    nyears = 24 / 8760
    assert flows.at["EU", "GB"] == pytest.approx(30 * 12 / 1e6 / nyears)
    assert flows.at["GB", "EU"] == pytest.approx(10 * 12 / 1e6 / nyears)


def test_imports_split_by_origin():
    """Imports = from modelled regions outside the region + from non-modelled countries."""
    ss = SupplyBalance(network()).self_sufficiency()
    twh = 1 / 1e6 / (24 / 8760)
    for kind in ("electricity", "molecules", "primary"):
        total = ss.at["EU", f"{kind} imports"]
        parts = (ss.at["EU", f"{kind} imports from modelled regions"]
                 + ss.at["EU", f"{kind} imports from outside the model"])
        assert parts == pytest.approx(total)
    # EU: 2400 MWh gas from outside the model, 4800 gas + 120 electricity from GB
    assert ss.at["EU", "primary imports from outside the model"] == pytest.approx(2400 * twh)
    assert ss.at["EU", "primary imports from modelled regions"] == pytest.approx(4920 * twh)
    assert ss.at["EU", "electricity imports from outside the model"] == 0.0


def test_europe_counts_only_imports_from_outside_the_model():
    """All modelled countries together: pipeline and line flows are internal."""
    b = SupplyBalance(network())
    ss = b.self_sufficiency()
    assert list(ss.index) == ["EU", "GB", "Europe"]
    nyears = 24 / 8760
    twh = lambda mwh: mwh / 1e6 / nyears  # noqa: E731
    eu = ss.loc["Europe"]
    # gas from the world: 2400 (BE) + 3600 (GB) MWh; wind 1200 + 2400 MWh
    assert eu["molecules imports"] == pytest.approx(twh(6000))
    assert eu["molecules imports from modelled regions"] == pytest.approx(0.0)
    assert eu["molecules exports"] == pytest.approx(0.0)
    assert eu["electricity imports"] == pytest.approx(0.0)
    assert eu["electricity self-sufficiency [%]"] == pytest.approx(100.0)
    assert eu["primary self-sufficiency [%]"] == pytest.approx(100 * 3600 / (3600 + 6000))
    # the vector table keeps the regions of the caps only
    assert set(b.table().index.get_level_values("region")) == {"EU", "GB"}


def test_no_europe_row_when_one_region_holds_every_country():
    n = network()
    n.remove("GlobalConstraint", "import limit gas GB")
    n.global_constraints.loc["import limit gas EU", "carrier_attribute"] = "gas|EU:BE,GB"
    assert list(SupplyBalance(n).self_sufficiency().index) == ["EU"]


def test_mixed_flows_split_by_exporter_mix():
    """GB's gas: 3600 MWh fossil + 1200 MWh biomethane (25 % green); its 4800 MWh to BE
    are split by that yearly mix; BE (all fossil) sends nothing back."""
    n = network()
    n.add("Bus", "GB0 0 biogas", carrier="biogas", location="GB0 0")
    n.add("Link", "GB0 0 biogas to gas", bus0="GB0 0 biogas", bus1="GB0 0 gas",
          carrier="biogas to gas")
    n.links_t.p0["GB0 0 biogas to gas"] = 50.0
    n.links_t.p1["GB0 0 biogas to gas"] = -50.0
    t = SupplyBalance(n).table()
    twh = 1 / 1e6 / (24 / 8760)
    eu, gb = t.loc[("EU", "gas")], t.loc[("GB", "gas")]
    assert eu["of which green, inflow"] == pytest.approx(1200 * twh)
    assert gb["of which green, exports"] == pytest.approx(1200 * twh)
    assert gb["of which green, inflow"] == pytest.approx(0.0)
    assert pd.isna(t.loc[("EU", "H2"), "of which green, inflow"])  # not a mixed carrier


def test_transit_region_passes_on_its_inflow_mix():
    """GB makes only biomethane (1200 MWh) but receives 2400 MWh of fossil gas from BE:
    its mix is 1/3 green, so its exports are not counted all green."""
    n = network()
    n.generators_t.p["GB0 0 gas"] = 0.0
    n.add("Bus", "GB0 0 biogas", carrier="biogas", location="GB0 0")
    n.add("Link", "GB0 0 biogas to gas", bus0="GB0 0 biogas", bus1="GB0 0 gas",
          carrier="biogas to gas")
    n.add("Link", "BE-GB gas pipeline", bus0="BE0 0 gas", bus1="GB0 0 gas",
          carrier="gas pipeline")
    for name, p in (("GB0 0 biogas to gas", 50.0), ("BE-GB gas pipeline", 100.0)):
        n.links_t.p0[name] = p
        n.links_t.p1[name] = -p
    b = SupplyBalance(n)
    gb = next(r for r in b.regions if r.name == "GB")
    assert b.green_share("gas", gb) == pytest.approx(1200 / 3600)


def test_summary_of_which_rows_split_per_vector():
    """Molecules: the two "of which" rows get one line per fuel vector that sums back
    to them (user, 2026-12-07); electricity stays out of the split."""
    import re

    from pypsa2html.charts.supply_limits import _summary_table

    b = SupplyBalance(network())
    v = b.import_vectors()
    ss = b.self_sufficiency()
    for region in ("EU", "GB", "Europe"):
        fuels = v.loc[region].drop(index="electricity")
        assert fuels["inflow from modelled regions"].sum() == pytest.approx(
            ss.at[region, "molecules imports from modelled regions"])
        assert fuels["imports from outside the model"].sum() == pytest.approx(
            ss.at[region, "molecules imports from outside the model"])
    page = _summary_table({2040: b})
    lines = re.findall(r'<td class="p2h-indent3">([^<]+)</td>', page)
    # EU molecules: gas from GB and gas from the world market; GB: gas from the world
    assert lines.count("gas") >= 3 and "electricity" not in lines


def _with_domestic_molecules():
    """:func:`network` plus BE domestic gas production, biogas and electrolysis."""
    n = network()
    n.add("Bus", "BE0 0 biogas", carrier="biogas", country="BE", location="BE0 0")
    n.add("Bus", "BE0 0 H2", carrier="H2", country="BE", location="BE0 0")
    n.add("Generator", "BE0 0 gas production", bus="BE0 0 gas", carrier="gas production")
    n.add("Generator", "BE0 0 biogas", bus="BE0 0 biogas", carrier="biogas")
    n.add("Link", "BE0 0 H2 Electrolysis", bus0="BE0 0", bus1="BE0 0 H2",
          carrier="H2 Electrolysis")
    n.generators_t.p["BE0 0 gas production"] = 40.0
    n.generators_t.p["BE0 0 biogas"] = 10.0
    n.links_t.p0["BE0 0 H2 Electrolysis"] = 20.0
    n.links_t.p1["BE0 0 H2 Electrolysis"] = -14.0
    return n


def test_domestic_molecules_split_per_vector():
    """Domestic molecules per fuel vector (user, 2026-12-09), summing to the total."""
    b = SupplyBalance(_with_domestic_molecules())
    eu = next(r for r in b.regions if r.name == "EU")
    v = b.molecules_domestic_vectors(eu)
    nyears = 24 / 8760
    twh = lambda mw: mw * 24 / 1e6 / nyears  # noqa: E731
    assert v["gas"] == pytest.approx(twh(40))
    assert v["biogas"] == pytest.approx(twh(10))
    assert v["H2"] == pytest.approx(twh(14))
    assert v.sum() == pytest.approx(b.molecules_domestic(eu))


def test_summary_only_shown_regions_with_statistics_column():
    """Only the EU region (user, 2026-12-09), no primary-energy block, the statistics
    column first with its own self-sufficiency and per-vector lines."""
    from pypsa2html.charts.supply_limits import _summary_table

    b = SupplyBalance(_with_domestic_molecules())
    ref = pd.Series({
        "electricity domestic": 90.0, "electricity imports": 10.0,
        "electricity exports": 0.0,
        "molecules domestic": 50.0, "molecules domestic|gas": 30.0,
        "molecules domestic|biogas": 20.0, "molecules imports": 50.0,
        "molecules exports": 0.0,
    })
    page = _summary_table({2040: b}, ["EU"], {"EU": ref}, 2025, "statistics")
    assert "Primary energy" not in page
    assert ">GB<" not in page and "Europe (all" not in page
    assert "<th class=\"num\">2025 statistics</th><th class=\"num\">2040</th>" in page
    # electricity 90 / (90 + 10) and molecules 50 / (50 + 50)
    assert '<td class="num">90.0</td>' in page and '<td class="num">50.0</td>' in page
    assert '<td class="p2h-indent3">biogas</td>' in page
    assert '<td class="p2h-indent3">H2</td>' in page


def test_statistics_exports_to_the_world_count_in_their_self_sufficiency():
    """Exports to non-modelled countries exist in the statistics only: shown in their
    column (model columns "–") and deducted in their self-sufficiency."""
    from pypsa2html.charts.supply_limits import _ratio, _summary_table

    ref = pd.Series({"molecules domestic": 50.0, "molecules imports": 60.0,
                     "molecules exports": 0.0,
                     "molecules exports to non-modelled countries": 10.0})
    assert _ratio(ref, "molecules") == pytest.approx(50.0)
    page = _summary_table({2040: SupplyBalance(network())}, ["EU"], {"EU": ref}, 2025)
    assert "Exports to non-modelled countries" in page
    assert _summary_table({2040: SupplyBalance(network())}, ["EU"]).count(
        "non-modelled countries (statistics") == 0


def test_self_sufficiency_per_fuel_group():
    """Gas, oil, fossil fuels, hydrogen, ammonia and green molecules (user,
    2026-12-09, 2026-12-11). GB supplies 150 MW fossil gas, 50 MW biomethane and 20 MW of Sabatier
    gas, and sends 200 MW to BE at that mix (green 70/220, electrofuel 20/220)."""
    n = _with_domestic_molecules()
    n.add("Bus", "GB0 0 biogas", carrier="biogas", location="GB0 0")
    n.add("Bus", "GB0 0 H2", carrier="H2", country="GB", location="GB0 0")
    n.add("Link", "GB0 0 biogas to gas", bus0="GB0 0 biogas", bus1="GB0 0 gas",
          carrier="biogas to gas")
    n.add("Link", "GB0 0 Sabatier", bus0="GB0 0 H2", bus1="GB0 0 gas", carrier="Sabatier")
    for name, p in (("GB0 0 biogas to gas", 50.0), ("GB0 0 Sabatier", 20.0)):
        n.links_t.p0[name] = p
        n.links_t.p1[name] = -p
    ss = SupplyBalance(n).self_sufficiency()
    green, electro = 4800 * 70 / 220, 4800 * 20 / 220  # MWh of the GB -> BE flow
    # BE gas: 960 MWh produced, 2400 imported from the world, 4800 - green from GB
    assert ss.at["EU", "gas self-sufficiency [%]"] == pytest.approx(
        100 * 960 / (960 + 2400 + 4800 - green))
    assert ss.at["EU", "fossil fuels self-sufficiency [%]"] == pytest.approx(
        ss.at["EU", "gas self-sufficiency [%]"])
    assert pd.isna(ss.at["EU", "oil self-sufficiency [%]"])  # no oil at all
    assert ss.at["EU", "hydrogen self-sufficiency [%]"] == pytest.approx(100.0)
    assert pd.isna(ss.at["EU", "ammonia self-sufficiency [%]"])  # no NH3 at all
    # green molecules = H2 + NH3 only: BE's 336 MWh of electrolytic H2, no trade
    assert ss.at["EU", "green molecules self-sufficiency [%]"] == pytest.approx(100.0)
    assert electro > 0  # the Sabatier gas no longer counts in any group
    # Europe: no trade inside, only the world imports of fossil gas
    assert ss.at["Europe", "gas self-sufficiency [%]"] == pytest.approx(
        100 * 960 / (960 + 2400 + 3600))


def test_self_sufficiency_chart_draws_the_fuel_groups(monkeypatch):
    """One chart (user, 2026-12-11), only the regions of supply_regions (EU and all
    modelled countries, no single country); colour per carrier, line style per region."""
    from types import SimpleNamespace

    from pypsa2html.charts import supply_limits as charts

    b = SupplyBalance(_with_domestic_molecules())
    ctx = SimpleNamespace(_files={("supply_limits",): {2040: b}},
                          config=SimpleNamespace(features=SimpleNamespace(
                              supply_regions=["EU", "Europe"])))
    monkeypatch.setattr(charts.reference, "year", lambda ctx: None)  # no statistics
    fig = charts.self_sufficiency_regions(ctx, "EU", SimpleNamespace(unit="%"))
    names = [t.name for t in fig.data]
    assert "EU fossil gas" in names and "European primary energy" in names
    assert not any(n.startswith("GB ") for n in names)  # no single country
    assert "EU ammonia" not in names  # none made or traded: no line
    # one colour per carrier, the same in both regions; the region is the line style
    eu = {t.name[3:]: t for t in fig.data if t.name.startswith("EU ")}
    europe = {t.name[9:]: t for t in fig.data if t.name.startswith("European ")}
    assert len({t.line.color for t in eu.values()}) == len(eu)
    for label, line in eu.items():
        if label in europe:
            assert europe[label].line.color == line.line.color
            assert europe[label].line.dash != line.line.dash
    assert eu["fossil gas"].line.color == "#e05b09"  # the palette's gas colour
    assert {t.xaxis for t in fig.data} <= {None, "x"}  # a single chart, no panels


def test_statistics_point_of_a_fuel_group():
    """Fossil fuels from the per-vector statistics rows (gas + oil), exports to the
    world deducted; no statistic of ammonia; primary from its own rows."""
    from pypsa2html.charts.supply_limits import _ratio

    rows = pd.Series({
        "molecules domestic|gas": 10.0, "molecules imports|gas": 90.0,
        "molecules exports|gas": 5.0, "molecules exports to non-modelled countries|gas": 5.0,
        "molecules domestic|oil": 20.0, "molecules imports|oil": 80.0,
    })
    assert _ratio(rows, "fossil fuels") == pytest.approx(100 * 30 / (30 + 170 - 10))
    assert pd.isna(_ratio(rows, "ammonia"))
    primary = pd.Series({"primary domestic": 40.0, "primary imports": 70.0,
                         "primary exports": 10.0})
    assert _ratio(primary, "primary") == pytest.approx(40.0)


def test_statistics_year_is_the_first_point_of_each_line(monkeypatch):
    """No separate diamond (user, 2026-12-10): the statistics year starts the line and
    the figure is marked for the grey "statistics" band."""
    from types import SimpleNamespace

    from pypsa2html import reference
    from pypsa2html.charts import supply_limits as charts

    b = SupplyBalance(_with_domestic_molecules())
    ctx = SimpleNamespace(_files={("supply_limits",): {2040: b}},
                          config=SimpleNamespace(features=SimpleNamespace(
                              supply_regions=["EU"])))
    monkeypatch.setattr(charts.reference, "year", lambda ctx: 2025)
    monkeypatch.setattr(charts.reference, "label", lambda ctx: "statistics")
    monkeypatch.setattr(charts, "_reference", lambda ctx, regions: {"EU": pd.Series({
        "primary domestic": 90.0, "primary imports": 10.0,
        "primary exports": 0.0, "molecules domestic|gas": 10.0,
        "molecules imports|gas": 90.0})})
    fig = charts.self_sufficiency_regions(ctx, "EU", SimpleNamespace(unit="%"))
    lines = {t.name: t for t in fig.data}
    assert not any("statistics" in name for name in lines)
    assert list(lines["EU fossil gas"].x) == [2025, 2040]
    assert lines["EU fossil gas"].y[0] == pytest.approx(10.0)
    assert lines["EU primary energy"].y[0] == pytest.approx(90.0)
    assert list(lines["EU hydrogen (electrolytic)"].x) == [2040]  # no statistic
    assert reference.take_used(ctx) == {charts.REFERENCE_TABLE}


def test_market_rule_info_icon_only_with_its_statistics(monkeypatch):
    """The oil / coal methodology is an info icon with bullets (user, 2026-12-11, as
    the capture lines of the key figures) on the oil and coal lines of the inflow from
    modelled regions, when the statistics follow the model's market rule."""
    from types import SimpleNamespace

    from pypsa2html.charts import supply_limits as charts

    ctx = SimpleNamespace(_files={})
    monkeypatch.setattr(charts.reference, "sources", lambda ctx, node, keys: [
        "split by partner; oil and coal with the model's market rule (...)"])
    info = charts._market_rule_info(ctx, ["EU"])
    assert set(info) == {("imports from modelled regions", "oil"),
                         ("imports from modelled regions", "coal")}
    icon = info[("imports from modelled regions", "oil")]
    assert 'class="p2h-info"' in icon and icon.count("<li>") == len(charts.MARKET_RULE_BULLETS)
    rows = charts._vector_rows(pd.DataFrame({"2040": {"oil": 5.0, "gas": 3.0}}),
                               {"oil": icon})
    assert "p2h-info" in rows[0] and "p2h-info" not in rows[1]
    monkeypatch.setattr(charts.reference, "sources", lambda ctx, node, keys: [
        "split by partner"])
    assert charts._market_rule_info(ctx, ["EU"]) == {}


def test_primary_production_counts_ambient_heat():
    """Eurostat counts the ambient heat of heat pumps (RA600) as primary production."""
    n = network()
    n.add("Bus", "BE0 0 heat", carrier="rural heat", country="BE", location="BE0 0")
    n.add("Link", "BE0 0 rural air heat pump", bus0="BE0 0", bus1="BE0 0 heat",
          carrier="rural air heat pump")
    n.links_t.p0["BE0 0 rural air heat pump"] = 10.0
    n.links_t.p1["BE0 0 rural air heat pump"] = -30.0
    b = SupplyBalance(n)
    eu = next(r for r in b.regions if r.name == "EU")
    twh = 20 * 24 / 1e6 / (24 / 8760)
    assert b.ambient_heat(eu) == pytest.approx(twh)
    n2 = network()
    assert b.domestic(eu) - SupplyBalance(n2).domestic(eu) == pytest.approx(twh)


def test_tables_and_chart_have_their_own_regions(monkeypatch):
    """CAN reports (user, 2026-12-11): the imports section shows the EU only
    (``supply_regions``), the chart EU and all modelled countries
    (``self_sufficiency_regions``); unset, the chart follows ``supply_regions``."""
    from types import SimpleNamespace

    from pypsa2html.charts import supply_limits as charts

    b = SupplyBalance(_with_domestic_molecules())
    features = SimpleNamespace(supply_regions=["EU"],
                               self_sufficiency_regions=["EU", "Europe"])
    ctx = SimpleNamespace(_files={("supply_limits",): {2040: b}},
                          config=SimpleNamespace(features=features))
    monkeypatch.setattr(charts.reference, "year", lambda ctx: None)
    regions = ["EU", "GB", "Europe"]
    assert charts._shown(ctx, regions) == ["EU"]
    assert charts._shown(ctx, regions, "self_sufficiency_regions") == ["EU", "Europe"]
    fig = charts.self_sufficiency_regions(ctx, "EU", SimpleNamespace(unit="%"))
    assert {t.name.split(" ")[0] for t in fig.data} == {"EU", "European"}
    features.self_sufficiency_regions = None
    assert charts._shown(ctx, regions, "self_sufficiency_regions") == ["EU"]


def _with_gas_caps(be=100.0, gb=260.0):
    """Caps on the gas production of BE and GB, mean MW over the 24 h."""
    n = network()
    for ct, mw in (("BE", be), ("GB", gb)):
        n.add("GlobalConstraint", f"domestic limit gas {ct}", type="domestic_limit",
              carrier_attribute=f"gas|{ct}", constant=24 * mw, sense="<=", mu=0.0)
    return n


def test_fossil_gas_origin_in_merit_order():
    # model: BE burns 300 MW (100 world + 200 from GB), GB's own balance is -50 MW -> 0
    mw = 8760 / 1e6
    b = SupplyBalance(_with_gas_caps())
    o = b.gas_origin()
    assert o["EU"]["domestic"] == pytest.approx(100 * mw)  # own production first
    assert o["EU"]["inflow"] + o["EU"]["world"] == pytest.approx(200 * mw)
    assert o["EU"]["inflow"] == pytest.approx(min(200 * mw, o["GB"]["surplus"]))
    assert o["GB"]["domestic"] <= 260 * mw + 1e-9
    total = sum(o[r][k] for r in ("EU", "GB") for k in ("domestic", "world"))
    assert total == pytest.approx(o["Europe"]["domestic"] + o["Europe"]["world"])
    ss = b.self_sufficiency().loc["EU"]
    assert ss["gas domestic"] == pytest.approx(100 * mw)
    assert ss["gas domestic"] + ss["gas imports"] - ss["gas exports"] == pytest.approx(300 * mw)
    # latest EU caps instead of the run's
    assert SupplyBalance(_with_gas_caps(), eu_gas=1e3).gas_origin()["EU"]["world"] == 0.0


def test_no_gas_caps_keeps_the_model_flows():
    assert SupplyBalance(network()).gas_origin() == {}
