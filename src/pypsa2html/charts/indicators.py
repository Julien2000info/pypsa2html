"""Indicator chart builders named in ``data/pages.yaml``.

Each function has the signature ``docs/INTERNALS.md`` section 4 defines --
``(ctx, node, section) -> Figure | Html | None`` -- and each one is reached
only when the manifest lists its section.  Section identity is the manifest's
business: the unique ``id`` is the anchor, and the page it sits on is where it
renders.
"""

from __future__ import annotations

import logging

import pandas as pd
import plotly.graph_objects as go

from .. import indicators, reference
from ..res_share import FEEDSTOCK
from .base import (
    add_chart_data,
    area_chart,
    combine_charts,
    ghg_area_chart,
    line_chart,
    stacked_bar,
)

logger = logging.getLogger(__name__)


def _data(ctx, node: str, section):
    """The indicator set, or ``None`` with a warning naming the section."""
    result = indicators.for_node(ctx, node)
    if result is None:
        logger.warning("section %s: no indicators for node %s", section.id, node)
    return result


def _single(ctx, node, section, frame, builder) -> go.Figure | None:
    """Record the numbers and build one figure, or return ``None``."""
    if frame is None or frame.empty or not len(frame.columns):
        logger.warning("section %s: nothing to plot for node %s", section.id, node)
        return None
    add_chart_data(ctx, node, section.title, section.unit, frame)
    return builder(ctx, frame, unit=section.unit)


def _variants(ctx, node, section, variants) -> go.Figure | None:
    """Record and build one figure per variant, behind a dropdown."""
    figures = []
    for label, frame in variants:
        if frame is None or frame.empty or not len(frame.columns):
            continue
        add_chart_data(ctx, node, f"{section.title} - {label}", section.unit, frame)
        figures.append((label, area_chart(ctx, frame, unit=section.unit)))
    if not figures:
        logger.warning("section %s: nothing to plot for node %s", section.id, node)
        return None
    return combine_charts(figures)


# ---------------------------------------------------------------------------
# Emissions
# ---------------------------------------------------------------------------


def ghg_by_sector(ctx, node: str, section) -> go.Figure | None:
    data = _data(ctx, node, section)
    if data is None:
        return None
    frame = reference.prepend_row(ctx, node, "indicator.ghg_sector", data.ghg_sector)
    return _single(ctx, node, section, frame, ghg_area_chart)


def ghg_by_sector_net(ctx, node: str, section) -> go.Figure | None:
    """CO2 by sector, net of the biogenic carbon (inventory convention); 2025 = inventory."""
    data = _data(ctx, node, section)
    if data is None:
        return None
    frame = reference.prepend_row(ctx, node, "indicator.ghg_sector", data.ghg_sector_net)
    return _single(ctx, node, section, frame, ghg_area_chart)


def ghg_by_source(ctx, node: str, section) -> go.Figure | None:
    data = _data(ctx, node, section)
    return None if data is None else _single(ctx, node, section, data.ghg_source, ghg_area_chart)


def ghg_cumulative_by_sector(ctx, node: str, section) -> go.Figure | None:
    data = _data(ctx, node, section)
    return (
        None if data is None else _single(ctx, node, section, data.ghg_sector_cum, ghg_area_chart)
    )


def ghg_cumulative_by_source(ctx, node: str, section) -> go.Figure | None:
    data = _data(ctx, node, section)
    return (
        None if data is None else _single(ctx, node, section, data.ghg_source_cum, ghg_area_chart)
    )


# ---------------------------------------------------------------------------
# Energy consumption
# ---------------------------------------------------------------------------


def renewable_share(ctx, node: str, section) -> go.Figure | None:
    """Renewable share of each final carrier, and of the system as a whole."""
    data = _data(ctx, node, section)
    return None if data is None else _single(ctx, node, section, data.ren_cov_ratio, line_chart)


def fec_by_origin(ctx, node: str, section) -> go.Figure | None:
    """Primary supply split into renewable, fossil and nuclear."""
    data = _data(ctx, node, section)
    return None if data is None else _single(ctx, node, section, data.gfec_breakdown, area_chart)


def domestic_share(ctx, node: str, section) -> go.Figure | None:
    """Share of each carrier's consumption covered from domestic supply."""
    data = _data(ctx, node, section)
    return None if data is None else _single(ctx, node, section, data.cov_ratio, line_chart)


def _ratio_frame(detail):
    """Map ``primary`` / ``electricity`` onto taxonomy codes for colours."""
    rename = {kind: code for kind, code in indicators.SELF_SUFFICIENCY_KINDS}
    return detail.ratio.rename(columns=rename)


def _add_autarky_line(fig: go.Figure | None) -> go.Figure | None:
    if fig is None:
        return None
    fig.add_hline(
        y=100,
        line_dash="dash",
        line_color="#888888",
        annotation_text="self-sufficient",
        annotation_position="top left",
    )
    return fig


def self_sufficiency(ctx, node: str, section) -> go.Figure | None:
    """Primary-energy and electricity self-sufficiency, unclipped percent."""
    data = _data(ctx, node, section)
    if data is None:
        return None
    frame = _ratio_frame(data.self_sufficiency)
    fig = _single(ctx, node, section, frame, line_chart)
    return _add_autarky_line(fig)


def self_sufficiency_balance(ctx, node: str, section) -> go.Figure | None:
    """Domestic supply versus net imports, for primary energy and electricity."""
    data = _data(ctx, node, section)
    if data is None:
        return None
    detail = data.self_sufficiency
    colors = {
        "Domestic": str(ctx.taxonomy.colors.get("prod", "#32bf84")),
        "Net imports": str(ctx.taxonomy.colors.get("imp", "#ffb07c")),
    }
    figures = []
    mode = indicators.nuclear_primary_mode(ctx)
    pe_label = f"Primary energy ({indicators.NUCLEAR_PRIMARY_LABELS[mode]})"
    for label, frame in (
        (pe_label, detail.primary),
        ("Electricity", detail.electricity),
    ):
        if frame is None or frame.empty:
            continue
        named = frame.rename(columns={"domestic": "Domestic", "net_import": "Net imports"})
        add_chart_data(ctx, node, f"{section.title} - {label}", section.unit, named)
        figures.append((label, stacked_bar(named.T, colors, section.unit, signed=True)))
    if not figures:
        logger.warning("section %s: nothing to plot for node %s", section.id, node)
        return None
    return combine_charts(figures)


def fec_by_sector(ctx, node: str, section) -> go.Figure | None:
    """All sectors together, then one variant per final carrier."""
    data = _data(ctx, node, section)
    if data is None:
        return None
    label = ctx.taxonomy.label
    matrix = _fec_matrix(ctx, node)
    variants = [("All energies", _ref_row(ctx, data.fec_sector, matrix, axis=0))]
    variants += [
        (label(code), _ref_row(ctx, frame, matrix, axis=0, only=code))
        for code, frame in data.fec_by_sector.items()
    ]
    return _variants(ctx, node, section, variants)


def secondary_mix(ctx, node: str, section) -> go.Figure | None:
    """One variant per secondary carrier: what produces it."""
    data = _data(ctx, node, section)
    if data is None:
        return None
    label = ctx.taxonomy.label
    variants = [(label(code), frame) for code, frame in data.sec_mix.items()]
    return _variants(ctx, node, section, variants)


def fec_by_carrier(ctx, node: str, section) -> go.Figure | None:
    """All carriers together, then one variant per demand sector."""
    data = _data(ctx, node, section)
    if data is None:
        return None
    label = ctx.taxonomy.label
    matrix = _fec_matrix(ctx, node)
    variants = [("All sectors", _ref_row(ctx, data.fec_carrier, matrix, axis=1))]
    variants += [
        (label(code), _ref_row(ctx, frame, matrix, axis=1, only=code))
        for code, frame in data.fec_by_carrier.items()
    ]
    return _variants(ctx, node, section, variants)


#: Lines of the direct electrification chart (user, 2026-12-10): label -> demand
#: sectors (DEMAND_SECTORS codes). Scope of the EU's final energy consumption (Eurostat
#: ``FEC_EED`` = FC_E + INTAVI - ambient heat; user, 2026-12-16): international aviation
#: in; non-energy uses (``neind``, :data:`FEEDSTOCK`) and shipping (``wati``) out. ``wati``
#: also holds domestic navigation, which the EU counts (0.5 % of the total in 2024): the
#: model does not separate it.
ELECTRIFICATION_SECTORS = {
    "Buildings (residential and tertiary)": ("res", "ter"),
    "Transport (road and rail)": ("tra", "ras"),
    "Industry (energy uses)": ("ind",),
    "Agriculture": ("agr",),
    "Aviation": ("avi",),
    "All sectors, incl. international aviation": ("res", "ter", "tra", "ras", "ind", "agr",
                                                  "avi", "ens"),
}
#: final energies counted as direct electricity (grid electricity, EV charging)
DIRECT_ELECTRICITY = ("elc_fe", "bev_fe")
#: final energies left out of the denominator (Eurostat's final energy has no ambient
#: heat: a heat pump counts by its electricity)
NOT_FINAL = ("pac_fe",)


def electrification_rate(ctx, node: str, section) -> go.Figure | None:
    """Direct electrification rate per sector [%]: electricity (incl. EV charging)
    over the sector's final energy without ambient heat and feedstock; the statistics year first
    when the reference file has the final-energy matrix."""
    data = _data(ctx, node, section)
    if data is None:
        return None
    matrix = _fec_matrix(ctx, node)
    per_sector = {}
    for code, frame in data.fec_by_carrier.items():
        frame = _ref_row(ctx, frame, matrix, axis=1, only=code)
        if frame is not None and not frame.empty:
            per_sector[code] = frame.astype(float)
    if not per_sector:
        return None
    years = sorted({int(y) for f in per_sector.values() for y in f.index})
    out = {}
    for label, codes in ELECTRIFICATION_SECTORS.items():
        elec = pd.Series(0.0, index=years)
        total = pd.Series(0.0, index=years)
        for code in codes:
            frame = per_sector.get(code)
            if frame is None:
                continue
            frame = frame.set_axis([int(y) for y in frame.index]).reindex(years).fillna(0.0)
            frame = frame.drop(columns=[c for c, s in FEEDSTOCK if s == code], errors="ignore")
            elec += frame.reindex(columns=list(DIRECT_ELECTRICITY)).fillna(0.0).sum(axis=1)
            total += frame.drop(columns=list(NOT_FINAL), errors="ignore").sum(axis=1)
        if (total > 1e-6).any():
            out[label] = (100.0 * elec / total.where(total > 1e-6)).round(2)
    if not out:
        return None
    frame = pd.DataFrame(out)
    frame.index.name = "year"
    return _single(ctx, node, section, frame, line_chart)


#: Reference table of final energy: rows ``<carrier>><sector>`` (FINAL_ENERGIES
#: and DEMAND_SECTORS codes), TWh/year.  Every final-energy view is cut from it.
FEC_MATRIX = "indicator.fec_matrix"


def _fec_matrix(ctx, node: str):
    """Reference final energy as a carrier x sector frame, or ``None``."""
    series = reference.values(ctx, node, FEC_MATRIX)
    if series is None:
        return None
    pairs = series.index.str.split(">", n=1, expand=True)
    frame = series.set_axis(pairs).unstack(fill_value=0.0)
    return frame.astype(float)


def _ref_row(ctx, frame, matrix, *, axis: int, only: str | None = None):
    """``frame`` with the reference year in front, cut from the carrier x sector matrix.

    ``axis=0`` sums carriers (columns = sectors), ``axis=1`` sums sectors
    (columns = carriers); ``only`` keeps one carrier (axis 0) or one sector
    (axis 1) instead of the sum.  A variant with no model column (``frame``
    empty) stays empty: the reference never creates a chart on its own.
    """
    if matrix is None or frame is None or frame.empty:
        return frame
    if only is not None and only not in (matrix.index if axis == 0 else matrix.columns):
        return frame
    if axis == 0:
        series = matrix.loc[only] if only is not None else matrix.sum(axis=0)
    else:
        series = matrix[only] if only is not None else matrix.sum(axis=1)
    return reference.prepend_row_values(ctx, frame, series, FEC_MATRIX)
