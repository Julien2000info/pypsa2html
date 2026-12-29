"""``output.aggregate_pages`` and the key-figures headline charts (CAN-CLIMACT)."""

from __future__ import annotations

import pandas as pd

from pypsa2html.build import parent_nodes
from pypsa2html.charts.keyfigures import _mix_group
from pypsa2html.config import load_config
from pypsa2html.nodes import Node
from pypsa2html.pages import load_manifest
from pypsa2html.report.render import RenderedSection, render_page

NODES = [
    Node("FR00AC", "FR00AC"),
    Node("FR15AC", "FR15AC"),
    Node("DE00AC", "DE00AC"),
    Node("CH00AC", "CH00AC"),
    Node("FR", "France", aggregate=True, members=("FR00AC", "FR15AC")),
    Node("DE", "Germany", aggregate=True, members=("DE00AC",)),
    Node("EU", "EU countries", aggregate=True, members=("FR00AC", "FR15AC", "DE00AC")),
    Node("ALL", "All countries", aggregate=True, members=None),
]


def test_parent_is_the_smallest_group_else_study_wide():
    parents = parent_nodes(NODES)
    assert parents == {"FR00AC": "FR", "FR15AC": "FR", "DE00AC": "DE", "CH00AC": "ALL"}


def _page(page_id, node, minimal_config):
    manifest = load_manifest()
    return render_page(
        page=manifest[page_id],
        manifest=manifest,
        sections=[RenderedSection(id="s", title="S", body="")],
        node=node,
        nodes=NODES,
        scenario=load_config(minimal_config).scenarios[0],
        project=load_config(minimal_config).project,
        file_tag="run",
        aggregate_pages={"key_figures", "emissions"},
        parents=parent_nodes(NODES),
    )


def test_real_node_links_to_its_country_for_aggregate_pages(minimal_config):
    html = _page("costs", NODES[1], minimal_config)
    assert 'href="FR_key_figures_run.html"' in html
    assert 'href="FR_emissions_run.html"' in html
    assert 'href="FR15AC_costs_run.html"' in html


def test_aggregate_page_selector_lists_groups_only(minimal_config):
    html = _page("key_figures", NODES[4], minimal_config)
    assert '<option value="FR"' in html and '<option value="ALL"' in html
    assert '<option value="FR00AC"' not in html


def test_mix_groups():
    assert _mix_group("solar rooftop") == "Solar PV"
    assert _mix_group("offwind-dc") == "Offshore wind"
    assert _mix_group("urban central gas CHP CC") == "Gas"
    assert _mix_group("urban central solid biomass CHP") == "Biomass"
    assert _mix_group("OCGT methanol") == "Oil and methanol"
    assert _mix_group("ror") == "Hydro"
    for skipped in ("AC", "DC", "PHS", "battery discharger", "home battery discharger"):
        assert _mix_group(skipped) is None
    assert _mix_group("something new") == "Other"


# -- electricity trade and line losses of a region (2026-12-01) ----------------

def _toy_network():
    import pypsa

    n = pypsa.Network()
    n.set_snapshots(pd.RangeIndex(2))
    for bus in ("A1", "A2", "B"):
        n.add("Bus", bus, carrier="AC", location=bus)
    n.add("Line", "internal", bus0="A1", bus1="A2", x=0.1, s_nom=100)
    n.add("Line", "border", bus0="A2", bus1="B", x=0.1, s_nom=100)
    # internal line: 10 MW sent, 9 received (1 MW lost); border: 5 MW to B, 4.5 arrive
    n.lines_t.p0 = pd.DataFrame({"internal": [10.0, 10.0], "border": [5.0, 5.0]}, index=n.snapshots)
    n.lines_t.p1 = pd.DataFrame({"internal": [-9.0, -9.0], "border": [-4.5, -4.5]}, index=n.snapshots)
    return n


class _Resolver:
    def __init__(self, n):
        self.n = n

    def bus_nodes(self, buses):
        return buses.map(self.n.buses["location"])


def test_trade_counts_border_branches_only():
    from pypsa2html.extract.balance import import_export_series

    n = _toy_network()
    net = import_export_series(n, _Resolver(n), ["A1", "A2"])
    # 5 MW leave over the border; the internal line's 1 MW loss is not an export
    assert net.tolist() == [-5.0, -5.0]


def test_line_losses_inside_region_and_study_wide():
    from types import SimpleNamespace

    from pypsa2html.indicators import _line_losses

    n = _toy_network()
    n.snapshot_weightings.loc[:, :] = 1.0e6  # MWh -> TWh scaling in the function
    ctx = SimpleNamespace(
        networks={2030: n},
        horizons=[2030],
        locations_for=lambda node: {"A": ["A1", "A2"], "ALL": None}[node],
        is_aggregate=lambda node: True,
    )
    years = pd.Index([2030])
    assert _line_losses(ctx, "A", years).tolist() == [2.0]   # internal line only
    assert _line_losses(ctx, "ALL", years).tolist() == [3.0]  # both lines


def test_sankey_trade_merge_sums_pool_and_imports():
    from pypsa2html.charts.sankey import merge_trade

    cols = pd.MultiIndex.from_tuples(
        [("imp", "pet_fe", ""), ("eupi", "pet_fe", ""), ("eupi_ghg", "oil_ghg", ""),
         ("gimp_ghg", "gas_ghg", ""), ("prod", "spv_pe", "")],
        names=["Source", "Target", "Type"],
    )
    flows = pd.DataFrame([[1.0, 2.0, 0.5, 0.25, 3.0]], index=[2030], columns=cols)
    out = merge_trade(flows)
    assert out[("imp", "pet_fe", "")].iloc[0] == 3.0
    assert out[("cimp_ghg", "oil_ghg", "")].iloc[0] == 0.5
    assert out[("cimp_ghg", "gas_ghg", "")].iloc[0] == 0.25
    assert "eupi" not in out.columns.get_level_values("Source")


def test_pipeline_compression_at_the_sending_end():
    """Compression electricity of every pipeline whose port 2 is in the region."""
    from types import SimpleNamespace

    import pypsa

    from pypsa2html.indicators import _pipeline_compression

    n = pypsa.Network()
    n.set_snapshots(pd.RangeIndex(2))
    for bus, loc, carrier in [("A H2", "A", "H2"), ("B H2", "B", "H2"), ("A", "A", "AC"),
                              ("B", "B", "AC")]:
        n.add("Bus", bus, location=loc, carrier=carrier)
    n.add("Link", "A-B", bus0="A H2", bus1="B H2", bus2="A", efficiency2=-0.01,
          carrier="H2 pipeline", p_nom=100)
    n.add("Link", "B-A", bus0="B H2", bus1="A H2", bus2="B", efficiency2=-0.01,
          carrier="H2 pipeline", p_nom=100)
    n.links_t.p2 = pd.DataFrame({"A-B": [1.0, 1.0], "B-A": [0.5, 0.5]}, index=n.snapshots)
    n.snapshot_weightings.loc[:, :] = 1.0e6
    ctx = SimpleNamespace(networks={2030: n}, horizons=[2030],
                          locations_for=lambda node: {"A": ["A"], "ALL": None}[node],
                          is_aggregate=lambda node: True)
    years = pd.Index([2030])
    assert _pipeline_compression(ctx, "A", years).tolist() == [2.0]   # border link, A sends
    assert _pipeline_compression(ctx, "ALL", years).tolist() == [3.0]
