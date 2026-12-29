"""Imports per energy vector and self-sufficiency per supply region.

Builders for PyPSA-Eur-CANEU runs with ``import_limits`` (see
:mod:`pypsa2html.extract.supply_limits`). The supply regions (the PatEx "EU" region and
each modelled country outside it) cut across the report's nodes: both sections show
the same region-level content on every node (so that the page exists wherever the
navigation links to it), and only when the networks carry the ``import_limit``
constraints.
"""

from __future__ import annotations

import html
import logging

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from .. import reference
from ..extract.supply_limits import COLUMNS, EUROPE, IMPORT_FUELS, SupplyBalance
from .base import Html, _layout
from .keyfigures import fmt, info_icon

logger = logging.getLogger(__name__)

#: line colours per region (EU first, then the countries in order)
REGION_COLOURS = ["#1f4e9c", "#c0392b", "#16a085", "#8e44ad", "#d68910", "#566573"]
#: all modelled countries together: dark and thicker, drawn on top
EUROPE_COLOUR = "#222222"
#: display name of the region of all modelled countries
EUROPE_LABEL = "Europe (all modelled countries)"


def _region_label(region: str) -> str:
    return EUROPE_LABEL if region == EUROPE else region


#: table of the statistics file: gas the EU can produce, rows ``EU|<year>`` [TWh/a]
#: (latest national forecasts restarted from the latest statistics)
GAS_AVAILABLE = "supply.gas_available"


def eu_gas_available(values: pd.Series | None, year: int) -> float | None:
    """EU gas production available in ``year`` from the :data:`GAS_AVAILABLE` rows,
    linear between them; ``None`` (the run's own caps) without rows."""
    if values is None or values.empty:
        return None
    rows = {int(str(k).partition("|")[2]): float(v) for k, v in values.items()
            if str(k).startswith("EU|")}
    years = sorted(rows)
    return float(np.interp(int(year), years, [rows[y] for y in years])) if years else None


def _balances(ctx) -> dict[int, SupplyBalance] | None:
    """One :class:`SupplyBalance` per horizon (cached), ``None`` without import caps."""
    key = ("supply_limits",)
    if key not in ctx._files:
        out = {}
        for year in ctx.horizons:
            try:
                b = SupplyBalance(ctx.networks[int(year)], eu_gas=eu_gas_available(
                    reference.values(ctx, "EU", GAS_AVAILABLE), int(year)))
            except Exception as err:  # noqa: BLE001 - a missing horizon is not fatal
                logger.warning("supply limits @ %s: %s", year, err)
                continue
            if b.regions:
                out[int(year)] = b
        ctx._files[key] = out or None
    return ctx._files[key]


#: table of the statistics file (``model.reference``) with the reference year of this
#: page, one node per supply region: rows ``<kind> <measure>`` (TWh/a; ``kind``
#: electricity or molecules, ``measure`` one of :data:`_MEASURES` but the
#: self-sufficiency, which is computed) and ``molecules <measure>|<vector>`` (the
#: per-vector lines)
REFERENCE_TABLE = "supply.region"


def _shown(ctx, regions, key: str = "supply_regions") -> list:
    """The regions of ``features.<key>`` (all when unset), in table order;
    ``self_sufficiency_regions`` falls back to ``supply_regions``."""
    features = getattr(ctx.config, "features", None)
    wanted = getattr(features, key, None)
    if wanted is None and key != "supply_regions":
        wanted = getattr(features, "supply_regions", None)
    if not wanted:
        return list(regions)
    wanted = {str(r) for r in wanted}
    return [r for r in regions if str(r) in wanted]


def _reference(ctx, regions) -> dict[str, pd.Series]:
    """Statistics rows of :data:`REFERENCE_TABLE` per region (only regions that have
    some)."""
    if reference.year(ctx) is None:
        return {}
    out = {}
    for region in regions:
        values = reference.values(ctx, str(region), REFERENCE_TABLE)
        if values is not None and not values.empty:
            out[str(region)] = values
    return out


#: fuel groups of the chart with statistics: group -> vectors of the per-vector rows
#: ``molecules <measure>|<vector>`` (no official statistic of electrolytic hydrogen or
#: ammonia as an energy carrier, so those groups have no reference point)
_REFERENCE_VECTORS = {
    "gas": ("gas",),
    "oil": ("oil",),
    "fossil fuels": ("gas", "oil"),
}


def _ratio(values: pd.Series, kind: str) -> float:
    """Self-sufficiency [%] of a reference row set (same formula as the model's);
    ``kind`` electricity, molecules, primary or a group of :data:`_REFERENCE_VECTORS`."""
    def get(measure):
        if kind in _REFERENCE_VECTORS:
            keys = [f"molecules {measure}|{v}" for v in _REFERENCE_VECTORS[kind]]
            if not any(k in values.index for k in keys):
                return float("nan")
            return float(sum(float(values.get(k, 0.0)) for k in keys))
        return float(values.get(f"{kind} {measure}", float("nan")))
    domestic, imports, exports = get("domestic"), get("imports"), get("exports")
    if pd.isna(exports):
        exports = 0.0
    world = get("exports to non-modelled countries")
    if pd.notna(world):
        exports += world  # trade the model does not have (no exports to the world)
    supply = domestic + imports - exports
    return 100.0 * domestic / supply if supply > 1e-6 else float("nan")


#: lines of the self-sufficiency chart, one chart (user, 2026-12-11: carriers gas, oil,
#: fossil fuels, hydrogen, ammonia, green molecules = hydrogen + ammonia, primary
#: energy; no official method on final energy, so no such line): indicator -> (label,
#: colour). **One colour per carrier, the same for every region**, from the palette of
#: the other pages (``tech_colors.csv`` / ``nodes.csv``; user 2026-12-11): fossil gas
#: and hydrogen / NH3 as everywhere, oil the oil-family grey (``shipping oil``; the
#: ``oil`` entry is too pale for a line), fossil fuels the darkest fossil grey
#: (``coal``), green molecules ``Haber-Bosch`` (hydrogen into ammonia), primary energy
#: the "Primary energy" self-sufficiency of the energy-consumption page (``ss_pe``).
#: Groups: :data:`pypsa2html.extract.supply_limits.SELF_SUFFICIENCY_GROUPS`
SELF_SUFFICIENCY_LINES = {
    "gas": ("fossil gas", "#e05b09"),
    "oil": ("fossil oil", "#808080"),
    "fossil fuels": ("fossil fuels (gas + oil)", "#545454"),
    "hydrogen": ("hydrogen (electrolytic)", "#bf13a0"),
    "ammonia": ("ammonia", "#46caf0"),
    "green molecules": ("green molecules (hydrogen + ammonia)", "#076987"),
    "primary": ("primary energy", "#32bf84"),
}
#: line style per region (the colour is the carrier's): the region of the caps solid,
#: all modelled countries together dashed and a little thicker
REGION_STYLES = ({"dash": "solid", "width": 2, "symbol": "circle", "size": 6},
                 {"dash": "dot", "width": 2, "symbol": "diamond", "size": 7},
                 {"dash": "dashdot", "width": 2, "symbol": "triangle-up", "size": 7})
EUROPE_STYLE = {"dash": "dash", "width": 3, "symbol": "square", "size": 7}


def self_sufficiency_regions(ctx, node: str, section) -> go.Figure | None:
    """Self-sufficiency [%] per supply region over the horizons, one chart: one line
    per indicator of :data:`SELF_SUFFICIENCY_LINES` and region of
    ``features.self_sufficiency_regions`` (else ``supply_regions``; CAN reports: EU
    and all modelled countries together,
    no single country; user 2026-12-11); colour = carrier (same for every region),
    line style = region (:data:`REGION_STYLES`, :data:`EUROPE_STYLE`)."""
    balances = _balances(ctx)
    if not balances:
        return None
    tables = {y: b.self_sufficiency() for y, b in balances.items()}
    years = list(tables)
    regions = _shown(ctx, tables[years[0]].index, "self_sufficiency_regions")
    if not regions:
        return None
    refs = _reference(ctx, regions)
    ref_year = reference.year(ctx)
    fig = go.Figure()
    for i, region in enumerate(regions):
        whole = region == EUROPE
        style = EUROPE_STYLE if whole else REGION_STYLES[i % len(REGION_STYLES)]
        for kind, (label, colour) in SELF_SUFFICIENCY_LINES.items():
            column = f"{kind} self-sufficiency [%]"
            if column not in tables[years[0]].columns:
                continue
            values = [float(tables[y].at[region, column]) for y in years]
            if all(pd.isna(v) for v in values):
                continue  # no supply of this group in any horizon
            name = f"European {label}" if whole else f"{region} {label}"
            xs = list(years)
            ys = [None if pd.isna(v) else round(v, 1) for v in values]
            # the statistics year is the first point of the line (shaded by
            # reference.mark_figure), not a separate marker (user, 2026-12-10)
            if region in refs and pd.notna(value := _ratio(refs[region], kind)):
                xs = [ref_year] + xs
                ys = [round(value, 1)] + ys
                reference._mark_used(ctx, REFERENCE_TABLE)  # grey band + source note
            fig.add_scatter(
                x=xs, y=ys, mode="lines+markers", name=name,
                line={"color": colour, "dash": style["dash"], "width": style["width"]},
                marker={"size": style["size"], "symbol": style["symbol"]},
            )
    fig.add_hline(y=100, line_dash="dot", line_color="#888888",
                  annotation_text="self-sufficient", annotation_position="top left")
    _layout(fig, title="", unit=section.unit or "%",
            years=([ref_year] if refs else []) + years)
    return fig


_MEASURES = (
    ("domestic", "Domestic supply"),
    ("imports", "Imports"),
    ("imports from modelled regions", "of which from modelled regions outside {region}"),
    ("imports from outside the model", "of which from non-modelled countries (world market)"),
    ("exports", "Exports to modelled regions"),
    ("exports to non-modelled countries",
     "Exports to non-modelled countries (statistics only: not in the model)"),
    ("self-sufficiency [%]", "Self-sufficiency"),
)
#: measures of the statistics column only (the model has no exports to the world)
_STATISTICS_ONLY = {"exports to non-modelled countries"}
_KINDS = (
    ("electricity", "Electricity", "net generation in the region"),
    ("molecules", "Molecules (fuels)",
     "primary fuels produced in the region + electrolytic H2"),
)


#: molecules rows split per fuel vector (user, 2026-12-07; domestic supply 2026-12-09)
#: -> per-vector values of one balance
_SPLIT = {
    "domestic": lambda b, region: b.molecules_domestic_vectors(region),
    "imports from modelled regions": lambda b, region: _import_column(
        b, region, "inflow from modelled regions"),
    "imports from outside the model": lambda b, region: _import_column(
        b, region, "imports from outside the model"),
}
#: a vector gets its own line when it reaches this in one column [TWh/a]
_SPLIT_MIN = 0.05


def _import_column(balance: SupplyBalance, region, column: str) -> pd.Series:
    vectors = balance.import_vectors()
    if vectors.empty or region.name not in vectors.index.get_level_values(0):
        return pd.Series(dtype=float)
    return vectors.loc[region.name, column].drop(index="electricity", errors="ignore")


def _vector_rows(values: pd.DataFrame, info: dict[str, str] | None = None) -> list[str]:
    """One line per fuel vector (rows of ``values``, columns as the table's; largest
    first); vectors under :data:`_SPLIT_MIN` in every column left out; ``info``: an
    info icon (HTML) after the name of some vectors."""
    info = info or {}
    values = values.astype(float)
    values = values.loc[values.abs().max(axis=1) >= _SPLIT_MIN]
    order = values.max(axis=1).sort_values(ascending=False).index
    return [
        f'<tr><td class="p2h-indent3">{html.escape(str(vector))}'
        f'{info.get(str(vector), "")}</td>'
        f'<td class="p2h-unit-col">TWh/a</td>'
        + "".join(f'<td class="num">{fmt(values.at[vector, c], 1)}</td>'
                  for c in values.columns)
        + "</tr>"
        for vector in order
    ]


def _summary_table(balances: dict[int, SupplyBalance], shown: list[str] | None = None,
                   refs: dict[str, pd.Series] | None = None,
                   ref_year: int | None = None, ref_label: str = "statistics",
                   info: dict[tuple[str, str], str] | None = None) -> str:
    """Summary per supply region (``shown``: region names, ``None`` = all) and per
    kind; ``refs`` adds the statistics column ``ref_year`` before the horizons;
    ``info``: (measure, vector) -> info icon on that per-vector line."""
    info = info or {}
    years = list(balances)
    tables = {y: b.self_sufficiency() for y, b in balances.items()}
    first = balances[years[0]]
    by_name = {r.name: r for r in first.summary_regions()}
    regions = [r for r in tables[years[0]].index if shown is None or r in shown]
    refs = refs or {}
    ref_col = f"{ref_year} {ref_label}" if refs and ref_year is not None else None
    columns = ([ref_col] if ref_col else []) + years
    rows = []
    for region in regions:
        whole = region == EUROPE
        ref = refs.get(region)
        rows.append(f'<tr class="p2h-group"><td colspan="{len(columns) + 2}">'
                    f"{html.escape(_region_label(region))}</td></tr>")
        for kind, title, domestic_note in _KINDS:
            rows.append(f'<tr><td colspan="{len(columns) + 2}"><b>{html.escape(title)}</b>'
                        f" <small>(domestic: {html.escape(domestic_note)})</small></td></tr>")
            for key, label in _MEASURES:
                if whole and key in ("imports from modelled regions", "exports"):
                    continue  # internal to Europe: always zero
                if key in _STATISTICS_ONLY and not ref_col:
                    continue
                unit = "%" if key.endswith("[%]") else "TWh/a"
                cells = ""
                if ref_col:
                    value = (float("nan") if ref is None
                             else _ratio(ref, kind) if key.endswith("[%]")
                             else float(ref.get(f"{kind} {key}", float("nan"))))
                    cells += f'<td class="num">{fmt(value, 1)}</td>'
                cells += "".join(
                    '<td class="num">–</td>' if key in _STATISTICS_ONLY else
                    f'<td class="num">{fmt(tables[y].at[region, f"{kind} {key}"], 1)}</td>'
                    for y in years
                )
                indent = "p2h-indent2" if key.startswith("imports ") else "p2h-indent"
                text = html.escape(label.format(region=region))
                rows.append(f'<tr><td class="{indent}">{text}</td>'
                            f'<td class="p2h-unit-col">{unit}</td>{cells}</tr>')
                if kind == "molecules" and key in _SPLIT:
                    split = {y: _SPLIT[key](balances[y], by_name[region])
                             if region in by_name else pd.Series(dtype=float)
                             for y in years}
                    if ref_col:
                        prefix = f"molecules {key}|"
                        split[ref_col] = (pd.Series(dtype=float) if ref is None else pd.Series(
                            {i[len(prefix):]: v for i, v in ref.items()
                             if str(i).startswith(prefix)}, dtype=float))
                    values = pd.DataFrame(split).reindex(columns=columns).fillna(0.0)
                    rows += _vector_rows(values, {v: icon for (k, v), icon in info.items()
                                                  if k == key})
    head = "".join(f'<th class="num">{html.escape(str(c))}</th>' for c in columns)
    return (f'<table class="p2h-table"><thead><tr><th>Region</th><th>Unit</th>{head}'
            f"</tr></thead><tbody>{''.join(rows)}</tbody></table>")


def _flow_table(balance: SupplyBalance) -> str:
    flows = balance.electricity_flows()
    head = "".join(f'<th class="num">to {html.escape(c)}</th>' for c in flows.columns)
    rows = "".join(
        f"<tr><td>from {html.escape(r)}</td>"
        + "".join(f'<td class="num">{"–" if r == c else fmt(flows.at[r, c], 1)}</td>'
                  for c in flows.columns)
        + "</tr>"
        for r in flows.index
    )
    return (f'<table class="p2h-table"><thead><tr><th>Electricity [TWh/a]</th>{head}'
            f"</tr></thead><tbody>{rows}</tbody></table>")


def _vector_table(balance: SupplyBalance, shown: list[str] | None = None) -> str:
    table = balance.table()
    if shown is not None:
        table = table.loc[table.index.get_level_values("region").isin(shown)]
    cols = COLUMNS + ["max import [GW]"]
    head = "".join(f'<th class="num">{html.escape(c)}</th>' for c in cols)
    rows = []
    for region in dict.fromkeys(table.index.get_level_values("region")):
        rows.append(f'<tr class="p2h-group"><td colspan="{len(cols) + 1}">'
                    f"{html.escape(region)}</td></tr>")
        for vector, values in table.loc[region].iterrows():
            if vector != "electricity" and (
                values[["total imports", "exports to modelled regions"]].abs().max() < 1e-3
                and not values["cap"] > 1e-3
            ):
                continue  # nothing imported, exported or allowed
            decimals = {"cap use [%]": 0, "cap dual [EUR/MWh]": 2}
            cells = "".join(
                f'<td class="num">{fmt(values.get(c), decimals.get(c, 1))}</td>' for c in cols
            )
            rows.append(f'<tr><td class="p2h-indent">{html.escape(vector)}</td>{cells}</tr>')
    return (f'<table class="p2h-table"><thead><tr><th>Vector</th>{head}</tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table>")


#: marker of the statistics source text: oil and coal booked with the model's rule
MARKET_RULE = "market rule"


#: the market rule in bullets (info icon on the oil and coal lines of the inflow from
#: modelled regions; user 2026-12-11: as the capture lines of the key figures)
MARKET_RULE_HEAD = "Oil and coal from modelled regions: their surplus, as the model trades them."
MARKET_RULE_BULLETS = [
    "The model has one EU-wide oil market (and one for coal) and sees only yearly net "
    "quantities.",
    "Each modelled country outside the region covers its own use first (its own "
    "production, then its own imports from the world market); only its surplus flows "
    "into the region.",
    "Oil: that surplus is limited to the country's export share x (its production cap "
    "- its own use); the rest is sold outside the model (export share = the share of "
    "its oil exports going to the EU, 2023-2024).",
    "Statistics column: the same rule on each country's official balance: inflow = "
    "surplus (net exports with every partner, 0 for a net importer) x the share of its "
    "exports going to the region.",
    "The region's remaining net need comes from outside the model; nothing flows back "
    "and nothing is exported to the world.",
    "A net importer such as the UK supplies nothing, even though it ships crude to the "
    "EU: that crude is replaced by its own imports from the world market, so the region "
    "depends on that market (security view).",
    "Eurostat's gross trade by partner (crude to refineries, refined products back, "
    "re-exports through refining hubs) is not shown; domestic supply and net imports, "
    "hence self-sufficiency, are the same as with the gross figures.",
]


def _market_rule_info(ctx, shown) -> dict[tuple[str, str], str]:
    """Info icon with the market rule on the oil and coal lines of the inflow from
    modelled regions, when the statistics source says they follow the model's market
    rule (``build_statistics_2025.py``, user 2026-12-10); empty otherwise."""
    found = [t for r in shown for t in reference.sources(ctx, str(r), [REFERENCE_TABLE])]
    if not any(MARKET_RULE in t for t in found):
        return {}
    icon = info_icon(MARKET_RULE_HEAD, MARKET_RULE_BULLETS)
    return {("imports from modelled regions", v): icon for v in ("oil", "coal")}


def imports_by_vector(ctx, node: str, section) -> Html | None:
    """Summary per region, then imports, caps and exports per vector and horizon."""
    balances = _balances(ctx)
    if not balances:
        return None
    first = next(iter(balances.values()))
    all_regions = [r.name for r in first.summary_regions()]
    shown = _shown(ctx, all_regions)
    if not shown:
        return None
    refs = _reference(ctx, shown)
    info = _market_rule_info(ctx, shown) if refs else {}
    parts = [_summary_table(balances, shown, refs, reference.year(ctx),
                            reference.label(ctx), info)]
    if refs:
        parts.append(reference.note_html(ctx, shown[0], [REFERENCE_TABLE]))
    restricted = len(shown) < len(all_regions)
    for i, (year, balance) in enumerate(balances.items()):
        flows = ("" if restricted else
                 f"<p>Gross electricity flows between regions, {year} (sum over lines "
                 f"and DC links, hour by hour, at the sending end):</p>"
                 f"{_flow_table(balance)}")
        parts.append(
            f"<details{' open' if i == 0 else ''}><summary>{year}: imports per energy "
            f"vector [TWh/a]</summary>{_vector_table(balance, shown)}{flows}"
            "</details>"
        )
    vectors = ", ".join(IMPORT_FUELS)
    europe = (
        "<b>" + html.escape(EUROPE_LABEL) + "</b> (\u201cEuropean\u201d in the chart) = "
        "every modelled country together: its imports come from outside the model only, "
        "flows between modelled regions being internal to it. "
        if EUROPE in shown else ""
    )
    statistics = (
        f"Column {reference.year(ctx)} {html.escape(reference.label(ctx))}: official "
        "statistics, not a model result (sources under the table); imports and exports "
        "are those with countries outside the region, \u201cmodelled regions\u201d being "
        "the other countries of the run; its self-sufficiency also deducts the exports "
        "to non-modelled countries, which the model does not have; electrolytic "
        "hydrogen has no official statistic. "
        if refs else ""
    )
    parts.append(
        '<p class="p2h-note">Regions of the import caps: <b>EU</b> = the PatEx countries '
        "of the run together; each other modelled country on its own. Imports from "
        "outside the model enter at the region's own import components (world price). "
        "Inflow from / exports to modelled regions: gross gas and H2 pipeline flows "
        "across the region's border and, for oil, coal, methanol and NH3 (one EU-wide "
        "bus), the net annual flow of each non-EU country into or out of that bus. "
        + ("<b>Fossil gas</b>: origin in order of preference, not the model's own choice, "
           "which rests on nearly equal prices: the region's own production first (up to "
           "the national forecasts), then the surplus of Norway and the UK after the use "
           "of the other modelled countries, then the world market; net trade. "
           if first.gas_origin() else "")
        + "Vectors: " + html.escape(vectors) + "; a vector is capped where the cap column "
        "has a value (fossil gas, oil and coal have no import cap since 2026-12-03). "
        "Trade of H2, methanol and NH3 between modelled regions is reported but does not "
        "count in the cap use when the run sets <code>trade_outside_caps</code>. "
        "\u201cOf which green\u201d (gas, oil): the part of the flow that is biomethane, "
        "synthetic methane or non-fossil liquids, from the exporting region's yearly "
        "supply mix (green supply / all supply of the fuel in that region; mass balance, "
        "pipelines and refining excluded). " + europe + "Electricity is not capped: "
        "imports and exports are the positive and negative parts of the region's hourly "
        "net exchange over AC lines and DC links; their annual difference is the net import "
        "(hourly netting does not change it"
        + ("" if restricted else "; the gross pairwise flows are shown per year")
        + "). Self-sufficiency = domestic / (domestic + imports \u2212 exports), computed "
        "separately for electricity (domestic: net generation in the region) and molecules "
        "(domestic: primary fuels produced in the region plus electrolytic hydrogen; "
        "imports and exports: all fuel vectors). The chart above shows, for its regions, "
        "fossil gas, fossil oil, fossil fuels (gas + oil), hydrogen (domestic: "
        "electrolysis; H2 from methane reforming is a transformation of gas), ammonia "
        "(domestic: Haber-Bosch), green molecules = hydrogen + ammonia (domestic: "
        "electrolytic H2, the ammonia made from it not counted again; trade: H2 and NH3) "
        "and primary energy (domestic: primary production as Eurostat counts it: wind, "
        "solar, hydro, biomass, domestic fossil fuels, nuclear heat and ambient heat of "
        "heat pumps; trade: every vector, electricity included; the counterpart of "
        "Eurostat's energy dependence, net imports / gross available energy, without "
        "stock changes). No official methodology measures self-sufficiency on final "
        "energy (Eurostat, IEA, Commission), so the chart has no such panel. The gas and "
        "oil traded between modelled regions are split fossil / green by the exporter's "
        "yearly supply "
        "mix. Above 100 %: net exporter. Under "
        "molecules, the domestic supply and the two \u201cof which\u201d import rows are "
        "split per fuel vector (vectors above 0.05 TWh/a in one column, largest first). "
        + statistics + "The cap dual is the marginal value of one more MWh of import "
        "allowance.</p>"
    )
    return Html("".join(parts))
