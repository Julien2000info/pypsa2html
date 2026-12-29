"""CO2 by sector, net of biogenic carbon (``Indicators.ghg_sector_net``)."""

import pandas as pd
import pytest

from pypsa2html.indicators import BIO_NET_REMOVAL, Indicators


def _frame(edges: dict[tuple[str, str, str], list[float]]) -> pd.DataFrame:
    cols = pd.MultiIndex.from_tuples(list(edges), names=("Source", "Target", "Type"))
    return pd.DataFrame(list(zip(*edges.values())), index=[2030, 2040], columns=cols)


def _indicators(ghg, co2) -> Indicators:
    return Indicators(ctx=None, node="XX", flows=pd.DataFrame(index=[2030, 2040]),
                      flows_co2=co2, flows_ghg=ghg)


def test_credits_move_to_burners_and_total_is_kept():
    ghg = _frame({
        # direct biomass in buildings, credited by its uptake
        ("res_ghg", "bm_ghg", ""): [10.0, 4.0],
        ("bmc_ghg", "bmc_ghg", ""): [12.0, 4.0],  # 2 Mt more taken up than burnt in 2030
        # gas pool: 30 + 10 Mt burnt, 8 Mt of biogas carbon in the pool
        ("ind_ghg", "gaz_pe", ""): [30.0, 30.0],
        ("tra_ghg", "gaz_pe", ""): [10.0, 10.0],
        ("blg_ghg", "blg_ghg", ""): [8.0, 50.0],
        # plastics at end of life on the oil code: not a burner
        ("ens_ghg", "pet_pe", ""): [5.0, 5.0],
        # inventory correction: bio carbon kept in products re-emitted (2030: 1 Mt)
        ("ind_ghg", "prd_ghg", ""): [1.0, 0.0],
    })
    co2 = _frame({
        ("blg_ghg", "gas_ghg", ""): [8.0, 50.0],  # 2040: more bio than burnt
    })
    ind = _indicators(ghg, co2)
    gross, net = ind.ghg_sector, ind.ghg_sector_net
    pd.testing.assert_series_equal(gross.sum(axis=1), net.sum(axis=1))
    assert "res_ghg" not in net.columns  # burnt biomass fully credited, row dropped
    assert net.at[2030, "ind_ghg"] == pytest.approx(30 - 8 * 30 / 40)
    assert net.at[2030, "tra_ghg"] == pytest.approx(10 - 8 * 10 / 40)
    assert net.at[2030, "ens_ghg"] == pytest.approx(5.0)
    # 2 Mt of uptake not burnt, 1 Mt of it re-emitted by the correction
    assert net.at[2030, BIO_NET_REMOVAL] == pytest.approx(-1.0)
    # 2040: burners net zero, the excess biogas carbon stays as a removal
    assert net.at[2040, "ind_ghg"] == pytest.approx(0.0)
    assert net.at[2040, BIO_NET_REMOVAL] == pytest.approx(-(50 - 40))
    assert not {"bmc_ghg", "blg_ghg"} & set(net.columns)
