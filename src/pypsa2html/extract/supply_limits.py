"""Imports per energy vector and self-sufficiency per supply region (PyPSA-Eur-CANEU).

PyPSA-Eur-CANEU's ``import_limits`` writes one ``GlobalConstraint`` of type
``import_limit`` per fuel and region (``carrier_attribute`` ``"fuel|EU:c1,c2,..."``
for the PatEx region, ``"fuel|GB"`` for a modelled country outside it). This module
evaluates on a solved network what each of those constraints counts, split by origin,
plus the electricity exchanged between the regions (not capped):

- imports from outside the model: the fuel's import components located in the region
  (the EU region also takes the components on EU-wide buses);
- inflow from the other modelled regions: gross gas / H2 pipeline inflow and, for the
  fuels on an EU-wide bus (the "pools": oil, coal, methanol, NH3), the net annual flow
  of each outside country into the pool (EU side) or out of it (that country);
- exports to the other modelled regions: the same flows the other way.

The component lists mirror ``scripts/_import_limits_config.py`` of PyPSA-Eur-CANEU
(``IMPORT_FUELS``, ``PIPELINES``, ``POOLS``) and the pool flow of
``solve_network.pool_net_flow``; keep them in step.

Self-sufficiency of a region, three indicators (each = domestic / (domestic + imports −
exports), TWh; net imports are annual, so hourly netting does not change them):

- **electricity**: domestic = net electricity generation in the region (generators on
  electricity buses, hydro dispatch, conversion links into electricity: thermal plants,
  CHP, nuclear, fuel cells; storage and grid links excluded); imports / exports = the
  parts of the region's hourly net exchange.
- **molecules** (fuels): domestic = primary fuels produced in the region (domestic gas,
  oil, coal, lignite, solid biomass, biogas) plus hydrogen from electrolysis (fuels made
  from it downstream are transformations, not counted again); imports / exports = every
  fuel vector of the table (from outside the model and from the other regions).
- **primary** (both together): domestic primary production over all vectors, as
  Eurostat's energy balances count it (``nrg_bal_c`` primary production): wind, solar,
  hydro, biomass, domestic fossil fuels, nuclear heat (the reactor's heat input) and
  ambient heat captured by heat pumps (heat output - electricity input; Eurostat
  product RA600). Imports and exports = every vector of the table, electricity
  included, so the ratio is primary production / (production + net imports): the
  counterpart of Eurostat's energy dependence, net imports / gross available energy
  (metadata sdg_07_50, 2026), without stock changes and with the fuels of
  international bunkers in the supply (the model's demand includes them).

Per group of fuel vectors (user, 2026-12-09, revised 2026-12-11;
:data:`SELF_SUFFICIENCY_GROUPS`), same formula; the gas and oil trade between modelled
regions is split fossil / green by the exporter's yearly mix
(:meth:`SupplyBalance.green_share`):

- **gas**, **oil**: fossil only. Domestic = the region's gas / oil production; imports =
  fossil imports from outside the model plus the fossil part of the inflow from the
  other regions; exports = the fossil part of the outflow.
- **fossil fuels**: gas and oil together (coal and lignite left out).
- **hydrogen**: domestic = electrolysis (as for the molecules; H2 from methane
  reforming is a transformation of gas); imports / exports = the H2 row.
- **ammonia**: domestic = the output of the Haber-Bosch links in the region
  (:data:`DOMESTIC_LINKS`); imports / exports = the NH3 row.
- **green molecules** (hydrogen + ammonia, user 2026-12-11): domestic = electrolytic
  H2 (the ammonia made from it is a transformation, not counted again); imports /
  exports = the H2 and NH3 rows.

Besides the regions of the caps, :meth:`SupplyBalance.self_sufficiency` adds
**Europe**: every modelled country together (EU-wide buses included). Flows between
modelled regions are internal to it, so its imports are those from outside the model
only, and it exports nothing.

**Origin of fossil gas: merit order, not the model's flows** (user, 2026-12-16). Every gas
supply of the model costs about the same, so its split by origin is a tie-break. The
run gives the *demand* for fossil gas; :meth:`SupplyBalance.gas_origin` then fills it with
(1) the EU's own production up to what is available, (2) the surplus of the other modelled
producers (Norway, UK) after their own use and that of the other modelled countries
(Switzerland), (3) the rest of the world. Available = the run's ``domestic_limit``
constraints, the EU's replaced by ``eu_gas`` when given (latest caps). Needs those
constraints; without them the model's flows are kept. Biomethane and synthetic methane
flows, total gas use, costs and emissions are the model's. Trade between regions is net.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

#: fuel -> (component, carriers) counted as import (PyPSA-Eur-CANEU ``IMPORT_FUELS``)
IMPORT_FUELS = {
    "gas": ("Generator", ["gas"]),
    "oil": ("Generator", ["oil primary", "oil"]),
    "coal": ("Generator", ["coal"]),
    "H2": ("Generator", ["import H2"]),
    "NH3": ("Generator", ["import NH3"]),
    "synthetic gas": ("Link", ["import gas"]),
    "synthetic oil": ("Link", ["import oil"]),
    "methanol": ("Link", ["import methanol"]),
    "solid biomass": ("Link", ["solid biomass import"]),
    "biogas": ("Link", ["import biogas"]),
    "bioliquids": ("Link", ["import bioliquids"]),
}
PIPELINES = {
    "gas": ["gas pipeline", "gas pipeline new"],
    "H2": ["H2 pipeline", "H2 pipeline retrofitted"],
}
POOLS = {
    "oil": ["oil primary", "oil"],
    "coal": ["coal", "lignite"],
    "methanol": ["methanol"],
    "NH3": ["NH3"],
}
#: component -> static table attribute
STATIC = {"Generator": "generators", "Link": "links"}
#: carriers of the cross-border electricity branches
ELECTRICITY_LINKS = ["DC"]
#: generator carriers that are not domestic primary production
NOT_DOMESTIC = {c for _, cs in IMPORT_FUELS.values() for c in cs} | {"uranium"}

COLUMNS = [
    "imports from outside the model",
    "inflow from modelled regions",
    "of which green, inflow",
    "total imports",
    "cap",
    "cap use [%]",
    "cap dual [EUR/MWh]",
    "exports to modelled regions",
    "of which green, exports",
]

#: mixed carriers (fossil and green molecules on the same buses): supply components
#: whose share in the exporting region's yearly supply splits the flows between regions
#: (mass balance, as ``co2_by_sector`` books the bio credits). Pipelines and
#: transformations (refining) are not supply; fossil oil is counted at the primary step.
MIXED_SUPPLY = {
    "gas": {
        "fossil": ("Generator", ["gas", "gas production"]),
        "green": ("Link", ["biogas to gas", "biogas to gas CC", "Sabatier",
                           "methanation", "BioSNG", "BioSNG CC", "import gas",
                           "import biogas"]),
        #: the electrofuel part of "green" (made from hydrogen)
        "electro": ["Sabatier", "methanation", "import gas"],
        "buses": ["gas"],
    },
    "oil": {
        "fossil": ("Generator", ["oil primary", "oil", "oil production"]),
        "green": ("Link", ["Fischer-Tropsch", "electrobiofuels", "biomass to liquid",
                           "biomass to liquid CC", "import oil", "import bioliquids"]),
        "green_generators": ["unsustainable bioliquids"],
        #: electrobiofuels (biomass carbon with added H2) stay on the bio side
        "electro": ["Fischer-Tropsch", "import oil"],
        "buses": ["oil primary", "oil"],
    },
}

#: groups whose domestic production is the output of links in the region, not
#: domestic vectors (:meth:`SupplyBalance.molecules_domestic_vectors`)
DOMESTIC_LINKS = {"ammonia": ["Haber-Bosch"]}
#: self-sufficiency per group of fuel vectors: group -> (domestic vectors, import
#: vectors counted whole, mixed vectors counted by part: "fossil", "green" or "electro")
SELF_SUFFICIENCY_GROUPS = {
    "gas": (("gas",), (), (("gas", "fossil"),)),
    "oil": (("oil",), (), (("oil", "fossil"),)),
    "fossil fuels": (("gas", "oil"), (), (("gas", "fossil"), ("oil", "fossil"))),
    "hydrogen": (("H2",), ("H2",), ()),
    "ammonia": ((), ("NH3",), ()),
    "green molecules": (("H2",), ("H2", "NH3"), ()),
}
#: heat-pump links: their ambient heat (output - electricity input) is primary production
HEAT_PUMP = "heat pump"


#: generator carrier (pattern) -> fuel vector of the domestic molecules, named as the
#: vectors of :data:`IMPORT_FUELS`; first match wins, any other carrier keeps its name
DOMESTIC_VECTORS = (
    ("gas production", "gas"),
    ("oil production", "oil"),
    ("coal", "coal"),
    ("lignite", "coal"),
    ("biogas", "biogas"),
    ("bioliquids", "bioliquids"),
    ("solid biomass", "solid biomass"),
    ("bio carbon", "solid biomass"),
)


def domestic_vector(carrier: str) -> str:
    """Fuel vector of a domestic-supply generator carrier (:data:`DOMESTIC_VECTORS`)."""
    for pattern, vector in DOMESTIC_VECTORS:
        if pattern in str(carrier):
            return vector
    return str(carrier)


#: name of the region of all modelled countries together
EUROPE = "Europe"


@dataclass(frozen=True)
class Region:
    name: str  # "EU", a country code or EUROPE
    countries: frozenset[str]

    @property
    def is_eu(self) -> bool:
        return self.name == "EU"

    @property
    def is_whole(self) -> bool:
        """All modelled countries: no flow between modelled regions crosses it."""
        return self.name == EUROPE

    @property
    def has_eu_buses(self) -> bool:
        """Components on EU-wide buses (no country) belong to the region."""
        return self.is_eu or self.is_whole


def regions(n) -> list[Region]:
    """Supply regions of the run, from the ``import_limit`` constraints (EU first)."""
    glcs = n.global_constraints
    if glcs.empty or "import_limit" not in set(glcs.type):
        return []
    found = {}
    for attr in glcs.carrier_attribute[glcs.type == "import_limit"]:
        _, _, region = str(attr).partition("|")
        if not region:
            continue
        if region.startswith("EU:"):
            found["EU"] = Region("EU", frozenset(region[3:].split(",")))
        else:
            found[region] = Region(region, frozenset([region]))
    return sorted(found.values(), key=lambda r: (not r.is_eu, r.name))


def _bus_country(n, buses: pd.Series) -> pd.Series:
    """Country of buses through their location (NaN for EU-wide buses)."""
    location = buses.map(n.buses.location).replace("", np.nan).fillna(buses)
    location = location.where(location.isin(n.buses.index))
    return location.map(n.buses.country).replace("", np.nan)


def component_countries(n, component: str) -> pd.Series:
    """Country of each component: ``location`` (``"EU"``: none), else its first port
    on a located bus (PyPSA-Eur-CANEU ``component_countries``)."""
    static = getattr(n, STATIC[component])
    out = pd.Series(np.nan, index=static.index, dtype=object)
    explicit_eu = pd.Series(False, index=static.index)
    if "location" in static:
        loc = static["location"].fillna("")
        explicit_eu = loc == "EU"
        located = loc.where(loc != "", np.nan).dropna()
        out = _bus_country(n, located).reindex(static.index)
    ports = (
        ["bus"]
        if component == "Generator"
        else ["bus1", "bus0"]
        + sorted(c for c in static if c.startswith("bus") and c[3:].isdigit() and int(c[3:]) > 1)
    )
    for port in ports:
        if port not in static:
            continue
        missing = out.isna() & ~explicit_eu
        if not missing.any():
            break
        out[missing] = _bus_country(n, static.loc[missing, port]).values
    return out.astype(object)


def _in_region(where: pd.Series, region: Region) -> pd.Series:
    return where.isin(region.countries) | (where.isna() if region.has_eu_buses else False)


def _energy(frame: pd.DataFrame, weights: pd.Series) -> pd.Series:
    """Weighted sum over snapshots per column [MWh]."""
    if frame.empty:
        return pd.Series(dtype=float)
    return frame.mul(weights, axis=0).sum()


class SupplyBalance:
    """Imports, exports and domestic production per region of one solved network."""

    def __init__(self, n, eu_gas: float | None = None):
        self.n = n
        #: gas the EU region can produce [TWh/a] (``None``: the run's caps)
        self.eu_gas = eu_gas
        self._gas_origin: dict | None = None
        self.w = n.snapshot_weightings.generators
        self.nyears = float(self.w.sum()) / 8760.0
        self.regions = regions(n)
        self.gen_ct = component_countries(n, "Generator")
        self.link_ct = component_countries(n, "Link")
        self.gen_e = _energy(n.generators_t.p, self.w).reindex(n.generators.index).fillna(0.0)
        self.bus_ct = _bus_country(n, pd.Series(n.buses.index, n.buses.index))
        self._pool_net: dict[str, pd.Series] = {}
        self._own: dict[tuple[str, str, str], tuple[float, float]] = {}
        #: region tables by region names: the same on every report node, built once
        self._tables: dict[tuple[str, ...], pd.DataFrame] = {}

    def _twh(self, mwh: float) -> float:
        return float(mwh) / 1e6 / self.nyears

    def _link_out(self, links, port: int = 1) -> pd.Series:
        """Energy delivered at ``bus<port>`` [MWh] (``-p<port>``)."""
        p = getattr(self.n.links_t, f"p{port}")
        return -_energy(p.reindex(columns=links, fill_value=0.0), self.w)

    def pool_net(self, pool: str) -> pd.Series:
        """Net annual flow of each outside country into ``pool`` [MWh]."""
        if pool in self._pool_net:
            return self._pool_net[pool]
        n = self.n
        buses = n.buses.index[n.buses.carrier.isin(POOLS[pool])]
        buses = set(buses[self.bus_ct.reindex(buses).isna().values])
        outside = sorted({c for r in self.regions if not r.is_eu for c in r.countries})
        net = {}
        for c in outside:
            total, seen = 0.0, False
            gens = n.generators.index[n.generators.bus.isin(buses) & self.gen_ct.eq(c).values]
            if len(gens):
                total += self.gen_e[gens].sum()
                seen = True
            for col in sorted(c_ for c_ in n.links if c_.startswith("bus") and c_[3:].isdigit()):
                links = n.links.index[n.links[col].isin(buses) & self.link_ct.eq(c).values]
                if links.empty:
                    continue
                total += self._link_out(links, int(col[3:])).sum()  # -p_k: supply into the bus
                seen = True
            if seen:
                net[c] = total
        self._pool_net[pool] = pd.Series(net, dtype=float)
        return self._pool_net[pool]

    def green_share(self, fuel: str, region: Region, part: str = "green") -> float:
        """Green share of a region's yearly supply of a mixed carrier (gas, oil): its own
        supply (:meth:`_own_supply`) plus what it receives from the other modelled
        regions at their own mix (one step: transit countries such as CH pass on the
        fossil gas they receive). NaN for other fuels or no supply. ``part="electro"``:
        the electrofuel share instead (``MIXED_SUPPLY[fuel]["electro"]``)."""
        if fuel not in MIXED_SUPPLY:
            return np.nan
        green, total = self._own_supply(fuel, region, part)
        n = self.n
        if fuel in PIPELINES and not region.is_whole:
            pipes = n.links[n.links.carrier.isin(PIPELINES[fuel])]
            c0, c1 = pipes.bus0.map(self.bus_ct), pipes.bus1.map(self.bus_ct)
            into = pipes.index[~c0.isin(region.countries) & c0.notna()
                               & c1.isin(region.countries)]
            delivered = self._link_out(into)
            for i in into:
                src = self._region_of(c0[i])
                if src is None:
                    continue
                g_, t_ = self._own_supply(fuel, src, part)
                total += delivered.get(i, 0.0)
                green += delivered.get(i, 0.0) * (g_ / t_ if t_ > 0 else 0.0)
        pool = {"oil": "oil"}.get(fuel)
        if pool and not region.is_whole:
            net = self.pool_net(pool)
            if region.is_eu:
                for c, v in net.clip(lower=0).items():
                    src = self._region_of(c)
                    if src is None:
                        continue
                    g_, t_ = self._own_supply(fuel, src, part)
                    total += v
                    green += v * (g_ / t_ if t_ > 0 else 0.0)
            else:
                v = max(0.0, -net.get(region.name, 0.0))
                eu = next((r for r in self.regions if r.is_eu), None)
                if v and eu is not None:
                    g_, t_ = self._own_supply(fuel, eu, part)
                    total += v
                    green += v * (g_ / t_ if t_ > 0 else 0.0)
        return float(green / total) if total > 0 else np.nan

    def _own_supply(self, fuel: str, region: Region,
                    part: str = "green") -> tuple[float, float]:
        """(green, green + fossil) supply of a mixed carrier [MWh] by the components
        located in the region (the EU region also takes those on EU-wide buses);
        ``part="electro"``: (electrofuels, green + fossil). Cached."""
        key = (fuel, region.name, part)
        if key not in self._own:
            self._own[key] = self._build_own_supply(fuel, region, part)
        return self._own[key]

    def _build_own_supply(self, fuel: str, region: Region,
                          part: str) -> tuple[float, float]:
        spec = MIXED_SUPPLY[fuel]
        n = self.n
        buses = n.buses.index[n.buses.carrier.isin(spec["buses"])]
        g = n.generators
        fossil_g = g.index[g.carrier.isin(spec["fossil"][1]) & g.bus.isin(buses)]
        fossil_g = fossil_g[_in_region(self.gen_ct.reindex(fossil_g), region).values]
        fossil = self.gen_e.reindex(fossil_g).clip(lower=0).sum()
        green_g = g.index[g.carrier.isin(spec.get("green_generators", [])) & g.bus.isin(buses)]
        green_g = green_g[_in_region(self.gen_ct.reindex(green_g), region).values]
        green = self.gen_e.reindex(green_g).clip(lower=0).sum()
        electro = 0.0
        for col in sorted(c for c in n.links if c.startswith("bus") and c[3:].isdigit()):
            links = n.links.index[n.links.carrier.isin(spec["green"][1])
                                  & n.links[col].isin(buses)]
            links = links[_in_region(self.link_ct.reindex(links), region).values]
            if len(links):
                out = self._link_out(links, int(col[3:])).clip(lower=0)
                green += out.sum()
                electro += out[n.links.carrier.reindex(out.index)
                               .isin(spec.get("electro", [])).values].sum()
        return float(electro if part == "electro" else green), float(fossil + green)

    def _region_of(self, country) -> Region | None:
        for r in self.regions:
            if country in r.countries:
                return r
        return None

    def gas_available(self) -> dict[str, float]:
        """Fossil gas each region can produce [TWh/a] (``domestic_limit`` constraints,
        the EU's replaced by ``eu_gas``); empty without constraints."""
        glcs = self.n.global_constraints
        out: dict[str, float] = {}
        if glcs.empty:
            return out
        for _, row in glcs[glcs.type == "domestic_limit"].iterrows():
            fuel, _, where = str(row.carrier_attribute).partition("|")
            if fuel != "gas" or not where:
                continue
            country = where[3:].split(",")[0] if where.startswith("EU:") else where
            region = self._region_of(country)
            if region is not None:
                out[region.name] = out.get(region.name, 0.0) + self._twh(row.constant)
        if out and self.eu_gas is not None:
            out["EU"] = float(self.eu_gas)
        return out

    def _model_gas(self, region: Region) -> float:
        """Fossil gas used in the region [TWh/a], from the model's flows."""
        row = self._model_fuel_row("gas", region)
        green_in, green_out = (0.0 if pd.isna(row[c]) else row[c] for c in (
            "of which green, inflow", "of which green, exports"))
        return (float(self._model_domestic_vectors(region).get("gas", 0.0))
                + row["imports from outside the model"]
                + row["inflow from modelled regions"] - green_in
                - row["exports to modelled regions"] + green_out)

    def gas_origin(self) -> dict[str, dict[str, float]]:
        """Fossil gas per region in merit order [TWh/a] (module docstring): ``domestic``,
        ``inflow`` (from modelled regions), ``world``, ``exports``, and for the producers
        outside the EU ``surplus`` = what they can send to the EU. Empty: model flows."""
        if self._gas_origin is None:
            self._gas_origin = self._build_gas_origin()
        return self._gas_origin

    def _build_gas_origin(self) -> dict[str, dict[str, float]]:
        can = self.gas_available()
        eu = next((r for r in self.regions if r.is_eu), None)
        if not can or eu is None:
            return {}
        others = [r for r in self.regions if not r.is_eu]
        used = {r.name: max(0.0, self._model_gas(r)) for r in self.regions}
        whole = self.europe()
        if whole is not None and (rest := sum(used[r.name] for r in others)) > 0:
            # pipeline use and the green split: the countries add up to the total supply
            total = max(0.0, self._model_gas(whole) - used["EU"])
            used.update({r.name: used[r.name] * total / rest for r in others})
        own = {k: min(v, can.get(k, 0.0)) for k, v in used.items()}
        spare = {r.name: can.get(r.name, 0.0) - own[r.name] for r in others}
        short = {r.name: used[r.name] - own[r.name] for r in others}
        all_spare, all_short = sum(spare.values()), sum(short.values())
        between = min(all_spare, all_short)  # e.g. Norway -> UK, Switzerland
        surplus = all_spare - between
        to_eu = min(used["EU"] - own["EU"], surplus)
        out = {"EU": {"domestic": own["EU"], "inflow": to_eu, "exports": 0.0,
                      "world": used["EU"] - own["EU"] - to_eu}}
        for r in others:
            part = spare[r.name] / all_spare if all_spare > 0 else 0.0
            got = short[r.name] * between / all_short if all_short > 0 else 0.0
            sent = part * (between + to_eu)
            out[r.name] = {"domestic": own[r.name] + sent, "inflow": got, "exports": sent,
                           "world": short[r.name] - got, "surplus": part * surplus}
        out[EUROPE] = {"domestic": sum(v["domestic"] for v in out.values()), "inflow": 0.0,
                       "world": sum(v["world"] for v in out.values()), "exports": 0.0}
        return out

    def fuel_row(self, fuel: str, region: Region) -> dict:
        """Imports and exports of one vector; fossil gas in merit order
        (:meth:`gas_origin`), everything else as the model has it."""
        row = self._model_fuel_row(fuel, region)
        origin = self.gas_origin().get(region.name) if fuel == "gas" else None
        if origin:
            green_in, green_out = (0.0 if pd.isna(row[c]) else row[c] for c in (
                "of which green, inflow", "of which green, exports"))
            row["imports from outside the model"] = origin["world"]
            row["inflow from modelled regions"] = origin["inflow"] + green_in
            row["exports to modelled regions"] = origin["exports"] + green_out
            row["total imports"] = origin["world"] + origin["inflow"] + green_in
        return row

    def _model_fuel_row(self, fuel: str, region: Region) -> dict:
        n = self.n
        component, carriers = IMPORT_FUELS[fuel]
        static = getattr(n, STATIC[component])
        index = static.index[static.carrier.isin(carriers)]
        where = (self.gen_ct if component == "Generator" else self.link_ct).reindex(index)
        index = index[_in_region(where, region).values]
        if component == "Generator":
            world = self.gen_e.reindex(index).sum()
        else:
            world = self._link_out(index).sum()
        inflow = outflow = 0.0
        mixed = fuel in MIXED_SUPPLY and not region.is_whole
        own_share = self.green_share(fuel, region) if mixed else np.nan
        own_electro = self.green_share(fuel, region, "electro") if mixed else np.nan
        green_in = green_out = electro_in = electro_out = 0.0

        def share_of(country, part: str = "green") -> float:
            r = self._region_of(country)
            s_ = self.green_share(fuel, r, part) if r is not None else np.nan
            return 0.0 if np.isnan(s_) else s_

        def nz(x: float) -> float:
            return 0.0 if np.isnan(x) else x

        if fuel in PIPELINES:
            pipes = n.links[n.links.carrier.isin(PIPELINES[fuel])]
            c0, c1 = pipes.bus0.map(self.bus_ct), pipes.bus1.map(self.bus_ct)
            in0, in1 = c0.isin(region.countries), c1.isin(region.countries)
            into = pipes.index[~in0 & c0.notna() & in1]
            out_of = pipes.index[in0 & ~in1 & c1.notna()]
            delivered = self._link_out(into)
            inflow += delivered.sum()
            sent = _energy(n.links_t.p0.reindex(columns=out_of, fill_value=0.0), self.w)
            outflow += sent.sum()
            if mixed:
                shares = {c: share_of(c) for c in c0[into].unique()}
                green_in += sum(delivered.get(i, 0.0) * shares[c0[i]] for i in into)
                green_out += sent.sum() * nz(own_share)
                shares = {c: share_of(c, "electro") for c in c0[into].unique()}
                electro_in += sum(delivered.get(i, 0.0) * shares[c0[i]] for i in into)
                electro_out += sent.sum() * nz(own_electro)
        pool = {"oil": "oil", "coal": "coal", "methanol": "methanol", "NH3": "NH3"}.get(fuel)
        if pool and not region.is_whole:  # the pools are internal to Europe
            net = self.pool_net(pool)
            own = 0.0 if np.isnan(own_share) else own_share
            if region.is_eu:
                inflow += net.clip(lower=0).sum()
                outflow += (-net).clip(lower=0).sum()
                if mixed:
                    green_in += sum(v * share_of(c) for c, v in net.clip(lower=0).items())
                    green_out += (-net).clip(lower=0).sum() * own
                    electro_in += sum(v * share_of(c, "electro")
                                      for c, v in net.clip(lower=0).items())
                    electro_out += (-net).clip(lower=0).sum() * nz(own_electro)
            else:
                c = region.name
                inflow += max(0.0, -net.get(c, 0.0))
                outflow += max(0.0, net.get(c, 0.0))
                if mixed:
                    eu = next((r for r in self.regions if r.is_eu), None)
                    for part in ("green", "electro"):
                        eu_share = (self.green_share(fuel, eu, part) if eu is not None
                                    else np.nan)
                        got = max(0.0, -net.get(c, 0.0)) * nz(eu_share)
                        sent_ = max(0.0, net.get(c, 0.0)) * (
                            own if part == "green" else nz(own_electro))
                        if part == "green":
                            green_in += got
                            green_out += sent_
                        else:
                            electro_in += got
                            electro_out += sent_
        glcs = n.global_constraints
        name = glcs.index[
            (glcs.type == "import_limit")
            & glcs.carrier_attribute.str.startswith(f"{fuel}|")
            & glcs.carrier_attribute.str.partition("|")[2].map(
                lambda r: (r.startswith("EU:") if region.is_eu else r == region.name)
            )
        ]
        cap = self._twh(glcs.at[name[0], "constant"]) if len(name) else np.nan
        mu = abs(float(glcs.at[name[0], "mu"])) if len(name) else np.nan
        total = self._twh(world + inflow)
        # `import_limits.trade_outside_caps` (PyPSA-Eur-CANEU): trade of these fuels
        # between modelled regions is reported but does not count in the cap
        untraded = set((getattr(n, "meta", {}) or {}).get("import_limits", {}).get(
            "trade_outside_caps", []) or [])
        counted = self._twh(world) if fuel in untraded else total
        return {
            "imports from outside the model": self._twh(world),
            "inflow from modelled regions": self._twh(inflow),
            "of which green, inflow": self._twh(green_in) if mixed else np.nan,
            "total imports": total,
            "cap": cap,
            "cap use [%]": 100.0 * counted / cap if cap and cap > 1e-9 else np.nan,
            "cap dual [EUR/MWh]": mu,
            "exports to modelled regions": self._twh(outflow),
            "of which green, exports": self._twh(green_out) if mixed else np.nan,
            "of which electrofuel, inflow": self._twh(electro_in) if mixed else np.nan,
            "of which electrofuel, exports": self._twh(electro_out) if mixed else np.nan,
        }

    def electricity_row(self, region: Region) -> dict:
        """Hourly net exchange of the region over AC lines and DC links: imports and
        exports are its positive and negative parts [TWh/a]; max import in GW."""
        n = self.n
        net = pd.Series(0.0, index=n.snapshots)
        branches = [("lines", n.lines)]
        branches.append(("links", n.links[n.links.carrier.isin(ELECTRICITY_LINKS)]))
        for kind, df in branches:
            if df.empty:
                continue
            c0, c1 = df.bus0.map(self.bus_ct), df.bus1.map(self.bus_ct)
            in0, in1 = c0.isin(region.countries), c1.isin(region.countries)
            t = getattr(n, f"{kind}_t")
            at1 = df.index[~in0 & c0.notna() & in1]  # enters the region at bus1
            at0 = df.index[in0 & ~in1 & c1.notna()]  # enters the region at bus0
            net -= t.p1.reindex(columns=at1, fill_value=0.0).sum(axis=1)
            net -= t.p0.reindex(columns=at0, fill_value=0.0).sum(axis=1)
        imports = float(net.clip(lower=0).mul(self.w).sum())
        exports = float((-net).clip(lower=0).mul(self.w).sum())
        return {
            "imports from outside the model": 0.0,
            "inflow from modelled regions": self._twh(imports),
            "of which green, inflow": np.nan,
            "total imports": self._twh(imports),
            "cap": np.nan,
            "cap use [%]": np.nan,
            "cap dual [EUR/MWh]": np.nan,
            "exports to modelled regions": self._twh(exports),
            "of which green, exports": np.nan,
            "max import [GW]": float(net.max()) / 1e3 if len(net) else 0.0,
        }

    def domestic(self, region: Region) -> float:
        """Domestic primary production [TWh/a]."""
        n = self.n
        gens = n.generators.index[
            ~n.generators.carrier.isin(NOT_DOMESTIC)
            & ~n.generators.carrier.str.contains("vent|load", regex=True)
        ]
        gens = gens[_in_region(self.gen_ct.reindex(gens), region).values]
        total = self.gen_e.reindex(gens).clip(lower=0).sum()
        su = n.storage_units
        if not su.empty and not n.storage_units_t.inflow.empty:
            ct = su.bus.map(self.bus_ct)
            units = su.index[_in_region(ct, region).values]
            total += _energy(n.storage_units_t.inflow.reindex(columns=units, fill_value=0.0),
                             self.w).sum()
        uranium = n.buses.index[n.buses.carrier == "uranium"]
        reactors = n.links.index[n.links.bus0.isin(uranium)]
        reactors = reactors[_in_region(self.link_ct.reindex(reactors), region).values]
        total += _energy(n.links_t.p0.reindex(columns=reactors, fill_value=0.0), self.w).sum()
        origin = self.gas_origin().get(region.name)
        moved = (origin["domestic"] - float(self._model_domestic_vectors(region).get("gas", 0.0))
                 if origin else 0.0)
        return self._twh(total) + moved + self.ambient_heat(region)

    def ambient_heat(self, region: Region) -> float:
        """Ambient heat captured by the heat pumps of the region [TWh/a]: heat output
        minus electricity input (Eurostat primary production, product RA600)."""
        n = self.n
        pumps = n.links.index[n.links.carrier.str.contains(HEAT_PUMP, regex=False)]
        pumps = pumps[_in_region(self.link_ct.reindex(pumps), region).values]
        if not len(pumps):
            return 0.0
        heat = self._link_out(pumps).clip(lower=0).sum()
        power = _energy(n.links_t.p0.reindex(columns=pumps, fill_value=0.0), self.w).sum()
        return self._twh(max(heat - power, 0.0))

    def electricity_generation(self, region: Region) -> float:
        """Net electricity generation in the region [TWh/a]."""
        n = self.n
        elec = {"AC", "low voltage"}
        bus_carrier = n.buses["carrier"]
        gens = n.generators.index[
            n.generators.bus.map(bus_carrier).isin(elec)
            & ~n.generators.carrier.str.contains("vent|load|shedding", regex=True)
        ]
        gens = gens[_in_region(self.gen_ct.reindex(gens), region).values]
        total = self.gen_e.reindex(gens).clip(lower=0).sum()
        su = n.storage_units
        if not su.empty:
            hydro = su.index[(su.carrier == "hydro")
                             & _in_region(su.bus.map(self.bus_ct), region).values]
            if len(hydro):
                total += _energy(n.storage_units_t.p.reindex(columns=hydro, fill_value=0.0)
                                 .clip(lower=0), self.w).sum()
        links = n.links
        conv = links.index[
            links.bus1.map(bus_carrier).isin(elec)
            & ~links.bus0.map(bus_carrier).isin(elec)
            & ~links.carrier.str.contains("battery|V2G|discharger|EV", regex=True)
        ]
        conv = conv[_in_region(self.link_ct.reindex(conv), region).values]
        total += self._link_out(conv).clip(lower=0).sum()
        return self._twh(total)

    def molecules_domestic(self, region: Region) -> float:
        """Primary fuels produced in the region plus electrolytic hydrogen [TWh/a]."""
        return float(self.molecules_domestic_vectors(region).sum())

    def molecules_domestic_vectors(self, region: Region) -> pd.Series:
        """:meth:`molecules_domestic` per fuel vector [TWh/a] (the vector names of the
        import table, see :func:`domestic_vector`); gas in merit order
        (:meth:`gas_origin`)."""
        out = self._model_domestic_vectors(region)
        origin = self.gas_origin().get(region.name)
        if origin:
            out["gas"] = origin["domestic"]
        return out

    def _model_domestic_vectors(self, region: Region) -> pd.Series:
        """Domestic production per fuel vector as the model has it [TWh/a]."""
        n = self.n
        elec = {"AC", "low voltage"}
        gens = n.generators.index[
            ~n.generators.bus.map(n.buses["carrier"]).isin(elec)
            & ~n.generators.carrier.isin(NOT_DOMESTIC)
            & ~n.generators.carrier.str.contains("vent|load|shedding|solar thermal|heat",
                                                regex=True)
        ]
        gens = gens[_in_region(self.gen_ct.reindex(gens), region).values]
        energy = self.gen_e.reindex(gens).fillna(0.0).clip(lower=0)
        out = energy.groupby(n.generators.carrier.reindex(gens).map(domestic_vector)).sum()
        el = n.links.index[n.links.carrier == "H2 Electrolysis"]
        el = el[_in_region(self.link_ct.reindex(el), region).values]
        out = out.add(pd.Series({"H2": float(self._link_out(el).sum())}), fill_value=0.0)
        return out.map(self._twh).astype(float)

    def links_domestic(self, carriers: list[str], region: Region) -> float:
        """Output of the links of ``carriers`` in the region [TWh/a]."""
        links = self.n.links.index[self.n.links.carrier.isin(carriers)]
        links = links[_in_region(self.link_ct.reindex(links), region).values]
        return self._twh(self._link_out(links).clip(lower=0).sum())

    def group_balance(self, group: str, region: Region,
                      table: pd.DataFrame | None = None) -> dict:
        """Domestic, imports (from modelled regions / from outside the model) and
        exports [TWh/a] of one group of :data:`SELF_SUFFICIENCY_GROUPS`."""
        dom_vectors, whole, parts = SELF_SUFFICIENCY_GROUPS[group]
        t = (self.table(self.summary_regions()) if table is None else table).loc[region.name]
        dom = self.molecules_domestic_vectors(region)
        domestic = (self.links_domestic(DOMESTIC_LINKS[group], region)
                    if group in DOMESTIC_LINKS
                    else float(dom.reindex(list(dom_vectors)).fillna(0.0).sum()))
        inflow = float(t.loc[list(whole), "inflow from modelled regions"].sum())
        outside = float(t.loc[list(whole), "imports from outside the model"].sum())
        exports = float(t.loc[list(whole), "exports to modelled regions"].sum())
        for fuel, part in parts:
            row = t.loc[fuel]
            green_in, green_out, electro_in, electro_out = (
                0.0 if pd.isna(row.get(c)) else float(row.get(c)) for c in (
                    "of which green, inflow", "of which green, exports",
                    "of which electrofuel, inflow", "of which electrofuel, exports"))
            if part == "fossil":
                # imports of the fuel from outside the model are fossil (the green
                # ones have their own vectors)
                outside += float(row["imports from outside the model"])
                inflow += float(row["inflow from modelled regions"]) - green_in
                exports += float(row["exports to modelled regions"]) - green_out
            else:
                inflow += green_in if part == "green" else electro_in
                exports += green_out if part == "green" else electro_out
        return {"domestic": domestic, "imports": inflow + outside,
                "imports from modelled regions": inflow,
                "imports from outside the model": outside, "exports": exports}

    def electricity_flows(self) -> pd.DataFrame:
        """Gross annual electricity flows between regions [TWh/a], sender x receiver,
        measured at the sending end of each line / DC link (hour by hour, per branch)."""
        n = self.n
        region_of = {c: r.name for r in self.regions for c in r.countries}
        names = [r.name for r in self.regions]
        out = pd.DataFrame(0.0, index=names, columns=names)
        for kind, df in (("lines", n.lines),
                         ("links", n.links[n.links.carrier.isin(ELECTRICITY_LINKS)])):
            if df.empty:
                continue
            t = getattr(n, f"{kind}_t")
            r0 = df.bus0.map(self.bus_ct).map(region_of)
            r1 = df.bus1.map(self.bus_ct).map(region_of)
            cross = df.index[r0.notna() & r1.notna() & (r0 != r1)]
            for i in cross:
                p0 = t.p0[i] if i in t.p0 else pd.Series(0.0, index=n.snapshots)
                out.at[r0[i], r1[i]] += float(p0.clip(lower=0).mul(self.w).sum())
                out.at[r1[i], r0[i]] += float((-p0).clip(lower=0).mul(self.w).sum())
        return out / 1e6 / self.nyears

    def europe(self) -> Region | None:
        """All modelled countries together, ``None`` when that is one of the regions."""
        countries = frozenset(self.bus_ct.dropna().unique())
        if not countries or any(r.countries == countries for r in self.regions):
            return None
        return Region(EUROPE, countries)

    def table(self, regions: list[Region] | None = None) -> pd.DataFrame:
        """Rows (region, vector); columns :data:`COLUMNS` [TWh/a] (cached per region
        list; callers get a copy)."""
        chosen = list(self.regions if regions is None else regions)
        key = tuple(r.name for r in chosen)
        if key not in self._tables:
            self._tables[key] = self._build_table(chosen)
        return self._tables[key].copy()

    def _build_table(self, chosen: list[Region]) -> pd.DataFrame:
        rows = {}
        for region in chosen:
            for fuel in IMPORT_FUELS:
                rows[(region.name, fuel)] = self.fuel_row(fuel, region)
            rows[(region.name, "electricity")] = self.electricity_row(region)
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(rows).T
        df.index.names = ["region", "vector"]
        return df

    def summary_regions(self) -> list[Region]:
        """The regions of the caps, then :data:`EUROPE` (all modelled countries)."""
        regions = list(self.regions)
        if regions and (whole := self.europe()) is not None:
            regions.append(whole)
        return regions

    def import_vectors(self) -> pd.DataFrame:
        """Imports per region and vector [TWh/a], the regions of
        :meth:`summary_regions`: columns ``inflow from modelled regions`` and
        ``imports from outside the model`` (the split of the summary's two "of which"
        rows)."""
        table = self.table(self.summary_regions())
        if table.empty:
            return table
        return table[["inflow from modelled regions", "imports from outside the model"]]

    def self_sufficiency(self) -> pd.DataFrame:
        """Per region: domestic, imports, exports [TWh/a] and self-sufficiency [%] for
        electricity, molecules and primary energy (see the module docstring); the
        regions of :meth:`summary_regions` (cached; callers get a copy)."""
        if getattr(self, "_self_sufficiency", None) is None:
            self._self_sufficiency = self._build_self_sufficiency()
        return self._self_sufficiency.copy()

    def _build_self_sufficiency(self) -> pd.DataFrame:
        regions = self.summary_regions()
        table = self.table(regions)

        def ratio(domestic, imports, exports):
            supply = domestic + imports - exports
            return 100.0 * domestic / supply if supply > 1e-6 else np.nan

        out = {}
        for region in regions:
            t = table.loc[region.name]
            fuels = t.drop(index="electricity")
            row = {}
            for kind, domestic, part in (
                ("electricity", self.electricity_generation(region), t.loc[["electricity"]]),
                ("molecules", self.molecules_domestic(region), fuels),
                ("primary", self.domestic(region), t),
            ):
                imports = float(part["total imports"].sum())
                exports = float(part["exports to modelled regions"].sum())
                row[f"{kind} domestic"] = domestic
                row[f"{kind} imports"] = imports
                row[f"{kind} imports from modelled regions"] = float(
                    part["inflow from modelled regions"].sum())
                row[f"{kind} imports from outside the model"] = float(
                    part["imports from outside the model"].sum())
                row[f"{kind} exports"] = exports
                row[f"{kind} self-sufficiency [%]"] = ratio(domestic, imports, exports)
            for group in SELF_SUFFICIENCY_GROUPS:
                parts = self.group_balance(group, region, table)
                for key, value in parts.items():
                    row[f"{group} {key}"] = value
                row[f"{group} self-sufficiency [%]"] = ratio(
                    parts["domestic"], parts["imports"], parts["exports"])
            out[region.name] = row
        return pd.DataFrame(out).T
