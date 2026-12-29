/* pypsa2html modern report: draws every chart of a region page from its data
   (script#report-data). Rules (docs/MODERN_REPORT.md):
   - stacked areas and bars: largest series at the bottom, set by the first year, same order
     in every year and view;
   - pies: largest to smallest, clockwise from noon;
   - every evolution chart: all years (stacked area) or the pie of one year;
   - under every chart: note, data table of what is shown, PNG / PDF download. */
(function () {
"use strict";
var D = JSON.parse(document.getElementById("report-data").textContent);
var META = D.meta, CH = D.charts, REGION = D.region;
var INK = "#1d2b2a", MUTED = "#5d6b69", GRID = "#e6ebe9", AXIS = "#c9d3d0";
var FONT = 'Inter, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
var CONFIG = {displayModeBar: false, responsive: true};

// -- helpers -------------------------------------------------------------------------
function esc(s) { return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }
function fmt(v, d) {
  if (v === null || v === undefined || isNaN(v)) return "–";
  var t = Number(v).toLocaleString("en-GB", {minimumFractionDigits: d, maximumFractionDigits: d});
  t = t.replace(/,/g, " ").replace(/^-/, "−");
  return /^−[0. ]*$/.test(t) ? t.slice(1) : t;
}
function decimalsFor(rows) {
  var m = 0;
  rows.forEach(function (r) { r.values.forEach(function (v) { if (v !== null && Math.abs(v) > m) m = Math.abs(v); }); });
  return m >= 100 ? 0 : m >= 1 ? 1 : 2;
}
function el(tag, attrs, html) {
  var e = document.createElement(tag);
  for (var k in attrs || {}) e.setAttribute(k, attrs[k]);
  if (html !== undefined) e.innerHTML = html;
  return e;
}
function slug(s) { return s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 60); }
function nz(v) { return v === null || v === undefined ? 0 : v; }
function info(text) { return text ? '<span class="info" tabindex="0">i<span class="pop">' + text + "</span></span>" : ""; }

/** largest first: by the first year's value, ties by the next years */
function ordered(series) {
  return series.slice().sort(function (a, b) {
    for (var i = 0; i < a.values.length; i++) {
      var d = nz(b.values[i]) - nz(a.values[i]);
      if (Math.abs(d) > 1e-9) return d;
    }
    return 0;
  });
}
function nonEmpty(series) {
  return series.filter(function (s) { return s.values.some(function (v) { return v !== null && Math.abs(v) > 1e-6; }); });
}
function layout(unit, extra) {
  var l = {
    font: {family: FONT, size: 13, color: INK}, paper_bgcolor: "#fff", plot_bgcolor: "#fff",
    margin: {l: 62, r: 16, t: 14, b: 44}, hoverlabel: {font: {size: 13, family: FONT}},
    legend: {orientation: "v", x: 1.02, y: 1, xanchor: "left", yanchor: "top", font: {size: 12.5}},
    xaxis: {showgrid: false, linecolor: AXIS, ticks: "outside", tickcolor: AXIS, zeroline: false},
    yaxis: {title: {text: unit, font: {size: 12.5, color: MUTED}}, gridcolor: GRID, zerolinecolor: "#9aa7a4",
            rangemode: "tozero", tickformat: ",~r", separatethousands: true},
    height: 440
  };
  for (var k in extra || {}) l[k] = extra[k];
  return l;
}
function statsBand(spec, xref, yref, categorical) {
  if (!spec.stats) return [];
  var x0 = categorical ? -0.5 : spec.stats - 0.8, x1 = categorical ? 0.5 : spec.stats + 0.8;
  return [{type: "rect", xref: xref || "x", yref: (yref || "y") + " domain", x0: x0, x1: x1, y0: 0, y1: 1,
           fillcolor: "rgba(120,130,128,0.12)", line: {width: 0}, layer: "below"}];
}
function statsLabel(spec, xref, yref) {
  if (!spec.stats) return [];
  return [{xref: xref || "x", yref: (yref || "y") + " domain", x: spec.stats, y: 1, yanchor: "bottom",
           text: META.stats_label || "statistics", showarrow: false, font: {size: 11, color: MUTED}}];
}

/** a distinct colour per name within one chart: a repeated colour is shaded lighter, then
    darker, so two series never look alike (the palette maps several CHPs to one colour) */
function distinct(lists) {
  var seen = {}, byName = {};
  lists.forEach(function (list) { list.forEach(function (s) {
    if (byName[s.name]) { s.color = byName[s.name]; return; }
    var c = (s.color || "#999999").toLowerCase(), k = seen[c] || 0;
    seen[c] = k + 1;
    if (k) c = shade(c, [0.35, -0.3, 0.6, -0.5, 0.2][(k - 1) % 5]);
    byName[s.name] = s.color = c;
  }); });
}
function shade(hex, f) {
  if (hex[0] !== "#") return hex;
  var n = parseInt(hex.length === 4 ? hex.replace(/#(.)(.)(.)/, "$1$1$2$2$3$3").slice(1) : hex.slice(1, 7), 16);
  var ch = [n >> 16 & 255, n >> 8 & 255, n & 255].map(function (v) { return Math.round(f > 0 ? v + (255 - v) * f : v * (1 + f)); });
  return "#" + ch.map(function (v) { return ("0" + v.toString(16)).slice(-2); }).join("");
}

// -- data table ----------------------------------------------------------------------
function tableHtml(t) {
  if (!t || !t.rows.length) return "";
  var d = decimalsFor(t.rows), stats = META.stats_year;
  var head = t.columns.map(function (c) { return "<th" + (+c === stats && t.statsCol ? ' class="stats"' : "") + ">" + esc(c) + "</th>"; }).join("");
  var body = t.rows.map(function (r) {
    return "<tr><th>" + esc(r.name) + '</th><td class="u">' + esc(r.unit || t.unit) + "</td>" +
      r.values.map(function (v, i) { return "<td" + (+t.columns[i] === stats && t.statsCol ? ' class="stats"' : "") + ">" + fmt(v, d) + "</td>"; }).join("") + "</tr>";
  }).join("");
  return '<div class="scroll"><table><thead><tr><th></th><th>Unit</th>' + head + "</tr></thead><tbody>" + body + "</tbody></table></div>";
}

// -- chart kinds -----------------------------------------------------------------------
/** stacked areas over the years; negative parts in their own stack below zero */
function areaTraces(spec, series, unit) {
  var years = spec.years, traces = [], anyNeg = false;
  ordered(nonEmpty(series)).forEach(function (s) {
    var pos = s.values.map(function (v) { return v !== null && v > 0 ? v : 0; });
    var neg = s.values.map(function (v) { return v !== null && v < 0 ? v : 0; });
    var hasPos = pos.some(function (v) { return v > 1e-9; }), hasNeg = neg.some(function (v) { return v < -1e-9; });
    var base = {x: years, mode: "lines", line: {width: 0.6, color: s.color}, fillcolor: s.color, name: s.name,
                legendgroup: s.name, hovertemplate: esc(s.name) + ": %{y:,.1f} " + unit + "<extra></extra>"};
    if (hasPos) traces.push(Object.assign({}, base, {y: pos, stackgroup: "pos"}));
    if (hasNeg) { anyNeg = true; traces.push(Object.assign({}, base, {y: neg, stackgroup: "neg", showlegend: !hasPos})); }
  });
  var total = years.map(function (_y, i) { return series.reduce(function (a, s) { return a + nz(s.values[i]); }, 0); });
  traces.push({x: years, y: total, name: anyNeg ? "Net total" : "Total", mode: anyNeg ? "lines+markers" : "markers",
               line: {color: INK, width: 2.5}, marker: {size: anyNeg ? 7 : 1, color: anyNeg ? INK : "rgba(0,0,0,0)"},
               showlegend: anyNeg, hovertemplate: "<b>" + (anyNeg ? "Net total" : "Total") + ": %{y:,.1f} " + unit + "</b><extra></extra>"});
  return traces;
}
function pieTrace(items, domain, title, unit) {
  var total = items.reduce(function (a, s) { return a + s.v; }, 0);
  return {type: "pie", labels: items.map(function (s) { return s.name; }), values: items.map(function (s) { return s.v; }),
          marker: {colors: items.map(function (s) { return s.color; }), line: {color: "#fff", width: 1.5}},
          sort: false, direction: "clockwise", rotation: 0, hole: 0.52, domain: domain,
          texttemplate: items.map(function (s) { return s.v / total >= 0.03 ? "%{percent:.0%}" : ""; }),
          textposition: "inside", insidetextorientation: "horizontal",
          hovertemplate: "%{label}: %{value:,.1f} " + unit + " (%{percent:.1%})<extra></extra>",
          title: {text: title + "<br><b>" + fmt(total, total >= 100 ? 0 : 1) + "</b> " + unit, font: {size: 14}, position: "middle center"}};
}
function pieItems(series, i) {
  return series.map(function (s) { return {name: s.name, color: s.color, v: nz(s.values[i])}; })
    .filter(function (s) { return s.v > 1e-6; }).sort(function (a, b) { return b.v - a.v; });
}

function drawMix(box, spec, series, year, titleNote) {
  distinct([series].concat(spec.drill ? [spec.drill.series_list] : []));
  var unit = spec.unit, plot = box.plot, years = spec.years;
  if (year === null) {
    var traces = areaTraces(spec, series, unit);
    var l = layout(unit, {hovermode: "x unified", shapes: statsBand(spec), annotations: statsLabel(spec)});
    l.xaxis.tickvals = years; l.xaxis.range = [years[0] - 0.9, years[years.length - 1] + 0.9];
    l.legend.traceorder = "reversed";
    Plotly.react(plot, traces, l, CONFIG);
  } else {
    var i = years.indexOf(year), main = pieItems(series, i), traces2 = [], ann = [];
    var neg = series.filter(function (s) { return nz(s.values[i]) < -1e-6; });
    var drill = spec.drill && main.some(function (s) { return s.name === spec.drill.series; });
    if (drill) {
      var sub = pieItems(spec.drill.series_list, i);
      traces2.push(pieTrace(main, {x: [0, 0.46], y: [0, 1]}, String(year), unit));
      if (sub.length) traces2.push(Object.assign(pieTrace(sub, {x: [0.56, 0.98], y: [0.12, 0.88]}, spec.drill.title, unit), {showlegend: true}));
    } else {
      traces2.push(pieTrace(main, {x: [0, 1], y: [0, 1]}, String(year), unit));
    }
    if (neg.length) ann.push({xref: "paper", yref: "paper", x: 0, y: -0.04, xanchor: "left", showarrow: false, align: "left",
      font: {size: 12, color: MUTED}, text: "Not in the pie (below zero): " + neg.map(function (s) { return esc(s.name) + " " + fmt(s.values[i], 1) + " " + unit; }).join(", ")});
    var lp = layout(unit, {annotations: ann, margin: {l: 20, r: 16, t: 20, b: 30}, height: drill ? 470 : 440});
    lp.legend.traceorder = "normal";
    Plotly.react(plot, traces2, lp, CONFIG);
  }
  // table: every year, the series shown
  var rows = ordered(nonEmpty(series)).map(function (s) { return {name: s.name, values: s.values}; });
  rows.push({name: "Total", values: years.map(function (_y, k) { return series.reduce(function (a, s) { return a + nz(s.values[k]); }, 0); })});
  if (spec.drill && spec.drill.series_list.length) {
    nonEmpty(spec.drill.series_list).forEach(function (s) { rows.push({name: spec.drill.series + ": " + s.name, values: s.values}); });
  }
  return {columns: years, rows: rows, unit: unit, statsCol: !!spec.stats};
}

function yearButtons(box, spec, years, withAll, onPick) {
  var seg = el("div", {class: "seg", role: "group", "aria-label": "Year"});
  var opts = (withAll ? [["All years", null]] : []).concat(years.map(function (y) { return [String(y) + (y === spec.stats ? " (stat.)" : ""), y]; }));
  opts.forEach(function (o, k) {
    var b = el("button", {type: "button", "aria-pressed": k === 0 ? "true" : "false"}, esc(o[0]));
    b.addEventListener("click", function () {
      seg.querySelectorAll("button").forEach(function (x) { x.setAttribute("aria-pressed", "false"); });
      b.setAttribute("aria-pressed", "true"); box.pick = o[1]; onPick(o[1]);
    });
    seg.appendChild(b);
  });
  box.controls.appendChild(seg);
  box.pick = opts[0][1];
}

function mixChart(box, spec) {
  yearButtons(box, spec, spec.years, true, function (y) { box.redraw(); });
  box.redraw = function () { box.table(drawMix(box, spec, spec.series, box.pick)); };
  box.redraw();
}

function linesChart(box, spec) {
  var years = spec.years, unit = spec.unit;
  var traces = nonEmpty(spec.series).map(function (s) {
    return {x: years, y: s.values, name: s.name, mode: "lines+markers", connectgaps: true,
            line: {color: s.color, width: s.width || 2.6, dash: s.dash || "solid"}, marker: {size: 8, color: s.color},
            hovertemplate: esc(s.name) + ": %{y:,.1f} " + unit + "<extra></extra>"};
  });
  var l = layout(unit, {hovermode: "x unified", shapes: statsBand(spec), annotations: statsLabel(spec)});
  l.xaxis.tickvals = years; l.xaxis.range = [years[0] - 0.9, years[years.length - 1] + 0.9];
  if (unit === "%") { l.yaxis.ticksuffix = ""; }
  l.legend = {orientation: "h", x: 0, y: -0.14, font: {size: 12.5}};
  Plotly.react(box.plot, traces, l, CONFIG);
  box.table({columns: years, rows: nonEmpty(spec.series).map(function (s) { return {name: s.name, values: s.values}; }), unit: unit, statsCol: !!spec.stats});
}

function panelsChart(box, spec) {
  var panels = spec.panels, n = panels.length, width = box.plot.clientWidth || 1000;
  var cols = Math.min(n, width < 640 ? 1 : width < 900 ? 2 : 3), rows = Math.ceil(n / cols);
  var gx = 0.07, gy = 0.16 / Math.max(rows - 1, 1) + 0.06, traces = [], l = layout("", {barmode: "relative", hovermode: "closest", shapes: [], annotations: [],
      height: 300 * rows + 70, margin: {l: 56, r: 16, t: 56, b: 30}, showlegend: false});
  delete l.xaxis; delete l.yaxis;
  var tableRows = [], tableCols = [];
  panels.forEach(function (p) { p.years.forEach(function (y) { if (tableCols.indexOf(y) < 0) tableCols.push(y); }); });
  tableCols.sort();
  panels = panels.map(function (p) {  // GWh panels in the tens of thousands read better in TWh
    var top = Math.max.apply(null, p.series.map(function (s) { return Math.max.apply(null, s.values.map(nz)); }));
    if (p.unit !== "GWh" || top < 1e4) return p;
    return Object.assign({}, p, {unit: "TWh", series: p.series.map(function (s) {
      return Object.assign({}, s, {values: s.values.map(function (v) { return v === null ? null : v / 1e3; })}); })});
  });
  panels.forEach(function (p, k) {
    var r = Math.floor(k / cols), c = k % cols, ax = k ? String(k + 1) : "";
    var w = (1 - gx * (cols - 1)) / cols, h = (1 - gy * (rows - 1)) / rows;
    var x0 = c * (w + gx), y1 = 1 - r * (h + gy);
    l["xaxis" + ax] = {domain: [x0, x0 + w], anchor: "y" + ax, type: "category", linecolor: AXIS, tickfont: {size: 11.5}};
    l["yaxis" + ax] = {domain: [y1 - h, y1], anchor: "x" + ax, gridcolor: GRID, rangemode: "tozero",
                       title: {text: p.unit, font: {size: 11.5, color: MUTED}}, tickfont: {size: 11.5}};
    distinct([p.series]);
    var cats = p.years.map(String), series = p.keep_order ? nonEmpty(p.series) : ordered(nonEmpty(p.series)), single = series.length === 1;
    series.forEach(function (s) {
      traces.push({type: "bar", x: cats, y: s.values, name: s.name, xaxis: "x" + ax, yaxis: "y" + ax,
                   marker: {color: s.color, line: {color: "#fff", width: 1}}, width: 0.62,
                   hovertemplate: "%{x}: %{y:,.1f} " + p.unit + "<extra>" + esc(s.name) + "</extra>"});
      tableRows.push({name: p.title + (single ? "" : ": " + s.name), unit: p.unit,
                      values: tableCols.map(function (y) { var i = p.years.indexOf(y); return i < 0 ? null : s.values[i]; })});
    });
    var tot = cats.map(function (_c, i) { return series.reduce(function (a, s) { return a + nz(s.values[i]); }, 0); });
    var top = Math.max.apply(null, tot.concat([0]));
    traces.push({type: "scatter", mode: "text", x: cats, y: tot, xaxis: "x" + ax, yaxis: "y" + ax, hoverinfo: "skip",
                 text: tot.map(function (v) { return fmt(v, top >= 100 ? 0 : top >= 1 ? 1 : 2); }), textposition: "top center",
                 textfont: {size: 11, color: INK}, cliponaxis: false});
    l["yaxis" + ax].range = [0, top * 1.18 || 1];
    var legend = single ? "" : "<br><span style='font-size:11px;color:" + MUTED + "'>" +
      series.map(function (s) { return "<span style='color:" + s.color + "'>■</span> " + esc(s.name); }).join("  ") + "</span>";
    l.annotations.push({xref: "x" + ax + " domain", yref: "y" + ax + " domain", x: 0, y: 1.04, xanchor: "left", yanchor: "bottom",
                        showarrow: false, align: "left", text: "<b>" + esc(p.title) + "</b>" +
                        (p.flag ? "<br><span style='font-size:11px;color:#b3261e'>" + esc(p.flag) + "</span>" : "") + legend, font: {size: 13}});
    if (p.stats) l.shapes = l.shapes.concat(statsBand({stats: p.stats}, "x" + ax, "y" + ax, true));
  });
  Plotly.react(box.plot, traces, l, CONFIG);
  box.table({columns: tableCols, rows: tableRows, unit: "", statsCol: panels.some(function (p) { return p.stats; })});
}

function cubeChart(box, spec) {
  var S = spec.sectors, C = spec.carriers, years = spec.years;
  var view = el("select", {"aria-label": "View"}), pick = el("select", {"aria-label": "Sector or carrier"});
  [["sector", "By sector"], ["carrier", "By energy carrier"], ["sector1", "Carriers of one sector"], ["carrier1", "Sectors using one carrier"]]
    .forEach(function (o) { view.appendChild(el("option", {value: o[0]}, o[1])); });
  var amb = el("input", {type: "checkbox"}), ambLabel = el("label", {}, "");
  ambLabel.appendChild(amb); ambLabel.appendChild(document.createTextNode("Include ambient heat (heat pumps)"));
  var lv = el("label", {}, "Show "); lv.appendChild(view); box.controls.appendChild(lv);
  box.controls.appendChild(pick); box.controls.appendChild(ambLabel);
  function fill() {
    pick.innerHTML = "";
    var list = view.value === "sector1" ? S : view.value === "carrier1" ? C : null;
    pick.style.display = list ? "" : "none";
    (list || []).forEach(function (o, i) { if (o.ambient && !amb.checked) return; pick.appendChild(el("option", {value: i}, esc(o.name))); });
  }
  function value(y, s, c) { return spec.cube[y][s][c]; }
  function seriesOf() {
    var keepC = C.map(function (c) { return amb.checked || !c.ambient; }), out = [], title;
    if (view.value === "sector" || view.value === "carrier1") {
      var cs = view.value === "carrier1" ? [+pick.value] : C.map(function (_c, i) { return i; }).filter(function (i) { return keepC[i]; });
      out = S.map(function (s, si) {
        return {name: s.name, color: s.color, values: years.map(function (_y, yi) { return cs.reduce(function (a, ci) { return a + nz(value(yi, si, ci)); }, 0); })};
      });
      title = view.value === "sector" ? "Final energy demand by sector" : C[+pick.value].name + ": final demand by sector";
    } else {
      var ss = view.value === "sector1" ? [+pick.value] : S.map(function (_s, i) { return i; });
      out = C.map(function (c, ci) {
        return {name: c.name, color: c.color, values: years.map(function (_y, yi) { return ss.reduce(function (a, si) { return a + nz(value(yi, si, ci)); }, 0); })};
      }).filter(function (_s, ci) { return keepC[ci]; });
      title = view.value === "carrier" ? "Final energy demand by energy carrier" : S[+pick.value].name + ": final energy demand by carrier";
    }
    return {series: out, title: title};
  }
  yearButtons(box, spec, years, true, function () { box.redraw(); });
  box.redraw = function () {
    var got = seriesOf();
    box.setTitle(got.title);
    box.table(drawMix(box, spec, got.series, box.pick));
  };
  view.addEventListener("change", function () { fill(); box.redraw(); });
  pick.addEventListener("change", box.redraw);
  amb.addEventListener("change", function () { var keep = pick.value; fill(); if ([].some.call(pick.options, function (o) { return o.value === keep; })) pick.value = keep; box.redraw(); });
  fill(); box.redraw();
}

function sankeyChart(box, spec) {
  var frames = spec.frames;
  yearButtons(box, spec, spec.years, false, function () { box.redraw(); });
  box.pick = spec.years[spec.years.length - 1];
  box.controls.querySelectorAll("button").forEach(function (b, k) { b.setAttribute("aria-pressed", k === spec.years.length - 1 ? "true" : "false"); });
  box.redraw = function () {
    var f = frames[spec.years.indexOf(box.pick)], node = {label: f.nodes.label, color: f.nodes.color, pad: 12, thickness: 16,
      line: {color: "rgba(0,0,0,0.25)", width: 0.4}};
    if (f.nodes.x && f.nodes.x.every(function (v) { return v !== null; })) { node.x = f.nodes.x; node.y = f.nodes.y; }
    var colors = f.links.source.map(function (i) { return rgba(f.nodes.color[i], 0.38); });
    Plotly.react(box.plot, [{type: "sankey", arrangement: "snap", valueformat: ",.1f", valuesuffix: " " + spec.unit, node: node,
      link: {source: f.links.source, target: f.links.target, value: f.links.value, label: f.links.label, color: colors}}],
      layout(spec.unit, {height: 680, margin: {l: 10, r: 10, t: 10, b: 10}, font: {family: FONT, size: 12, color: INK}}), CONFIG);
    var rows = f.links.source.map(function (s, i) {
      return {name: f.nodes.label[s] + " → " + f.nodes.label[f.links.target[i]] + (f.links.label && f.links.label[i] ? " (" + f.links.label[i] + ")" : ""), values: [f.links.value[i]]};
    }).sort(function (a, b) { return b.values[0] - a.values[0]; });
    box.table({columns: [box.pick], rows: rows, unit: spec.unit});
  };
  box.redraw();
}
function rgba(hex, a) {
  if (!hex || hex[0] !== "#") return hex || "rgba(150,150,150," + a + ")";
  var n = parseInt(hex.length === 4 ? hex.replace(/#(.)(.)(.)/, "$1$1$2$2$3$3") : hex.slice(1, 7), 16);
  return "rgba(" + (n >> 16 & 255) + "," + (n >> 8 & 255) + "," + (n & 255) + "," + a + ")";
}

function kpiChart(box, spec) {
  var grid = el("div", {class: "kpis"}), years = spec.years, last = years[years.length - 1];
  spec.rows.forEach(function (r) {
    var ys = years.filter(function (y) { return r.values[y] !== undefined; }), first = ys[0];
    var v1 = r.values[first], v2 = r.values[last], d = r.decimals;
    var change = "";
    if (v1 !== undefined && v2 !== undefined && first !== last) {
      var delta = r.unit === "%" ? (v2 - v1) : (v1 ? 100 * (v2 - v1) / Math.abs(v1) : null);
      if (delta !== null) {
        var cls = Math.abs(delta) < 0.5 ? "flat" : (delta > 0) === (r.better !== "down") ? (r.better ? "up" : "flat") : (r.better ? "down" : "flat");
        change = "<b class='" + cls + "'>" + (delta >= 0 ? "+" : "−") + fmt(Math.abs(delta), 0) + (r.unit === "%" ? " pts" : " %") + "</b> since " + first;
      }
    }
    var card = el("div", {class: "kpi"},
      "<div class='l'>" + esc(r.label) + "</div><div class='v'>" + (v2 === undefined ? "–" : fmt(v2, d)) + "<small>" + esc(r.unit) + " in " + last + "</small></div>" +
      "<div class='d'>" + change + "</div>" + spark(ys.map(function (y) { return r.values[y]; }), ys, first === META.stats_year));
    grid.appendChild(card);
  });
  box.plot.replaceWith(grid); box.plot = grid;
  var rows = spec.rows.map(function (r) { return {name: r.label, unit: r.unit, values: years.map(function (y) { return r.values[y] === undefined ? null : r.values[y]; })}; });
  box.table({columns: years, rows: rows, unit: "", statsCol: years[0] === META.stats_year});
}
function spark(vals, years, stats) {
  if (vals.length < 2) return "";
  var lo = Math.min.apply(null, vals.concat([0])), hi = Math.max.apply(null, vals), W = 240, H = 34, p = 4;
  var x = function (i) { return p + i * (W - 2 * p) / (vals.length - 1); }, y = function (v) { return H - p - (hi > lo ? (v - lo) / (hi - lo) : 0.5) * (H - 2 * p); };
  var pts = vals.map(function (v, i) { return x(i).toFixed(1) + "," + y(v).toFixed(1); }).join(" ");
  var dots = vals.map(function (v, i) { return "<circle cx='" + x(i).toFixed(1) + "' cy='" + y(v).toFixed(1) + "' r='2.6' fill='" + (stats && i === 0 ? "#9aa7a4" : "#007a5e") + "'><title>" + years[i] + ": " + fmt(v, 1) + "</title></circle>"; }).join("");
  return "<svg viewBox='0 0 " + W + " " + H + "' preserveAspectRatio='none' aria-hidden='true'><polyline fill='none' stroke='#007a5e' stroke-width='1.8' points='" + pts + "'/>" + dots + "</svg>";
}

var KINDS = {mix: mixChart, lines: linesChart, panels: panelsChart, cube: cubeChart, sankey: sankeyChart, kpis: kpiChart};

// -- figure card ------------------------------------------------------------------------
function card(holder) {
  var spec = CH[holder.dataset.id];
  if (!spec) { holder.remove(); return; }
  var h = el("h3", {}, "<span class='t'>" + esc(spec.title) + "</span>" + info(spec.info));
  var box = {spec: spec, title: spec.title, controls: el("div", {class: "controls"}), plot: el("div", {class: "plot"})};
  holder.className = "card"; holder.appendChild(h); holder.appendChild(box.controls); holder.appendChild(box.plot);
  if (spec.note) holder.appendChild(el("p", {class: "note"}, spec.note));
  var foot = el("div", {class: "foot"}), det = el("details", {}, "<summary>Data table</summary><div class='tbl'></div>");
  foot.appendChild(det);
  if (spec.kind !== "kpis") {
    var save = el("span", {class: "save"}, "Download chart:<button type='button' data-as='png'>PNG</button><button type='button' data-as='pdf'>PDF</button>");
    foot.appendChild(save);
    save.querySelectorAll("button").forEach(function (b) { b.addEventListener("click", function () { download(box, b); }); });
  }
  holder.appendChild(foot);
  box.setTitle = function (t) { box.title = t; h.querySelector(".t").textContent = t; };
  box.table = function (t) { det.querySelector(".tbl").innerHTML = tableHtml(t); };
  if (!box.controls.childNodes.length) box.controls.style.display = "none";
  KINDS[spec.kind](box, spec);
  if (!box.controls.childNodes.length) box.controls.style.display = "none"; else box.controls.style.display = "";
}

// -- PNG / PDF of the chart as shown --------------------------------------------------------
function shown(gd, title) {
  var w = Math.max(gd._fullLayout.width, 1100), top = 46, l = JSON.parse(JSON.stringify(gd.layout));
  l.autosize = false; l.width = w; l.height = gd._fullLayout.height + top;
  l.margin = Object.assign({}, gd._fullLayout.margin, {t: (gd._fullLayout.margin.t || 0) + top});
  l.title = {text: "<b>" + esc(title) + "</b> <span style='font-size:13px;color:#5d6b69'>" + esc(REGION.label) + "</span>", x: 0, xref: "container", xanchor: "left",
             y: 1, yref: "container", yanchor: "top", pad: {t: 14, l: 14}, font: {size: 18, color: INK, family: FONT}};
  return {data: gd.data, layout: l, width: w, height: l.height};
}
function save(blob, name) {
  var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name;
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 10000);
}
async function pdf(url, width, height) {
  var img = new Image(); img.src = url; await img.decode();
  var c = document.createElement("canvas"); c.width = img.naturalWidth; c.height = img.naturalHeight;
  var x = c.getContext("2d"); x.fillStyle = "#fff"; x.fillRect(0, 0, c.width, c.height); x.drawImage(img, 0, 0);
  var d = x.getImageData(0, 0, c.width, c.height).data, rgb = new Uint8Array(c.width * c.height * 3);
  for (var i = 0, j = 0; i < d.length; i += 4) { rgb[j++] = d[i]; rgb[j++] = d[i + 1]; rgb[j++] = d[i + 2]; }
  var z = new Uint8Array(await new Response(new Blob([rgb]).stream().pipeThrough(new CompressionStream("deflate"))).arrayBuffer());
  var w = (width * 0.75).toFixed(2), h = (height * 0.75).toFixed(2), draw = "q " + w + " 0 0 " + h + " 0 0 cm /I Do Q";
  var parts = [], at = [], n = 0, enc = new TextEncoder();
  function put(b) { if (typeof b === "string") b = enc.encode(b); parts.push(b); n += b.length; }
  function obj(k, head, stream) { at[k] = n; put(k + " 0 obj\n" + head); if (stream) { put("\nstream\n"); put(stream); put("\nendstream"); } put("\nendobj\n"); }
  put("%PDF-1.4\n");
  obj(1, "<</Type/Catalog/Pages 2 0 R>>");
  obj(2, "<</Type/Pages/Kids[3 0 R]/Count 1>>");
  obj(3, "<</Type/Page/Parent 2 0 R/MediaBox[0 0 " + w + " " + h + "]/Contents 4 0 R/Resources<</XObject<</I 5 0 R>>>>>>");
  obj(4, "<</Length " + draw.length + ">>", draw);
  obj(5, "<</Type/XObject/Subtype/Image/Width " + c.width + "/Height " + c.height + "/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/FlateDecode/Length " + z.length + ">>", z);
  var start = n, ref = "xref\n0 6\n0000000000 65535 f \n";
  for (var k = 1; k < 6; k++) ref += String(at[k]).padStart(10, "0") + " 00000 n \n";
  put(ref + "trailer\n<</Size 6/Root 1 0 R>>\nstartxref\n" + start + "\n%%EOF\n");
  return new Blob(parts, {type: "application/pdf"});
}
async function download(box, b) {
  var gd = box.plot, as = b.dataset.as, f = shown(gd, box.title);
  var name = REGION.code + "_" + slug(box.title) + (box.pick ? "_" + box.pick : "") + "." + as;
  b.disabled = true;
  try {
    var url = await Plotly.toImage({data: f.data, layout: f.layout, config: {}}, {format: "png", width: f.width, height: f.height, scale: as === "pdf" ? 4 : 3});
    save(as === "pdf" ? await pdf(url, f.width, f.height) : await (await fetch(url)).blob(), name);
  } catch (e) { alert("The chart could not be saved: " + e.message); }
  b.disabled = false;
}

// -- tabs: draw a tab's charts the first time it is shown -------------------------------------
var tabs = [].slice.call(document.querySelectorAll("nav.tabs a"));
function show(id) {
  var sec = document.getElementById("tab-" + id) || document.querySelector("section.tab");
  id = sec.id.slice(4);
  document.querySelectorAll("section.tab").forEach(function (s) { s.classList.toggle("on", s === sec); });
  tabs.forEach(function (a) { a.setAttribute("aria-current", a.getAttribute("href") === "#" + id ? "page" : "false"); });
  sec.querySelectorAll("[data-id]:not(.card)").forEach(card);
  window.dispatchEvent(new Event("resize"));
}
window.addEventListener("hashchange", function () { show(location.hash.slice(1)); });
show(location.hash.slice(1));
var region = document.getElementById("region");
if (region) region.addEventListener("change", function () { location.href = region.value + ".html" + location.hash; });
})();
