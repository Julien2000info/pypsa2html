"""Renewable share, Eurostat SHARES method (pypsa2html.res_share)."""

import pandas as pd
import pytest

from pypsa2html.res_share import carrier_shares


def _flows(entries):
    cols = pd.MultiIndex.from_tuples([k for k, _ in entries], names=["Source", "Target", "Type"])
    return pd.DataFrame([[v for _, v in entries]], index=[2040], columns=cols)


def test_res_e_deducts_rfnbo_electricity_and_counts_imports_in_the_denominator():
    f = _flows([
        (("spv_pe", "elc_se", ""), 80.0),
        (("ura_pe", "elc_se", "thm"), 20.0),
        (("imp", "elc_se", ""), 10.0),
        (("elc_se", "exp", ""), 5.0),
        (("batt_se", "elc_se", ""), 7.0),  # storage discharge: not generation
        (("elc_se", "hyd_se", "rr"), 14.0),
        (("elc_se", "per", "rr"), 6.0),
        (("elc_se", "elc_fe", ""), 85.0),
    ])
    s = carrier_shares(f, None, pd.Series(0.0, index=[2040]))
    # (80 - 20) / (100 + 10 - 5 - 20)
    assert s["elc"].iloc[0] == pytest.approx(60 / 85)
    # electrolytic hydrogen at the RES-E share
    assert s["hyd"].iloc[0] == pytest.approx(60 / 85)


def test_district_heat_counts_central_heat_pump_ambient_not_electricity():
    f = _flows([
        (("spv_pe", "elc_se", ""), 100.0),
        (("elc_se", "vap_se", ""), 30.0),   # heat pump output booked on electricity
        (("enc_pe", "vap_se", "chp"), 10.0),
        (("gaz_se", "vap_se", ""), 10.0),
        (("gaz_pe", "gaz_se", ""), 20.0),
        (("tes_se", "vap_se", ""), 5.0),    # storage: not an input
    ])
    s = carrier_shares(f, None, pd.Series(20.0, index=[2040]))
    assert s["vap"].iloc[0] == pytest.approx((10 + 20) / 50)
    assert s["gaz"].iloc[0] == 0.0


def test_pooled_oil_takes_the_study_wide_share():
    f = _flows([(("eupi", "pet_fe", ""), 100.0), (("ebf", "pet_fe", "bio"), 20.0)])
    study = {"pet": pd.Series(0.25, index=[2040])}
    s = carrier_shares(f, study, pd.Series(0.0, index=[2040]))
    assert s["pet"].iloc[0] == pytest.approx((20 + 25) / 120)


def test_res_e_reported_above_100_percent_in_a_net_exporter():
    f = _flows([
        (("win_pe", "elc_se", ""), 150.0),
        (("elc_se", "exp", ""), 50.0),
        (("elc_se", "elc_fe", ""), 100.0),
    ])
    s = carrier_shares(f, None, pd.Series(0.0, index=[2040]))
    assert s["_res_e_share"].iloc[0] == pytest.approx(1.5)  # as Eurostat reports it
    assert s["elc"].iloc[0] == pytest.approx(1.0)  # renewable fraction of a carrier


def test_clean_share_adds_nuclear_to_electricity_and_to_the_hydrogen_made_from_it():
    f = _flows([
        (("spv_pe", "elc_se", ""), 60.0),
        (("ura_pe", "elc_se", "thm"), 20.0),
        (("gaz_se", "elc_se", ""), 20.0),
        (("gaz_pe", "gaz_se", ""), 40.0),
        (("elc_se", "hyd_se", "rr"), 10.0),
        (("elc_se", "elc_fe", ""), 90.0),
    ])
    none = pd.Series(0.0, index=[2040])
    res, clean = carrier_shares(f, None, none), carrier_shares(f, None, none, nuclear=True)
    assert res["elc"].iloc[0] == pytest.approx(50 / 90)
    assert clean["elc"].iloc[0] == pytest.approx(70 / 90)
    assert clean["hyd"].iloc[0] == pytest.approx(70 / 90)
    assert clean["_elc_gfc"].iloc[0] == res["_elc_gfc"].iloc[0]
