"""Share of energy from renewable sources in gross final energy consumption.

The Eurostat SHARES method (Renewable Energy Directive (EU) 2018/2001 as amended by
(EU) 2023/2413, Art. 7; Eurostat "SHARES Tool 2025 Manual", 22/10/2026, sections 4-7)
applied to one node's energy-flow graph (:mod:`pypsa2html.indicators`), per horizon:

    share = (RES-E + renewable final non-electric energy) / GFCoE

* RES-E: renewable electricity generated in the node (wind, solar, hydro, marine,
  geothermal, biomass, biogas, renewable waste; gas- and hydrogen-fired output at the
  renewable share of that fuel), minus the electricity used to produce hydrogen and
  e-fuels (electrolysis with its losses, Haber-Bosch, methanolisation: Art. 7(1)-(2),
  manual 4.1). Batteries and pumped storage are not generation. Imports are not counted
  in the numerator. No normalisation of wind and hydro: one weather year.
* Renewable final non-electric energy, each final carrier at its renewable share:
  solid biomass, solar thermal and ambient heat (heat pumps) count fully; network heat
  at the share of renewable inputs to district heating (biomass, biogas, renewable
  waste, solar thermal, geothermal, the ambient heat of central heat pumps; hydrogen and
  gas at their own shares; heat from electricity is not renewable heat, its renewable
  electricity is in RES-E); gas, liquids, hydrogen, methanol and ammonia at the
  renewable share of their supply. Hydrogen from electrolysis and the fuels made from it
  (RFNBOs) are renewable at the node's RES-E share and counted where consumed (manual
  4.1, 7). Imports from outside the model of biomethane, synthetic methane, synthetic
  liquids, hydrogen, methanol and ammonia count as renewable; imports from other
  modelled regions and draws on the EU-wide pools at the study-wide share.
* GFCoE: final consumption for energy purposes (non-energy use excluded, with the
  ammonia and methanol of industry, which are feedstock), electricity
  at its gross final consumption (generation without storage discharge + imports -
  exports - electricity for hydrogen, e-fuels and district heating: final use plus
  network and storage losses and the energy branch's own use), network heat with
  its losses, ambient heat of heat pumps included (manual 7). International maritime:
  only its renewable fuels (manual 7). Aviation (domestic and international) is counted
  for at most 6.18 % of GFCoE (Art. 7(5), manual 7.2); the renewable aviation fuel stays
  in the numerator. No multipliers (manual 7).

"Clean energy" variant (``nuclear=True``; not a SHARES indicator): the same calculation
with nuclear electricity as an eligible source, so hydrogen and e-fuels are credited at
the renewable + nuclear share of electricity. The denominators do not change.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from .indicators import column, for_node

logger = logging.getLogger(__name__)

AVIATION_CAP = 0.0618

#: Renewable sources of electricity (flow-graph primary nodes into ``elc_se``)
_RES_ELECTRICITY = ("spv_pe", "eon_pe", "eof_pe", "win_pe", "hdr_pe", "enm_pe", "ght_pe",
                    "enc_pe", "bgl_pe", "wst_ren_pe", "sth_pe")
#: Nuclear electricity, eligible in the "clean energy" variant only
_NUCLEAR = ("ura_pe",)
#: Inputs to district heating that are renewable heat
_RES_HEAT = ("enc_pe", "bgl_pe", "wst_ren_pe", "sth_pe", "ght_pe")
#: Final carriers counted fully renewable / never renewable
_FULLY_RENEWABLE = ("enc_fe", "sth_fe", "pac_fe")
_ELECTRIC = ("elc_fe", "bev_fe")
#: Sectors excluded from GFCoE (non-energy use) or treated apart
_NON_ENERGY = ("neind",)
_AVIATION = "avi"
_MARITIME = "wati"
#: Final flows that are feedstock (non-energy use in the energy balance) although the
#: flow graph books them on industry: ammonia (fertilisers) and methanol (chemicals) of
#: PyPSA-Eur's industry demand
FEEDSTOCK = (("amm_fe", "ind"), ("met_fe", "ind"))
#: Electricity used to produce hydrogen and e-fuels (deducted, manual 4.1)
_RFNBO_ELECTRICITY = (("elc_se", "hyd_se", "rr"), ("elc_se", "per", "rr"),
                      ("elc_se", "hbn", ""), ("elc_se", "mtn", ""))


def _flows_by(flows: pd.DataFrame, *, source=None, target=None, kind=None) -> pd.Series:
    """Sum of the flows matching ``source`` / ``target`` / ``kind`` (None = any)."""
    cols = flows.columns
    mask = np.ones(len(cols), dtype=bool)
    for level, value in (("Source", source), ("Target", target), ("Type", kind)):
        if value is None:
            continue
        values = value if isinstance(value, (tuple, list, set)) else (value,)
        mask &= np.asarray(cols.get_level_values(level).isin(values))
    if not mask.any():
        return pd.Series(0.0, index=flows.index)
    return flows.loc[:, mask].apply(pd.to_numeric, errors="coerce").fillna(0.0).sum(axis=1)


def _ratio(num: pd.Series, den: pd.Series) -> pd.Series:
    return (num / den.where(den.abs() > 1e-9)).clip(lower=0.0, upper=1.0).fillna(0.0)


def _central_heat_pump_ambient(ctx, node: str, years) -> pd.Series:
    """Ambient heat of central (district-heating) heat pumps [TWh/a] from the network:
    heat output minus electricity input. The flow graph books most of their output on
    the electricity -> district heat edge."""
    out = {}
    for year in years:
        horizon = next((h for h in getattr(ctx, "horizons", []) if int(h) == int(year)), None)
        n = ctx.networks[horizon] if horizon is not None and hasattr(ctx, "networks") else None
        if n is None:
            out[year] = 0.0
            continue
        links = n.links
        index = ctx.component_index(horizon, "links", node)
        rows = links.loc[links.index.intersection(index)]
        rows = rows.loc[rows.carrier.str.contains("central") & rows.carrier.str.contains("heat pump")]
        if rows.empty:
            out[year] = 0.0
            continue
        w = n.snapshot_weightings.generators
        p0 = n.links_t.p0.reindex(columns=rows.index, fill_value=0.0).mul(w, axis=0).sum()
        p1 = n.links_t.p1.reindex(columns=rows.index, fill_value=0.0).mul(w, axis=0).sum()
        nyears = float(w.sum()) / 8760.0
        out[year] = float((-p1 - p0).clip(lower=0.0).sum()) / 1e6 / nyears
    return pd.Series(out, dtype=float).reindex(years).fillna(0.0)


def carrier_shares(flows: pd.DataFrame, study: dict[str, pd.Series] | None,
                   central_ambient: pd.Series, nuclear: bool = False) -> dict[str, pd.Series]:
    """Renewable share (0-1) of electricity (RES-E) and of each final carrier;
    ``nuclear``: nuclear electricity counted with the renewable one."""
    f = flows
    idx = f.index
    one = pd.Series(1.0, index=idx)
    pooled = study or {}

    def study_share(key: str) -> pd.Series:
        return pooled.get(key, pd.Series(0.0, index=idx)).reindex(idx).fillna(0.0)

    # electricity: gross generation without storage, RFNBO electricity, RES-E
    into_elc = f.loc[:, f.columns.get_level_values("Target") == "elc_se"]
    sources = into_elc.columns.get_level_values("Source")
    generation = into_elc.loc[:, ~sources.isin(["batt_se", "imp", "eupi"])]
    imports = _flows_by(f, source=("imp", "eupi"), target="elc_se")
    exports = _flows_by(f, source="elc_se", target=("exp", "eupe"))
    rfnbo_elc = sum(column(f, key) for key in _RFNBO_ELECTRICITY)
    res_direct = _flows_by(f, source=_RES_ELECTRICITY + (_NUCLEAR if nuclear else ()),
                           target="elc_se")
    gas_elc = _flows_by(f, source="gaz_se", target="elc_se")
    h2_elc = _flows_by(f, source="hyd_se", target="elc_se")
    gross = generation.apply(pd.to_numeric, errors="coerce").fillna(0.0).sum(axis=1)

    shares = {"elc": pd.Series(0.0, index=idx), "gaz": pd.Series(0.0, index=idx),
              "hyd": pd.Series(0.0, index=idx)}
    for _ in range(4):  # gas <-> hydrogen <-> electricity loops are small: iterate
        res_e = (res_direct + gas_elc * shares["gaz"] + h2_elc * shares["hyd"]
                 - rfnbo_elc).clip(lower=0.0)
        den_e = gross + imports - exports - rfnbo_elc
        shares["elc"] = _ratio(res_e, den_e)
        # hydrogen: electrolysis at RES-E, SMR at the gas share, imports
        h2_in = {
            "elc": _flows_by(f, source="elc_se", target="hyd_se"),
            "gas": _flows_by(f, source="gaz_se", target="hyd_se"),
            "world": _flows_by(f, source="imp", target="hyd_se", kind=("", "nan")),
            "mod": _flows_by(f, source="imp", target="hyd_se", kind="mod"),
        }
        total = sum(h2_in.values())
        ren = (h2_in["elc"] * shares["elc"] + h2_in["gas"] * shares["gaz"] + h2_in["world"]
               + h2_in["mod"] * (study_share("hyd") if study is not None else one))
        shares["hyd"] = _ratio(ren, total)
        # gas grid
        g_ren = (_flows_by(f, source=("bgl_pe", "enc_pe"), target="gaz_se")
                 + _flows_by(f, source="imp", target="gaz_se", kind=("syn", "bio"))
                 + _flows_by(f, source="hyd_se", target="gaz_se") * shares["hyd"]
                 + _flows_by(f, source=("imp", "eupi"), target="gaz_se", kind=("", "nan"))
                 * study_share("gaz"))
        g_total = _flows_by(f, target="gaz_se") - _flows_by(f, source="gaz_se", target="gaz_se")
        shares["gaz"] = _ratio(g_ren, g_total)

    def mix(target: str, renewable: pd.Series) -> pd.Series:
        return _ratio(renewable, _flows_by(f, target=target))

    h2 = shares["hyd"]
    pool_liq = study_share("pet") if study is not None else pd.Series(0.0, index=idx)
    shares["pet"] = mix("pet_fe",
                        _flows_by(f, source=("ebf", "enc_pe", "oth_pe"), target="pet_fe")
                        + _flows_by(f, source="imp", target="pet_fe")
                        + _flows_by(f, source="hyd_se", target="pet_fe") * h2
                        + _flows_by(f, source="eupi", target="pet_fe") * pool_liq)
    shares["lqf"] = shares["pet"]
    shares["met"] = mix("met_fe",
                        _flows_by(f, source="enc_pe", target="met_fe")
                        + _flows_by(f, source="mtn", target="met_fe") * h2
                        + _flows_by(f, source="imp", target="met_fe", kind=("", "nan"))
                        + _flows_by(f, source=("imp", "eupi"), target="met_fe", kind="mod")
                        * study_share("met")
                        + _flows_by(f, source="eupi", target="met_fe", kind=("", "nan"))
                        * study_share("met"))
    shares["amm"] = mix("amm_fe",
                        _flows_by(f, source="hbn", target="amm_fe") * h2
                        + _flows_by(f, source="imp", target="amm_fe", kind=("", "nan"))
                        + _flows_by(f, source="imp", target="amm_fe", kind="mod")
                        * study_share("amm"))
    # district heat: renewable inputs over all inputs except storage
    heat_in = _flows_by(f, target="vap_se") - _flows_by(f, source="tes_se", target="vap_se")
    heat_ren = (_flows_by(f, source=_RES_HEAT, target="vap_se")
                + central_ambient.reindex(idx).fillna(0.0)
                + _flows_by(f, source="hyd_se", target="vap_se") * h2
                + _flows_by(f, source="gaz_se", target="vap_se") * shares["gaz"])
    shares["vap"] = _ratio(heat_ren, heat_in)
    shares["cms"] = pd.Series(0.0, index=idx)
    # bookkeeping for the indicator
    shares["_res_e"] = (res_direct + gas_elc * shares["gaz"] + h2_elc * shares["hyd"]
                        - rfnbo_elc).clip(lower=0.0)
    # RES-E as reported (Eurostat): not capped at 100 % in a net exporter
    den_e = gross + imports - exports - rfnbo_elc
    shares["_res_e_share"] = (shares["_res_e"] / den_e.where(den_e > 1e-9)).fillna(0.0)
    shares["_elc_gfc"] = (gross + imports - exports - rfnbo_elc
                          - _flows_by(f, source="elc_se", target="vap_se"))
    shares["_heat_losses"] = (_flows_by(f, source=("vap_se", "tes_se"), target="per"))
    return shares


def _share_of_final(code: str, shares) -> pd.Series | None:
    if code in _FULLY_RENEWABLE:
        return None  # 1
    return shares.get(code.split("_")[0])


def renewable_share(ctx, node: str, nuclear: bool = False) -> pd.DataFrame | None:
    """Per horizon: ``overall`` and ``electricity`` shares [%], and the terms [TWh/a]
    (``numerator``, ``GFCoE``, ``aviation counted``). ``nuclear``: the "clean energy" variant."""
    data = for_node(ctx, node)
    if data is None or data.flows.empty:
        return None
    study_code = getattr(getattr(ctx, "nodes", None), "aggregate_code", None)
    study = None
    if study_code and study_code != node:
        study_data = for_node(ctx, study_code)
        if study_data is not None:
            amb = _central_heat_pump_ambient(ctx, study_code, list(study_data.flows.index))
            study = carrier_shares(study_data.flows, None, amb, nuclear)
    f = data.flows
    amb = _central_heat_pump_ambient(ctx, node, list(f.index))
    shares = carrier_shares(f, study, amb, nuclear)
    idx = f.index

    finals = ctx.taxonomy.codes_of_type("FINAL_ENERGIES")
    sectors = [s for s in ctx.taxonomy.codes_of_type("DEMAND_SECTORS") if s not in _NON_ENERGY]
    numerator = shares["_res_e"].copy()
    gfcoe = shares["_elc_gfc"].clip(lower=0.0) + shares["_heat_losses"]
    numerator = numerator + shares["_heat_losses"] * shares["vap"]
    aviation = pd.Series(0.0, index=idx)
    for code in finals:
        to_sectors = {s: _flows_by(f, source=code, target=s) for s in sectors}
        share = _share_of_final(code, shares)
        r = pd.Series(1.0, index=idx) if share is None else share
        if code in _ELECTRIC:
            aviation = aviation + to_sectors.get(_AVIATION, 0.0)
            continue  # in the electricity GFC; renewable part in RES-E
        for sector, value in to_sectors.items():
            if (code, sector) in FEEDSTOCK:
                continue
            renewable = value * r
            if sector == _MARITIME:
                gfcoe = gfcoe + renewable  # only renewable fuels of maritime bunkers
            elif sector == _AVIATION:
                aviation = aviation + value
            else:
                gfcoe = gfcoe + value
            numerator = numerator + renewable
    # aviation cap: counted aviation = min(aviation, 6.18 % of the adjusted GFCoE)
    rest = gfcoe - _flows_by(f, source=_ELECTRIC, target=_AVIATION)
    capped = np.minimum(aviation, AVIATION_CAP / (1 - AVIATION_CAP) * rest.clip(lower=0.0))
    gfcoe_adj = rest + capped
    out = pd.DataFrame({
        "overall": 100 * _ratio(numerator, gfcoe_adj),
        "electricity": 100 * shares["_res_e_share"],
        "numerator": numerator,
        "GFCoE": gfcoe_adj,
        "aviation counted": capped,
        "aviation": aviation,
    }, index=idx)
    return out
