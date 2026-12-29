"""Every number of the modern report, per region, from the solved networks.

Reads through the pypsa2html extractors (:mod:`pypsa2html.indicators` for final energy,
emissions and the Sankeys, :mod:`pypsa2html.res_share` for the renewable shares,
:mod:`pypsa2html.extract.heat` for building heat), plus :func:`fleet` here for installed
capacities and their yearly output. The statistics year (``model.reference`` of the
config, a long CSV ``node, table, row, year, value, unit, source``) is put in front of a
series whenever the file has it; a series without a statistic starts at the first horizon.

Output, one JSON per region: ``meta`` (run, region, years) and ``charts`` (``id ->`` chart
spec, see ``docs/MODERN_REPORT.md``). No HTML here: :mod:`.render` draws the pages.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from .. import indicators, reference
from . import SCHEMA

logger = logging.getLogger(__name__)

# -- regions ------------------------------------------------------------------

#: EU member states (ISO 3166 alpha-2; Greece as GR, the code PyPSA-Eur uses). The EU page
#: is made when all of them are modelled; Malta and Cyprus may be missing (PyPSA-Eur has
#: no network for them).
EU27 = ("AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE",
        "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE")
EU_OPTIONAL = ("MT", "CY")

COUNTRY_NAMES = {
    "AL": "Albania", "AT": "Austria", "BA": "Bosnia and Herzegovina", "BE": "Belgium",
    "BG": "Bulgaria", "CH": "Switzerland", "CY": "Cyprus", "CZ": "Czechia", "DE": "Germany",
    "DK": "Denmark", "EE": "Estonia", "ES": "Spain", "FI": "Finland", "FR": "France",
    "GB": "United Kingdom", "GR": "Greece", "HR": "Croatia", "HU": "Hungary", "IE": "Ireland",
    "IT": "Italy", "LT": "Lithuania", "LU": "Luxembourg", "LV": "Latvia", "ME": "Montenegro",
    "MK": "North Macedonia", "MT": "Malta", "NL": "Netherlands", "NO": "Norway",
    "PL": "Poland", "PT": "Portugal", "RO": "Romania", "RS": "Serbia", "SE": "Sweden",
    "SI": "Slovenia", "SK": "Slovakia", "XK": "Kosovo", "UA": "Ukraine", "MD": "Moldova",
}


def country_groups(network) -> dict[str, list[str]]:
    """``country -> locations`` from the ``country`` and ``location`` columns of the buses
    (PyPSA-Eur writes both)."""
    buses = network.buses
    if "country" not in buses.columns:
        return {}
    loc = buses["location"] if "location" in buses.columns else pd.Series(buses.index, buses.index)
    ac = buses.loc[buses["carrier"].astype(str) == "AC"]
    pairs = pd.DataFrame({"country": ac["country"].astype(str), "location": loc.reindex(ac.index)})
    pairs = pairs.loc[pairs["country"].str.fullmatch(r"[A-Z]{2}")].drop_duplicates()
    return {c: sorted(g["location"].astype(str)) for c, g in pairs.groupby("country")}


def node_overrides(network, config_nodes) -> dict:
    """Config overrides that give pypsa2html one group per country, ``EU`` when every member
    is modelled, and the study-wide aggregate. Groups already in the config are kept."""
    groups = country_groups(network)
    have = {str(getattr(g, "code", g.get("code") if isinstance(g, dict) else g))
            for g in (getattr(config_nodes, "groups", None) or [])}
    out = []
    for country, locations in groups.items():
        if country not in have:
            out.append({"code": country, "label": COUNTRY_NAMES.get(country, country),
                        "members": locations})
    missing = [c for c in EU27 if c not in groups and c not in EU_OPTIONAL]
    if not missing and "EU" not in have:
        members = sorted({loc for c in EU27 for loc in groups.get(c, [])})
        out.append({"code": "EU", "label": "European Union", "members": members})
    return {"groups": out}


def regions(ctx) -> list[dict]:
    """The pages: EU first (if modelled), then the whole region, then the countries A-Z."""
    nodes = {n.code: n for n in ctx.nodes}
    study = ctx.nodes.aggregate_code
    out = []
    if "EU" in nodes:
        out.append({"code": "EU", "label": "European Union", "kind": "eu"})
    if study:
        out.append({"code": study, "label": "All modelled countries", "kind": "all"})
    countries = sorted(c for c in nodes if re.fullmatch(r"[A-Z]{2}", c) and c != "EU"
                       and nodes[c].aggregate)
    for c in countries:
        out.append({"code": c, "label": COUNTRY_NAMES.get(c, nodes[c].label), "kind": "country"})
    return out


# -- display names and colours -----------------------------------------------

#: final-energy carriers (pypsa2html ``FINAL_ENERGIES`` codes): label, colour. EV charging
#: (``bev_fe``) is folded into electricity. Unknown codes keep the taxonomy's.
CARRIERS = {
    "elc_fe": ("Electricity", "#2f6fb5"),
    "gaz_fe": ("Gas", "#e05b09"),
    "pet_fe": ("Oil products", "#808080"),
    "lqf_fe": ("Liquid motor fuels", "#a6a6a6"),
    "hyd_fe": ("Hydrogen", "#bf13a0"),
    "amm_fe": ("Ammonia", "#46caf0"),
    "met_fe": ("Methanol", "#468c8b"),
    "enc_fe": ("Solid biomass", "#baa741"),
    "cms_fe": ("Coal", "#545454"),
    "vap_fe": ("District heat and steam", "#d15959"),
    "sth_fe": ("Solar thermal", "#ffbf2b"),
    "pac_fe": ("Ambient heat (heat pumps)", "#2fb537"),
}
FOLD_CARRIERS = {"bev_fe": "elc_fe"}
AMBIENT = "pac_fe"
ELECTRICITY = "elc_fe"

#: demand sectors (``DEMAND_SECTORS`` codes): label, colour
SECTORS = {
    "res": ("Residential and tertiary", "#d1495b"),
    "ter": ("Tertiary", "#ea80a8"),
    "ind": ("Industry: energy use", "#edae49"),
    "neind": ("Industry: feedstock (non-energy)", "#b9b0a2"),
    "tra": ("Road transport", "#00798c"),
    "ras": ("Rail", "#82cbb2"),
    "avi": ("Aviation", "#ffb07c"),
    "wati": ("Shipping", "#5a4fa3"),
    "agr": ("Agriculture", "#11875d"),
    "ens": ("Energy sector own use", "#813411"),
}

#: CO2 by sector (``GHG_SECTORS`` codes): label, colour
GHG = {
    "elc_vap_ghg": ("Power and heat plants", "#e05b09"),
    "ens_ghg": ("Other energy industries", "#813411"),
    "ind_ghg": ("Industry: fuel combustion", "#edae49"),
    "indnes_ghg": ("Industry: processes", "#b9b0a2"),
    "res_ghg": ("Buildings", "#d1495b"),
    "tra_ghg": ("Domestic transport", "#00798c"),
    "avi_ghg": ("Aviation", "#ffb07c"),
    "wati_ghg": ("Shipping", "#5a4fa3"),
    "agr_ghg": ("Agriculture: fuel combustion", "#11875d"),
    "agh_ghg": ("Agriculture: other", "#7fb77e"),
    "lufnes_ghg": ("Land use and forestry", "#82cbb2"),
    "bnr_ghg": ("Biogenic carbon kept out of the air", "#2a9d8f"),
    "dac_ghg": ("Direct air capture", "#ff8fab"),
    "cni_ghg": ("Carbon-neutral imports", "#a8d5a2"),
}


def _style(table: dict, ctx, code: str) -> tuple[str, str]:
    if code in table:
        return table[code]
    tax = ctx.taxonomy
    label = re.sub(r"\s+", " ", str(tax.label(code))).strip()
    return label, str(tax.colors.get(code, "#999999"))


# -- chart specs --------------------------------------------------------------

def _clean(v) -> float | None:
    if v is None:
        return None
    v = float(v)
    return None if not math.isfinite(v) else round(v, 4)


def series(name: str, color: str, values, years, **extra) -> dict:
    """One series of a chart: values aligned on ``years`` (``None`` = no value)."""
    vals = [_clean(values.get(y)) if hasattr(values, "get") else None for y in years]
    return {"name": name, "color": color, "values": vals, **extra}


def chart(cid, title, unit, kind, years, items, *, note="", info="", stats=None, **extra):
    """A chart spec. ``kind``: ``mix`` (stacked area over the years, or a pie of one
    year), ``lines``, ``bars``, ``panels``, ``sankey``, ``cube``, ``heat``, ``kpis``."""
    return {"id": cid, "title": title, "unit": unit, "kind": kind, "years": list(years),
            "stats": stats, "series": items, "note": note, "info": info, **extra}


def _year_index(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    frame.index = [int(i) for i in frame.index]
    return frame.sort_index()


# -- final energy -------------------------------------------------------------

def final_energy_cube(ctx, node: str, data) -> tuple[list[int], dict] | None:
    """``{year: {sector: {carrier: TWh}}}``, the statistics year first when the
    statistics have the matrix (``indicator.fec_matrix``, rows ``carrier>sector``)."""
    cube: dict[int, dict[str, dict[str, float]]] = {}
    for sector, frame in data.fec_by_carrier.items():
        frame = _year_index(frame)
        for year, row in frame.iterrows():
            for carrier, value in row.items():
                carrier = FOLD_CARRIERS.get(carrier, carrier)
                if abs(value) > 1e-6:
                    cell = cube.setdefault(year, {}).setdefault(sector, {})
                    cell[carrier] = cell.get(carrier, 0.0) + float(value)
    ref_year = reference.year(ctx)
    ref = reference.values(ctx, node, "indicator.fec_matrix")
    if ref_year is not None and ref is not None:
        for key, value in ref.items():
            carrier, _, sector = str(key).partition(">")
            carrier = FOLD_CARRIERS.get(carrier, carrier)
            if abs(value) > 1e-6:
                cell = cube.setdefault(ref_year, {}).setdefault(sector, {})
                cell[carrier] = cell.get(carrier, 0.0) + float(value)
    if not cube:
        return None
    return sorted(cube), cube


def final_energy_charts(ctx, node, data, years_all):
    out = {}
    got = final_energy_cube(ctx, node, data)
    if got is None:
        return out
    years, cube = got
    sectors = sorted({s for y in cube.values() for s in y})
    carriers = sorted({c for y in cube.values() for s in y.values() for c in s})
    values = [[[_clean(cube.get(y, {}).get(s, {}).get(c, 0.0)) for c in carriers]
               for s in sectors] for y in years]
    stats = reference.year(ctx) if reference.year(ctx) in years else None
    out["fe_cube"] = chart(
        "fe_cube", "Final energy demand", "TWh", "cube", years, [], stats=stats,
        sectors=[{"code": s, "name": _style(SECTORS, ctx, s)[0],
                  "color": _style(SECTORS, ctx, s)[1]} for s in sectors],
        carriers=[{"code": c, "name": _style(CARRIERS, ctx, c)[0],
                   "color": _style(CARRIERS, ctx, c)[1], "ambient": c == AMBIENT}
                  for c in carriers],
        cube=values,
        note=("Final energy delivered to each sector. Electricity includes the charging of "
              "electric vehicles. Ambient heat drawn by heat pumps is not final energy in "
              "Eurostat's balances: it is left out unless you tick the box. Industry "
              "feedstock (non-energy use: naphtha, ammonia and methanol for chemicals) is "
              "shown as its own sector; Eurostat's final energy consumption leaves it out."
              + (f" {stats}: Eurostat energy balances." if stats else "")),
    )
    # electricity in final energy, per sector
    elec = {y: {s: cube.get(y, {}).get(s, {}).get(ELECTRICITY, 0.0) for s in sectors}
            for y in years}
    items = [series(_style(SECTORS, ctx, s)[0], _style(SECTORS, ctx, s)[1],
                    {y: elec[y][s] for y in years}, years)
             for s in sectors if any(elec[y][s] > 1e-3 for y in years)]
    if items:
        out["el_final"] = chart(
            "el_final", "Electricity in final energy use, by sector", "TWh", "mix", years,
            items, stats=stats,
            note="Electricity delivered to final users, electric-vehicle charging included "
                 "(in road transport). Electricity used to make hydrogen, e-fuels or district "
                 "heat is not final use: it is in the electricity supply chart, not here.")
        share = []
        for s in sectors:
            vals = {}
            for y in years:
                row = cube.get(y, {}).get(s, {})
                total = sum(v for c, v in row.items() if c != AMBIENT)
                if s != "neind" and total > 0.05:
                    vals[y] = 100 * row.get(ELECTRICITY, 0.0) / total
            if vals and max(vals.values()) > 0.5:
                share.append(series(_style(SECTORS, ctx, s)[0], _style(SECTORS, ctx, s)[1],
                                    vals, years))
        tot = {}
        for y in years:
            rows = [r for s, r in cube.get(y, {}).items() if s != "neind"]
            total = sum(v for r in rows for c, v in r.items() if c != AMBIENT)
            if total > 0:
                tot[y] = 100 * sum(r.get(ELECTRICITY, 0.0) for r in rows) / total
        if tot:
            share.append(series("All sectors", "#1d2b2a", tot, years, width=4))
        out["el_share_sector"] = chart(
            "el_share_sector", "Share of electricity in each sector's final energy", "%",
            "lines", years, share, stats=stats,
            note="Electricity (EV charging included) over the sector's final energy, "
                 "without ambient heat and without feedstock (non-energy use).")
    return out


# -- electricity ---------------------------------------------------------------

def electricity_charts(ctx, node, years_all):
    from ..charts.keyfigures import _MIX_GROUPS, _MIX_IMPORT, _MIX_OTHER, electricity_mix_table
    from ..res_share import renewable_share

    out = {}
    stats_year = reference.year(ctx)
    table = renewable_share(ctx, node)
    if table is not None and not table.empty:
        frame = _year_index(table[["overall", "electricity"]])
        ref = reference.values(ctx, node, "indicator.res_share")
        if ref is not None and stats_year is not None:
            frame.loc[stats_year] = [ref.get("overall", np.nan), ref.get("electricity", np.nan)]
            frame = frame.sort_index()
        years = list(frame.index)
        out["res_share"] = chart(
            "res_share", "Share of renewable energy", "%", "lines", years,
            [series("In gross final energy consumption", "#2a9d8f", frame["overall"], years),
             series("In electricity (RES-E)", "#2f6fb5", frame["electricity"], years)],
            stats=stats_year if stats_year in years else None,
            note="Eurostat SHARES method (Renewable Energy Directive (EU) 2018/2001 as amended "
                 "by (EU) 2023/2413): renewable electricity, heat and fuels over gross final "
                 "energy consumption, aviation capped at 6.18 %, no multipliers, no "
                 "normalisation (one weather year). Electricity used for hydrogen and e-fuels "
                 "is taken out of the electricity share.",
            info="Imported electricity is not counted as renewable in the importing "
                 "country (as in the statistics). Imported green hydrogen, ammonia, methanol and "
                 "e-fuels count as renewable where they are used.")
    mix = electricity_mix_table(ctx, node)
    if mix is not None and not mix.empty:
        colours = {g[0]: g[1] for g in _MIX_GROUPS} | dict([_MIX_OTHER, _MIX_IMPORT])
        mix = mix.clip(lower=0.0)
        mix.columns = [int(c) for c in mix.columns]
        years = list(mix.columns)
        out["el_supply"] = chart(
            "el_supply", "Electricity supply by technology", "TWh", "mix", years,
            [series(g, colours.get(g, "#999999"), mix.loc[g], years) for g in mix.index],
            stats=stats_year if stats_year in years else None,
            note="Gross generation in the region by technology, and net imports from other "
                 "regions when the region imports more than it exports over the year. "
                 "Storage output (batteries, pumped hydro) is not generation and is left out.")
    return out


# -- installed capacities and their output ------------------------------------------

#: Panels of the capacity charts: (id, title, unit, rating, [(series, colour, [(component,
#: carriers)], statistics rows)]). ``rating``: ``output`` = p_nom x efficiency for links
#: (electric output of a power plant, AC output of a battery), ``input`` = p_nom (the
#: electricity input of an electrolyser), ``energy`` = e_nom (stores) or p_nom x max_hours
#: (storage units). Output energy: generators p, links -p1 (their first output), storage
#: units and stores what they discharge.
POWER_PANELS = (
    ("pv", "Solar PV", "GW", "output", (
        ("Rooftop", "#ffd84d", (("Generator", ("solar rooftop",)),), ("solar PV (rooftop)",)),
        ("Ground-mounted", "#f0a202", (("Generator", ("solar", "solar-hsat")),),
         ("solar PV (ground)", "solar PV (tracking)")),
    )),
    ("wind", "Wind turbines", "GW", "output", (
        ("Onshore", "#235ebc", (("Generator", ("onwind",)),), ("onshore wind",)),
        ("Offshore", "#6895dd", (("Generator", ("offwind-ac", "offwind-dc", "offwind-float",
                                                "offwind")),), ("offshore wind", "offwind-float")),
    )),
    ("nuclear", "Nuclear (electric output)", "GW", "output", (
        ("Nuclear", "#ff8c00", (("Link", ("nuclear",)), ("Generator", ("nuclear",))), ("nuclear",)),
    )),
    ("gas", "Gas power plants (electric output)", "GW", "output", (
        ("Combined cycle (CCGT)", "#a85522", (("Link", ("CCGT", "CCGT CC")), ("Generator", ("CCGT",))), ("CCGT",)),
        ("Open cycle (OCGT)", "#e0986c", (("Link", ("OCGT",)), ("Generator", ("OCGT",))), ("OCGT",)),
        ("Gas CHP", "#8d5e56", (("Link", ("urban central gas CHP", "urban central gas CHP CC")),), ("gas CHP",)),
    )),
    ("electrolysis", "Electrolysers (electricity input)", "GW", "input", (
        ("Electrolysis", "#ff29d9", (("Link", ("H2 Electrolysis",)),), ()),
    )),
    ("battery", "Batteries: output power", "GW", "output", (
        ("Batteries", "#8fbf4d", (("Link", ("battery discharger", "home battery discharger")),), ("battery power",)),
    )),
)
STORAGE_PANELS = (
    ("st_battery", "Batteries", "GWh", "energy", (
        ("Batteries", "#8fbf4d", (("Store", ("battery", "home battery")),), ("Grid-scale battery",)),
    )),
    ("st_h2", "Hydrogen", "GWh", "energy", (
        ("Hydrogen storage", "#bf13a0", (("Store", ("H2 Store", "H2")),), ()),
    )),
    ("st_methanol", "Methanol", "GWh", "energy", (
        ("Methanol storage", "#468c8b", (("Store", ("methanol",)),), ()),
    )),
    ("st_ammonia", "Ammonia", "GWh", "energy", (
        ("Ammonia storage", "#46caf0", (("Store", ("ammonia store", "NH3")),), ()),
    )),
    ("st_hydro", "Hydro", "GWh", "energy", (
        ("Pumped hydro", "#51dbcc", (("StorageUnit", ("PHS",)),), ("Pumped hydro storage",)),
        ("Reservoirs", "#298c81", (("StorageUnit", ("hydro",)),), ("Hydro reservoirs",)),
    )),
    ("st_gas", "Gas", "GWh", "energy", (
        ("Gas storage", "#e05b09", (("Store", ("gas",)),), ()),
    )),
    ("st_thermal", "Thermal (hot water)", "GWh", "energy", (
        ("District heating pits and tanks", "#d15959", (("Store", ("urban central water pits", "urban central water tanks")),), ()),
        ("Building water tanks", "#e69487", (("Store", ("rural water tanks", "urban decentral water tanks")),), ()),
    )),
)
#: titles of the output panels that differ from the capacity panel's
OUTPUT_TITLES = {"electrolysis": "Electrolysers (hydrogen output)", "battery": "Batteries: discharge",
                 "nuclear": "Nuclear", "gas": "Gas power plants (electricity)"}
_LIST = {"Generator": "generators", "Link": "links", "Store": "stores", "StorageUnit": "storage_units"}


def _fleet_horizon(ctx, node, horizon, panels):
    """``{(panel, series): (capacity [MW or MWh], output [MWh], extendable)}``."""
    n = ctx.networks[horizon]
    w_gen = n.snapshot_weightings["generators"]
    w_sto = n.snapshot_weightings["stores"] if "stores" in n.snapshot_weightings else w_gen
    out = {}
    for pid, _title, _unit, rating, items in panels:
        for name, _colour, comps, _stats in items:
            cap = energy = 0.0
            extendable = False
            for comp, carriers in comps:
                attr = _LIST[comp]
                static = getattr(n, attr)
                if static.empty:
                    continue
                index = ctx.component_index(horizon, attr, node)
                rows = static.loc[static.index.intersection(index)]
                rows = rows.loc[rows["carrier"].astype(str).isin(carriers)]
                if rows.empty:
                    continue
                dyn = getattr(n, f"{attr}_t")
                if comp == "Generator":
                    cap += float(rows["p_nom_opt"].sum())
                    p = dyn.p.reindex(columns=rows.index).fillna(0.0)
                    energy += float(p.clip(lower=0).mul(w_gen, axis=0).sum().sum())
                elif comp == "Link":
                    eff = rows["efficiency"].astype(float) if rating == "output" else 1.0
                    cap += float((rows["p_nom_opt"] * eff).sum())
                    p1 = dyn.p1.reindex(columns=rows.index).fillna(0.0)
                    energy += float((-p1).clip(lower=0).mul(w_gen, axis=0).sum().sum())
                elif comp == "Store":
                    cap += float(rows["e_nom_opt"].sum())
                    p = dyn.p.reindex(columns=rows.index).fillna(0.0)
                    energy += float(p.clip(lower=0).mul(w_sto, axis=0).sum().sum())
                elif comp == "StorageUnit":
                    if rating == "energy":
                        cap += float((rows["p_nom_opt"] * rows["max_hours"]).sum())
                    else:
                        cap += float(rows["p_nom_opt"].sum())
                    p = dyn.p_dispatch if "p_dispatch" in dyn else dyn.p
                    p = p.reindex(columns=rows.index).fillna(0.0)
                    energy += float(p.clip(lower=0).mul(w_sto, axis=0).sum().sum())
                ext = "e_nom_extendable" if comp == "Store" else "p_nom_extendable"
                extendable |= bool(rows[ext].any())
            out[(pid, name)] = (cap, energy, extendable)
    return out


def fleet(ctx, node, panels, title_suffix=""):
    """Capacity and output panels for ``panels``; the statistics year in front of the
    capacities when the statistics file has the rows (``network_capacity.power`` /
    ``.storage``)."""
    horizons = list(ctx.horizons)
    per = {h: _fleet_horizon(ctx, node, h, panels) for h in horizons}
    stats_year = reference.year(ctx)
    storage = panels is STORAGE_PANELS
    ref = reference.values(ctx, node, "network_capacity.storage" if storage else "network_capacity.power")
    cap_panels, out_panels = [], []
    for pid, title, unit, rating, items in panels:
        cap_items, out_items, ext_any = [], [], False
        with_stats = ref is not None and stats_year is not None and any(
            r in ref.index for *_x, rows in items for r in rows)
        years = ([stats_year] if with_stats else []) + horizons
        for name, colour, _comps, rows in items:
            caps = {h: per[h][(pid, name)][0] / 1e3 for h in horizons}
            outs = {h: per[h][(pid, name)][1] / 1e6 for h in horizons}
            ext_any |= any(per[h][(pid, name)][2] for h in horizons)
            if with_stats:
                caps[stats_year] = float(sum(ref.get(r, 0.0) for r in rows)) / 1e3
            if max(caps.values(), default=0) < 1e-3 and max(outs.values(), default=0) < 1e-3:
                continue
            cap_items.append(series(name, colour, caps, years))
            out_items.append(series(name, colour, outs, horizons))
        floor = 1.0 if storage else 0.1  # GWh, GW: below, the panel is noise
        if not cap_items or max((v or 0) for s in cap_items for v in s["values"]) < floor:
            continue
        # the output panel keeps the order of the capacity panel (largest first, first year)
        rank = sorted(range(len(cap_items)), key=lambda i: [-(v or 0) for v in cap_items[i]["values"]])
        cap_items = [cap_items[i] for i in rank]
        out_items = [out_items[i] for i in rank]
        flag = ""
        if pid == "nuclear":
            flag = "optimised by the model" if ext_any else "fixed input, not optimised"
        cap_panels.append({"id": pid, "title": title, "unit": unit, "flag": flag,
                           "years": years, "series": cap_items, "keep_order": True,
                           "stats": stats_year if with_stats else None})
        out_panels.append({"id": pid, "title": OUTPUT_TITLES.get(pid, title), "unit": "TWh", "flag": flag,
                           "years": horizons, "series": out_items, "stats": None,
                           "keep_order": True})
    return cap_panels, out_panels


def capacity_charts(ctx, node):
    out = {}
    cap, energy = fleet(ctx, node, POWER_PANELS)
    if cap:
        out["cap_power"] = chart(
            "cap_power", "Installed power capacity", "GW", "panels", [], [], panels=cap,
            note="Power plants and batteries on their electric output (a gas plant's fuel input "
                 "is about twice its output, a reactor's three times); electrolysers on their "
                 "electricity input. Ground-mounted PV includes single-axis tracking plants.")
        out["out_power"] = chart(
            "out_power", "Yearly output of these capacities", "TWh", "panels", [], [],
            panels=energy,
            note="Electricity generated (gas CHP: electricity only, not its heat), hydrogen "
                 "produced by the electrolysers (TWh of hydrogen, lower heating value) and "
                 "electricity discharged by batteries, over the modelled weather year.")
    cap, energy = fleet(ctx, node, STORAGE_PANELS)
    if cap:
        out["cap_storage"] = chart(
            "cap_storage", "Storage capacity", "GWh", "panels", [], [], panels=cap,
            note="Energy that the stores can hold. Hydrogen, methanol and gas stores are the "
                 "model's: underground and tank storage built or kept by the optimisation. "
                 "Stores that serve the whole modelled region (e.g. methanol, oil) appear only "
                 "on the pages of the whole region.")
        out["out_storage"] = chart(
            "out_storage", "Yearly discharge of these stores", "TWh", "panels", [], [],
            panels=energy,
            note="Energy taken out of each store over the modelled year. Divided by the "
                 "capacity above, it gives the number of full cycles.")
    return out


# -- emissions ------------------------------------------------------------------

def emission_charts(ctx, node, data):
    out = {}
    frame = reference.prepend_row(ctx, node, "indicator.ghg_sector", data.ghg_sector_net)
    if frame is None or frame.empty:
        return out
    frame = _year_index(frame)
    frame = frame.loc[:, frame.abs().max() > 0.005]
    years = list(frame.index)
    stats_year = reference.year(ctx)
    stats = stats_year if stats_year in years else None
    items = [series(*_style(GHG, ctx, c), frame[c], years) for c in frame.columns]
    out["ghg_sector"] = chart(
        "ghg_sector", "CO2 emissions by sector", "Mt CO2", "mix", years, items, stats=stats,
        note="Energy and industrial process CO2, inventory convention: CO2 from burning "
             "biomass, biogas and bio-fuels is not counted (it was taken from the air), and "
             "biogenic carbon captured and stored, kept in products or exported in fuels is a "
             "removal (below zero). Bunkers of international aviation and shipping included."
             + (f" {stats}: national inventories (UNFCCC / EEA)." if stats else ""))
    gross = frame.clip(lower=0).sum(axis=1)
    removal = frame.clip(upper=0).sum(axis=1)
    net = frame.sum(axis=1)
    out["ghg_total"] = chart(
        "ghg_total", "Total CO2 emissions", "Mt CO2", "lines", years,
        [series("Net emissions", "#1d2b2a", net, years, width=4),
         series("Emissions before removals", "#e05b09", gross, years, dash="dot"),
         series("Removals", "#2a9d8f", removal, years, dash="dot")],
        stats=stats,
        note="Net = emissions of every sector minus the biogenic carbon kept out of the air. "
             "Same scope as the chart by sector below.")
    return out


# -- Sankeys -------------------------------------------------------------------------

def _sankey_years(fig) -> list[dict]:
    if fig is None:
        return []
    steps = fig.layout.sliders[0].steps if fig.layout.sliders else []
    out = []
    for trace, step in zip(fig.data, steps):
        node = trace.node
        link = trace.link
        out.append({
            "year": int(step.label),
            "nodes": {"label": list(node.label), "color": list(node.color),
                      "x": list(node.x) if node.x is not None else None,
                      "y": list(node.y) if node.y is not None else None},
            "links": {"source": [int(i) for i in link.source], "target": [int(i) for i in link.target],
                      "value": [round(float(v), 4) for v in link.value],
                      "label": list(link.label) if link.label is not None else None},
        })
    return out


def sankey_charts(ctx, node):
    from ..charts import sankey

    out = {}
    for cid, builder, title, unit, note in (
        ("sankey_energy", sankey.energy, "Energy flows", "TWh",
         "From primary sources (left) through conversion to the final demand of each sector "
         "(right). Imports and exports with other regions are drawn as sources and sinks."),
        ("sankey_co2", sankey.carbon, "Carbon flows", "Mt CO2",
         "Where the carbon goes: from fossil fuels, biomass and the air, through conversion "
         "and capture, to the atmosphere, to storage underground or to products."),
    ):
        section = SimpleNamespace(id=cid, title=title, unit=unit)
        try:
            fig = builder(ctx, node, section)
        except Exception as exc:  # noqa: BLE001 - a broken Sankey must not stop the report
            logger.warning("%s %s: %s", node, cid, exc)
            fig = None
        frames = _sankey_years(fig)
        if frames:
            out[cid] = chart(cid, title, unit, "sankey", [f["year"] for f in frames], [],
                             frames=frames, note=note)
    return out


# -- heat ------------------------------------------------------------------------------

def heat_charts(ctx, node):
    from ..charts.base import tech_color_map
    from ..extract.heat import heat_color, heat_split

    palette = tech_color_map()
    splits = {h: heat_split(ctx, node, h) for h in ctx.horizons}
    splits = {h: s for h, s in splits.items() if s is not None}
    if not splits:
        return {}
    years = sorted(splits)
    DH = "District heating"
    names = []
    for s in splits.values():
        names += [n for n in s.decentral.index if n not in names]
    rows = {n: {h: float(s.decentral.get(n, 0.0)) for h, s in splits.items()} for n in names}
    rows[DH] = {h: float(s.district) for h, s in splits.items()}
    items = [series(n, heat_color(n, palette), rows[n], years) for n in rows
             if max(rows[n].values()) > 1e-3]
    sub_names = []
    for s in splits.values():
        sub_names += [n for n in s.district_mix.index if n not in sub_names]
    sub = [series(n, heat_color(n, palette), {h: float(s.district_mix.get(n, 0.0))
                                              for h, s in splits.items()}, years)
           for n in sub_names]
    return {"heat_buildings": chart(
        "heat_buildings", "Heat for residential and tertiary buildings", "TWh", "mix", years,
        items, drill={"series": DH, "title": "District heating by source", "series_list": sub},
        note="Space heating and hot water delivered to buildings, by the technology that "
             "makes it (heat, not the fuel it burns). District heating is split by source in "
             "the second pie, pro rata of each plant's output to the network. Heat lost in "
             "storage tanks is not delivered and not counted.")}


# -- overview ------------------------------------------------------------------------

def kpis(charts_: dict, years_all) -> dict | None:
    """Headline figures (statistics year and each horizon) from the charts already made."""
    rows = []

    def add(label, unit, values, decimals=0, better=None):
        values = {int(y): v for y, v in values.items() if v is not None}
        if values:
            rows.append({"label": label, "unit": unit, "values": values, "decimals": decimals,
                         "better": better})

    cube = charts_.get("fe_cube")
    if cube:
        amb = {i for i, c in enumerate(cube["carriers"]) if c["ambient"]}
        neind = {i for i, s in enumerate(cube["sectors"]) if s["code"] == "neind"}
        tot = {}
        for y, m in zip(cube["years"], cube["cube"]):
            tot[y] = sum(v or 0 for si, row in enumerate(m) if si not in neind
                         for ci, v in enumerate(row) if ci not in amb)
        add("Final energy consumption (energy use)", "TWh", tot, 0, "down")
    res = charts_.get("res_share")
    if res:
        add("Renewable share of gross final energy", "%",
            dict(zip(res["years"], res["series"][0]["values"])), 0, "up")
        add("Renewable share of electricity", "%",
            dict(zip(res["years"], res["series"][1]["values"])), 0, "up")
    el = charts_.get("el_supply")
    if el:
        tot = {}
        for i, y in enumerate(el["years"]):
            tot[y] = sum((s["values"][i] or 0) for s in el["series"] if s["name"] != "Net imports")
        add("Electricity generation", "TWh", tot, 0)
    share = charts_.get("el_share_sector")
    if share:
        last = [s for s in share["series"] if s["name"] == "All sectors"]
        if last:
            add("Electricity in final energy (energy use)", "%",
                dict(zip(share["years"], last[0]["values"])), 0, "up")
    ghg = charts_.get("ghg_total")
    if ghg:
        add("Net CO2 emissions", "Mt", dict(zip(ghg["years"], ghg["series"][0]["values"])), 0,
            "down")
    cap = charts_.get("cap_power")
    if cap:
        for p in cap["panels"]:
            if p["id"] in ("pv", "wind"):
                tot = {y: sum((s["values"][i] or 0) for s in p["series"])
                       for i, y in enumerate(p["years"])}
                add(f"{p['title']}: installed capacity", "GW", tot, 0, "up")
    if not rows:
        return None
    years = sorted({y for r in rows for y in r["values"]})
    return chart("kpis", "Key figures", "", "kpis", years, [], rows=rows)


# -- one region, all regions ---------------------------------------------------------------

def collect_region(ctx, region: dict) -> dict:
    node = region["code"]
    started = time.time()
    charts_: dict = {}
    data = indicators.for_node(ctx, node)
    years_all = [int(y) for y in ctx.horizons]
    steps = [
        ("final energy", lambda: final_energy_charts(ctx, node, data, years_all) if data else {}),
        ("electricity", lambda: electricity_charts(ctx, node, years_all)),
        ("capacities", lambda: capacity_charts(ctx, node)),
        ("emissions", lambda: emission_charts(ctx, node, data) if data else {}),
        ("sankeys", lambda: sankey_charts(ctx, node)),
        ("heat", lambda: heat_charts(ctx, node)),
    ]
    for name, step in steps:
        try:
            charts_.update(step())
        except Exception:  # noqa: BLE001 - one failing block must not lose the page
            logger.exception("%s: %s failed", node, name)
    k = kpis(charts_, years_all)
    if k:
        charts_["kpis"] = k
    logger.info("%s: %d charts in %.0f s", node, len(charts_), time.time() - started)
    return {"schema": SCHEMA, "region": region, "charts": charts_}


def sources(ctx) -> list[dict]:
    """The statistics behind the first year of the charts: table -> source texts."""
    frame = reference.frame(ctx)
    if frame is None or frame.empty or "source" not in frame.columns:
        return []
    out = []
    for table, group in frame.groupby("table", sort=False):
        texts = [t for t in group["source"].dropna().astype(str).unique()][:3]
        out.append({"table": str(table), "sources": texts})
    return out


def jsonable(o):
    """``o`` with NaN / inf as ``None`` and numpy scalars as Python numbers."""
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return _clean(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def collect(ctx, out_dir: Path, only: list[str] | None = None, meta_extra: dict | None = None):
    out_dir = Path(out_dir)
    (out_dir / "data").mkdir(parents=True, exist_ok=True)
    regs = regions(ctx)
    meta = {
        "schema": SCHEMA,
        "project": getattr(ctx.config.project, "name", ""),
        "subtitle": getattr(ctx.config.project, "subtitle", "") or "",
        "scenario": ctx.scenario.label if getattr(ctx, "scenario", None) else "",
        "run": ctx.scenario.name if getattr(ctx, "scenario", None) else "",
        "horizons": [int(h) for h in ctx.horizons],
        "stats_year": reference.year(ctx),
        "stats_label": reference.label(ctx),
        "sources": sources(ctx),
        "regions": regs,
        "made": time.strftime("%Y-%m-%d %H:%M"),
        **(meta_extra or {}),
    }
    try:
        n = ctx.networks[ctx.horizons[-1]]
        hours = float(n.snapshot_weightings["generators"].iloc[0])
        meta["resolution_h"] = hours
        meta["snapshots"] = int(len(n.snapshots))
        meta["weather_year"] = int(pd.Timestamp(n.snapshots[0]).year)
    except Exception:  # noqa: BLE001
        pass
    (out_dir / "data" / "meta.json").write_text(json.dumps(jsonable(meta), indent=1))
    for region in regs:
        if only and region["code"] not in only:
            continue
        payload = collect_region(ctx, region)
        (out_dir / "data" / f"{region['code']}.json").write_text(
            json.dumps(jsonable(payload), separators=(",", ":"), allow_nan=False))
    return meta
