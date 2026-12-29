"""Key figures of one scenario: the indicator table a scenario report opens on.

Rows are the KPIs of ``data/kpis.yaml`` merged with the project's ``kpis:``,
grouped as declared; columns are the planning horizons.  The same KPIs, read
through the same :func:`~pypsa2html.metrics.metric_series`, fill the
comparison report's table -- so a number never differs between the two.
"""

from __future__ import annotations

import html
import math
import re

import numpy as np
import pandas as pd

from ..metrics import SYSTEM, ContextScenarioData, evaluate_kpis
from .base import Html

#: Placeholder for a value the run does not provide.
MISSING = "–"


def fmt(value, decimals: int | None = None, *, signed: bool = False) -> str:
    """Display form of one key figure.

    Without ``decimals`` the precision follows the magnitude, so a 290 000
    MEUR objective and a 0.43 Mt capture both read with three or more
    significant digits.  Thousands are separated by a narrow space.
    """
    if value is None:
        return MISSING
    try:
        number = float(value)
    except (TypeError, ValueError):
        return MISSING
    if math.isnan(number) or math.isinf(number):
        return MISSING
    if decimals is None:
        magnitude = abs(number)
        decimals = 0 if magnitude >= 100 else 1 if magnitude >= 10 else 2 if magnitude >= 0.1 else 3
    if round(number, decimals) == 0:
        return "0"
    text = f"{number:,.{decimals}f}".replace(",", " ")
    if signed and number > 0:
        text = "+" + text
    return text


def kpi_label(kpi) -> tuple[str, bool]:
    """``(label, indented)``: a label starting with spaces is a sub-item."""
    raw = str(kpi.label)
    return raw.strip(), raw != raw.lstrip()


#: Readable names of the carbon-flow processes (``Value_Code`` of
#: ``processes_carbon.csv``) listed by the info icon of the capture lines: the
#: taxonomy's own labels repeat ("BECCUS" three times). A code without a name
#: here falls back to its ``Label``.
FLOW_PROCESS_NAMES = {
    "emmprocessccst": "industrial process emissions with capture",
    "emmccgtcc": "CCGT with capture",
    "emmsmrcc": "steam methane reforming with capture (blue hydrogen)",
    "emmgasccx": "gas for industry with capture",
    "emmgaschpatmcc": "gas CHP (district heating) with capture",
    "emmewastestm": "non-renewable waste CHP with capture",
    "emmiwfccst": "industry waste fuel with capture",
    "emmindbeccs": "solid biomass for industry with capture",
    "emmbmchpatmcc": "solid biomass CHP (district heating) with capture",
    "emmrwstccstm": "renewable waste CHP with capture",
    "emmbmliqcc": "biomass to liquid with capture",
    "emmbmsngccca": "biomass to gas (BioSNG) with capture",
    "emmbmmetccst": "biomass to methanol with capture",
    "emmbiogasatcc": "biogas upgrading with capture",
    "emmdac": "direct air capture",
}


def kpi_sources(ctx, kpi) -> list[str]:
    """Processes of the taxonomy whose edges a ``flow`` KPI counts, readable names
    in taxonomy order (empty for other sources)."""
    from ..metrics import _matches

    if not getattr(kpi, "info_sources", False) or kpi.source != "flow":
        return []
    tax = ctx.taxonomy
    processes = tax.processes_energy if kpi.kind == "energy" else tax.processes_carbon
    names: dict[str, None] = {}
    for _, edge in processes.iterrows():
        label = f"{edge['Source']}>{edge['Target']}>{edge['Type']}"
        if not any(_matches(label, r, kpi.match) for r in kpi.rows):
            continue
        if any(_matches(label, r, kpi.match) for r in kpi.exclude):
            continue
        code = edge["Value_Code"]
        names[FLOW_PROCESS_NAMES.get(code, str(edge["Label"]))] = None
    return list(names)


def info_icon(text: str = "", items: list[str] | None = None) -> str:
    """An ⓘ next to a label: hover, focus or tap shows ``text`` and ``items``."""
    if not text and not items:
        return ""
    body = f"<span>{html.escape(text)}</span>" if text else ""
    if items:
        body += "<ul>" + "".join(f"<li>{html.escape(i)}</li>" for i in items) + "</ul>"
    return (
        '<span class="p2h-info" tabindex="0" role="button" aria-label="What is counted">'
        f'i<span class="p2h-info-pop" role="tooltip">{body}</span></span>'
    )


def grouped(kpis) -> list[tuple[str, list]]:
    """KPIs in declaration order, grouped by ``group`` (first appearance)."""
    groups: dict[str, list] = {}
    for kpi in kpis:
        groups.setdefault(kpi.group, []).append(kpi)
    return list(groups.items())


def scenario_values(ctx, node: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``(system KPIs, node KPIs)`` of a live scenario, KPI x year columns."""
    key = ("key_figures", str(node))
    cached = ctx._files.get(key)
    if cached is None:
        data = ContextScenarioData(ctx)
        kpis = list(getattr(ctx.config, "kpis", []) or [])
        system = ctx._files.get(("key_figures", SYSTEM))
        if system is None:
            system = evaluate_kpis(data, SYSTEM, kpis)
            ctx._files[("key_figures", SYSTEM)] = system
        cached = (system, evaluate_kpis(data, node, kpis))
        ctx._files[key] = cached
    return cached


def scenario_table(ctx, node: str, section) -> Html | None:
    """KPI x horizon table of one scenario and region."""
    kpis = list(getattr(ctx.config, "kpis", []) or [])
    if not kpis:
        return None
    system, values = scenario_values(ctx, node)
    years = [str(y) for y in ctx.year_columns]
    rows_html: list[str] = []
    for group, members in grouped(kpis):
        body = []
        for kpi in members:
            table = system if kpi.scope == "system" else values
            if kpi.id not in table.index:
                continue
            series = table.loc[kpi.id]
            if series.isna().all():
                continue
            label, indent = kpi_label(kpi)
            cells = "".join(
                f'<td class="num">{fmt(series.get(y), kpi.decimals)}</td>' for y in years
            )
            sources = kpi_sources(ctx, kpi)
            if sources:  # the description heads the info box instead of a tooltip
                info = info_icon(kpi.description or "Counted here:", sources)
                title = ""
            else:
                info = ""
                title = f' title="{html.escape(kpi.description)}"' if kpi.description else ""
            body.append(
                f'<tr><td class="{"p2h-indent" if indent else ""}"{title}>'
                f"{html.escape(label)}{info}</td>"
                f'<td class="p2h-unit-col">{html.escape(kpi.unit)}</td>{cells}</tr>'
            )
        if body:
            rows_html.append(
                f'<tr class="p2h-group"><td colspan="{len(years) + 2}">'
                f"{html.escape(group)}</td></tr>"
            )
            rows_html.extend(body)
    if not rows_html:
        return None
    head = "".join(f'<th class="num">{html.escape(y)}</th>' for y in years)
    note = (
        '<p class="p2h-note">System figures are for the whole model; the others '
        "for the selected region. Every figure is also in <code>summary.csv</code> "
        "next to this page.</p>"
    )
    return Html(
        f'<table class="p2h-table"><thead><tr><th>Indicator</th><th>Unit</th>{head}'
        f"</tr></thead><tbody>{''.join(rows_html)}</tbody></table>{note}"
    )


# -- headline charts of the key-figures page ----------------------------------

#: Electricity generation groups of the mix chart, bottom of the stack first, with the
#: raw PyPSA-Eur supply carriers they collect (first match wins).  Storage
#: discharge (batteries, pumped hydro) is not generation and the AC/DC lines
#: are trade: they are left out, and trade appears as one net-import band.
_MIX_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("Solar PV", "#f9d002", ("solar*",)),
    ("Onshore wind", "#235ebc", ("onwind*",)),
    ("Offshore wind", "#6895dd", ("offwind*",)),
    ("Hydro", "#298c81", ("hydro", "ror")),
    ("Nuclear", "#ff8c00", ("nuclear*",)),
    ("Biomass", "#baa741", ("*biomass*",)),
    ("Waste", "#a19a6a", ("*waste*",)),
    ("Hydrogen", "#bf13a0", ("H2 *",)),
    ("Gas", "#e05b09", ("CCGT*", "OCGT", "*gas*")),
    ("Coal and lignite", "#545454", ("coal*", "lignite*")),
    ("Oil and methanol", "#9c9c9c", ("oil*", "*methanol*")),
)
_MIX_SKIP = ("AC", "DC", "PHS", "*battery discharger*", "V2G*")
_MIX_OTHER = ("Other", "#d0d0d0")
_MIX_IMPORT = ("Net imports", "#8c564b")


def _mix_group(carrier: str) -> str | None:
    import fnmatch

    if any(fnmatch.fnmatchcase(carrier, p) for p in _MIX_SKIP):
        return None
    for label, _colour, patterns in _MIX_GROUPS:
        if any(fnmatch.fnmatchcase(carrier, p) for p in patterns):
            return label
    return _MIX_OTHER[0]


def electricity_mix_table(ctx, node: str) -> pd.DataFrame | None:
    """Electricity generation by group plus net imports [TWh], group x year."""
    from .. import reference

    table = ContextScenarioData(ctx).table(str(node), "balance.electricity")
    if table is None or table.empty:
        return None
    years = [str(y) for y in ctx.year_columns]
    table = table.reindex(columns=years).fillna(0.0)
    table = reference.prepend_columns(ctx, str(node), "balance.electricity", table)
    labels = pd.Series(table.index.astype(str), index=table.index)
    supply = table.loc[labels.str.startswith("supply:")]
    groups = supply.index.str.slice(len("supply:")).map(_mix_group)
    keep = groups.notna()
    mix = supply.loc[keep].groupby(groups[keep]).sum()

    def rows(prefix, carriers):
        names = [f"{prefix}:{c}" for c in carriers]
        return table.reindex(names).fillna(0.0).sum()

    net_import = rows("supply", ("AC", "DC")) - rows("withdrawal", ("AC", "DC"))
    mix.loc[_MIX_IMPORT[0]] = net_import.clip(lower=0.0)
    order = [g[0] for g in _MIX_GROUPS] + [_MIX_OTHER[0], _MIX_IMPORT[0]]
    mix = mix.reindex([o for o in order if o in mix.index]) / 1e6  # MWh -> TWh
    return mix.loc[(mix > 0).any(axis=1)]


def electricity_mix(ctx, node: str, section):
    """Electricity supply mix as stacked areas over the horizons (statistics year first).

    One chart from the statistics year to the last horizon replaced the pie with one
    button per horizon (user, 2026-12-14): the change of the mix reads at a glance.
    """
    import plotly.graph_objects as go

    from .base import _layout, add_chart_data

    mix = electricity_mix_table(ctx, node)
    if mix is None or mix.empty:
        return None
    add_chart_data(ctx, node, section.title, section.unit, mix.T)
    colours = {g[0]: g[1] for g in _MIX_GROUPS} | dict([_MIX_OTHER, _MIX_IMPORT])
    mix = mix.clip(lower=0.0)
    years = [int(y) for y in mix.columns]
    fig = go.Figure()
    for group in mix.index:  # first group at the bottom of the stack
        fig.add_scatter(
            x=years, y=mix.loc[group].round(1).values, name=group, mode="lines",
            stackgroup="mix", line={"width": 0.5, "color": colours[group]},
            fillcolor=colours[group],
            hovertemplate=f"{html.escape(group)}: %{{y:,.0f}} TWh<extra></extra>",
        )
    total = mix.sum()
    fig.add_scatter(
        x=years, y=total.round(1).values, name="Total", mode="markers",
        marker={"size": 1, "color": "rgba(0,0,0,0)"}, showlegend=False,
        hovertemplate="Total: %{y:,.0f} TWh<extra></extra>",
    )
    _layout(fig, title="", unit=section.unit or "TWh/year", years=years)
    fig.update_layout(legend={"traceorder": "reversed"})
    return fig  # the section builder shades the statistics year


#: Panels of the key-figures capacity chart (GW): (title, technology groups).
#: Batteries show their AC power only (charging = discharging,
#: :data:`~pypsa2html.extract.tables.BATTERY_POWER_GROUPS`); their energy
#: capacity is in the storage chart next to it, not repeated here (user,
#: 2026-12-03). Electrolysis is rated on its electricity input.
_KF_POWER_PANELS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Solar PV", ("solar PV (ground)", "solar PV (rooftop)", "solar PV (tracking)")),
    ("Wind", ("onshore wind", "offshore wind")),
    ("Nuclear (electric output)", ("nuclear",)),
    ("Gas power plants (electric output)", ("CCGT", "OCGT", "gas CHP")),
    ("Electrolysis (electricity input)", ("electrolysis",)),
    ("Batteries: power (charge = discharge)", ("battery power",)),
)

#: Rows of the overview read from :func:`~pypsa2html.extract.tables.plant_capacity_table`
#: (electric output) instead of the fuel-side rating of the network table.
_KF_PLANT_ROWS = ("nuclear", "CCGT", "OCGT", "gas CHP")

#: Panels of the capacity overview that get two straight lines from the reference year
#: (user, 2026-12-07): the average deployment rate needed to reach the modelled capacity
#: of :data:`TREND_TARGET` (GW/year), and the recent deployment pace held constant
#: (MW/year per panel in the reference table :data:`TREND_TABLE`, rows = panel titles).
TREND_PANELS = ("Solar PV", "Wind")
TREND_TARGET = 2040
TREND_TABLE = "trend.capacity"
_TREND_STYLE = {
    "needed": {"color": "#333333", "dash": "dash"},
    "pace": {"color": "#c0392b", "dash": "dot"},
}


def trend_lines(table: pd.DataFrame, panels, ref_year: int, slopes: pd.Series | None,
                target: int = TREND_TARGET) -> dict[str, list[tuple]]:
    """Two straight lines from the reference-year capacity of each :data:`TREND_PANELS`
    panel, over the columns from ``ref_year`` to ``target`` (``C0`` = the panel's total
    in ``ref_year``):

    * ``needed``: ``C0 + n (y - ref_year)``, ``n = (C_target - C0) / (target -
      ref_year)`` the average deployment rate that reaches the modelled capacity of
      ``target`` (needs ``target`` among the columns);
    * ``pace``: ``C0 + s (y - ref_year)``, ``s`` the panel's row of ``slopes``
      (MW/year, recent deployment pace from statistics).

    Returns ``{panel title: [(kind, values by year column [MW], rate [MW/year]), ...]}``.
    A panel without capacity in ``ref_year`` gets no line.
    """
    columns = {str(c): c for c in table.columns}
    ref = str(ref_year)
    if ref not in columns:
        return {}
    years = sorted(int(c) for c in columns if c.isdigit() and ref_year <= int(c) <= target)
    out: dict[str, list[tuple]] = {}
    for title, techs in panels:
        if title not in TREND_PANELS:
            continue
        rows = [t for t in techs if t in table.index]
        if not rows:
            continue
        total = table.loc[rows].astype(float).sum(min_count=1)
        total.index = [str(c) for c in total.index]
        c0 = float(total.get(ref, np.nan))
        if not c0 > 0:
            continue
        lines = []
        end = float(total.get(str(target), np.nan))
        if end == end and target > ref_year:
            n = (end - c0) / (target - ref_year)
            lines.append(("needed", pd.Series(
                {str(y): c0 + n * (y - ref_year) for y in years}), n))
        slope = float(slopes.get(title, np.nan)) if slopes is not None else np.nan
        if slope == slope:
            lines.append(("pace", pd.Series(
                {str(y): c0 + slope * (y - ref_year) for y in years}), slope))
        if lines:
            out[title] = lines
    return out


def _trend_name(kind: str, ref_year: int, pace_years: str | None = None) -> str:
    if kind == "needed":
        return f"Average deployment needed, {ref_year}\u2013{TREND_TARGET}"
    if pace_years:
        return f"Recent deployment pace ({pace_years} average), continued from {ref_year}"
    return f"Recent deployment pace from {ref_year}, linear"


def _pace_years(sources) -> str | None:
    """Years of the recent-pace fit, from the source text of :data:`TREND_TABLE`
    ("... slope over 2023-2025 ..."), or ``None`` if it does not state them."""
    for text in sources:
        found = re.search(r"slope over (\d{4})-(\d{4})", text)
        if found:
            return f"{found[1]}\u2013{found[2]}"
    return None


#: Panels of the key-figures storage chart (GWh), one per storage type.  The EV
#: fleet's batteries are vehicles, not stationary storage: left out.
_KF_STORAGE_PANELS: tuple[str, ...] = (
    "Grid-scale battery",
    "H2 Store",
    "Thermal Energy Storage",
    "Pumped hydro storage",
    "Hydro reservoirs",
    "Gas storage",
    "Methanol storage",
)

_KF_STORAGE_TITLES = {
    "Grid-scale battery": "Batteries (utility and home)",
    "H2 Store": "Hydrogen",
    "Thermal Energy Storage": "Thermal",
}


def _capacity_panels(table: pd.DataFrame, panels, *, unit: str, height: int | None = None,
                     units: dict[str, str] | None = None,
                     lines: dict[str, list[tuple]] | None = None,
                     ref_year: int | None = None, pace_years: str | None = None):
    """Small multiples of stacked bars, one panel per group, own y-axis each.

    ``units`` gives the unit of panels that differ from ``unit`` (by title);
    such a panel always shows its unit on its y-axis.  ``lines`` adds
    :func:`trend_lines` to their panels (``ref_year`` and ``pace_years``, the
    years of the statistics behind it, name the pace line).
    """
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    from .base import FONT_SIZE, resolve_tech_color, tech_color_map

    data = table.astype(float) * 1e-3  # MW -> GW, MWh -> GWh
    years = [str(c) for c in data.columns]
    present = [(title, [t for t in techs if t in data.index]) for title, techs in panels]
    present = [(title, techs) for title, techs in present
               if techs and np.nansum(data.loc[techs].to_numpy()) > 0]
    if not present:
        return None
    cols = min(len(present), 4)
    rows = -(-len(present) // cols)
    if height is None:
        height = 420 * rows
    fig = make_subplots(rows=rows, cols=cols, subplot_titles=[p[0] for p in present],
                        horizontal_spacing=0.08, vertical_spacing=0.18)
    palette = tech_color_map()
    units = units or {}
    shown_lines: set[str] = set()
    for i, (title, techs) in enumerate(present):
        r, c = i // cols + 1, i % cols + 1
        panel_unit = units.get(title, unit)
        panel_lines = (lines or {}).get(title, [])
        for tech in techs:
            fig.add_trace(
                go.Bar(
                    x=years, y=data.loc[tech, years].values, name=tech[:1].upper() + tech[1:],
                    marker_color=resolve_tech_color(tech, palette),
                    hovertemplate="%{x}: %{y:,.1f} " + panel_unit + "<extra>" + tech + "</extra>",
                    offsetgroup=f"p{i}", legendgroup=tech,
                    showlegend=len(techs) > 1,
                ),
                row=r, col=c,
            )
        for kind, values, rate in panel_lines:
            name = _trend_name(kind, ref_year or int(values.index[0]), pace_years)
            per_year = f" {panel_unit}/year"
            colour = _TREND_STYLE[kind]["color"]
            extra = f"{name}: {rate * 1e-3:+,.2f}{per_year}"
            fig.add_trace(
                go.Scatter(
                    x=list(values.index), y=(values * 1e-3).values, mode="lines+markers",
                    name=name, legendgroup=f"trend-{kind}",
                    showlegend=f"trend-{kind}" not in shown_lines,
                    line={**_TREND_STYLE[kind], "width": 2}, marker={"size": 5},
                    hovertemplate="%{x}: %{y:,.1f} " + panel_unit + "<extra>" + extra
                    + "</extra>",
                ),
                row=r, col=c,
            )
            # the rate as an annotation (never clipped, light background over the
            # bars) at the middle of the line: the needed rate up-left of it, the recent
            # pace down-right.  The axis stays categorical like the other panels (bar
            # width, reference shading), so x is a fraction of the axis domain: a
            # category axis of n bars spans [-0.5, n - 0.5].
            if len(values) > 1 and all(y in years for y in values.index):
                i0, i1 = years.index(values.index[0]), years.index(values.index[-1])
                axis = fig.get_subplot(r, c).xaxis.plotly_name.replace("axis", "")
                above = kind == "needed"
                fig.add_annotation(
                    x=((i0 + i1) / 2 + 0.5) / len(years), xref=f"{axis} domain",
                    y=float(values.iloc[0] + values.iloc[-1]) / 2 * 1e-3,
                    text=f"{rate * 1e-3:+,.1f} {panel_unit}/yr", showarrow=False,
                    font={"size": 10, "color": colour}, bgcolor="rgba(255,255,255,0.75)",
                    borderpad=1, yanchor="bottom" if above else "top",
                    yshift=3 if above else -3, xanchor="right" if above else "left",
                    xshift=-3 if above else 3, row=r, col=c)
            shown_lines.add(f"trend-{kind}")
        show_unit = c == 1 or panel_unit != unit
        fig.update_yaxes(title_text=panel_unit if show_unit else None, rangemode="tozero",
                         row=r, col=c)
    fig.update_layout(
        barmode="relative", height=height, font={"size": FONT_SIZE},
        margin={"l": 60, "r": 30, "t": 60, "b": 50},
    )
    for annotation in fig.layout.annotations:
        if annotation.xref == "paper":  # subplot titles, not the deployment rates
            annotation.font.size = 14
    return fig


def capacity_overview(ctx, node: str, section):
    """Installed PV, wind, battery, electrolysis, nuclear and gas capacity per horizon."""
    from .. import reference
    from ..extract.tables import (
        BATTERY_POWER_GROUPS,
        network_capacity_table,
        plant_capacity_table,
    )
    from .base import add_chart_data

    table = network_capacity_table(ctx, node, "power")
    plants = plant_capacity_table(ctx, node)
    batteries = plant_capacity_table(ctx, node, BATTERY_POWER_GROUPS)
    if batteries is not None:
        plants = batteries if plants is None else pd.concat([plants, batteries])
    if table is not None:
        table = table.drop(index=[r for r in _KF_PLANT_ROWS if r in table.index])
    if plants is not None:
        table = plants if table is None else pd.concat([table, plants])
    table = reference.prepend_columns(ctx, node, "network_capacity.power", table)
    if table is None:
        return None
    techs = [t for _title, group in _KF_POWER_PANELS for t in group]
    shown = table.reindex([t for t in techs if t in table.index])
    if shown.empty:
        return None
    add_chart_data(ctx, node, section.title, section.unit, (shown * 1e-3).T)
    lines = {}
    pace_years = None
    ref_year = reference.year(ctx)
    if ref_year is not None:
        slopes = reference.values(ctx, node, TREND_TABLE)
        pace_years = _pace_years(reference.sources(ctx, node, [TREND_TABLE]))
        lines = trend_lines(shown, _KF_POWER_PANELS, ref_year, slopes)
        if any(kind == "pace" for ls in lines.values() for kind, _v, _r in ls):
            reference._mark_used(ctx, TREND_TABLE)  # its source under the chart
        frame = pd.DataFrame({f"{title}: {_trend_name(kind, ref_year, pace_years)}": [rate * 1e-3]
                              for title, ls in lines.items() for kind, _v, rate in ls},
                             index=[f"{ref_year}-{TREND_TARGET}"])
        if not frame.empty:
            add_chart_data(ctx, node, f"{section.title}: deployment rates", "GW/year", frame)
    return _capacity_panels(shown, _KF_POWER_PANELS, unit=section.unit or "GW",
                            lines=lines, ref_year=ref_year, pace_years=pace_years)


def storage_overview(ctx, node: str, section):
    """Storage energy capacity per type and horizon."""
    from ..extract.tables import network_capacity_table
    from .base import add_chart_data

    from .. import reference

    table = reference.prepend_columns(ctx, node, "network_capacity.storage",
                                      network_capacity_table(ctx, node, "storage"))
    if table is None:
        return None
    shown = table.reindex([t for t in _KF_STORAGE_PANELS if t in table.index])
    if shown.empty:
        return None
    add_chart_data(ctx, node, section.title, section.unit, (shown * 1e-3).T)
    panels = [(_KF_STORAGE_TITLES.get(t, t), (t,)) for t in _KF_STORAGE_PANELS]
    rows = -(-sum(1 for t in shown.index if shown.loc[t].sum() > 0) // 4)
    return _capacity_panels(shown, panels, unit=section.unit or "GWh", height=380 * max(rows, 1))


def renewable_share(ctx, node: str, section):
    """Share of renewable energy in gross final energy consumption, Eurostat SHARES
    method (:mod:`pypsa2html.res_share`), with the RES-E share beside it."""
    import plotly.graph_objects as go

    from .. import reference
    from ..res_share import renewable_share as compute
    from .base import FONT_SIZE, add_chart_data

    table = compute(ctx, node)
    if table is None or table.empty:
        return None
    frame = table[["overall", "electricity"]].copy()
    frame.index = [int(i) for i in frame.index]
    ref = reference.values(ctx, node, "indicator.res_share")
    if ref is not None and "overall" in ref.index:
        frame = reference.prepend_row_values(ctx, frame,
                                             ref.reindex(["overall", "electricity"]),
                                             "indicator.res_share")
        if "electricity" not in ref.index:  # no statistic: no bar rather than 0 %
            frame.loc[reference.year(ctx), "electricity"] = np.nan
    add_chart_data(ctx, node, section.title, "%", frame)
    add_chart_data(ctx, node, f"{section.title}: terms", "TWh/year",
                   table[["numerator", "GFCoE", "aviation", "aviation counted"]])
    years = [str(y) for y in frame.index]
    fig = go.Figure()
    for col, name, colour in (("overall", "Gross final energy consumption", "#2a9d8f"),
                              ("electricity", "Electricity (RES-E)", "#8ecae6")):
        fig.add_bar(x=years, y=frame[col].round(1).values, name=name, marker_color=colour,
                    text=[f"{v:.0f} %" if v == v else "" for v in frame[col].values],
                    textposition="outside",
                    hovertemplate="%{x}: %{y:.1f} %<extra>" + name + "</extra>")
    fig.update_layout(barmode="group", height=420, font={"size": FONT_SIZE},
                      yaxis={"title": "%", "range": [0, max(105.0, 1.1 * np.nanmax(
                          frame[["overall", "electricity"]].to_numpy(dtype=float),
                          initial=0.0))]},
                      legend={"orientation": "h", "y": -0.15},
                      margin={"l": 60, "r": 30, "t": 30, "b": 60})
    return fig
