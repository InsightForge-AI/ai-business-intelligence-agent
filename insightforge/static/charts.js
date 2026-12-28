"use strict";
// Small SVG charts. All labels come from user files, so text is only ever set with textContent.

const SVG = "http://www.w3.org/2000/svg";

function el(tag, attrs = {}, ...children) {
  const svg = ["svg", "g", "path", "line", "rect", "circle", "text"].includes(tag);
  const node = svg ? document.createElementNS(SVG, tag) : document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== undefined && value !== false) node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

const full = (v) => (v === null ? "n/a" : v.toLocaleString("en-US", { maximumFractionDigits: 2 }));
const compact = (v) =>
  Math.abs(v) >= 10000 ? v.toLocaleString("en-US", { notation: "compact", maximumFractionDigits: 1 }) : full(v);

const tooltip = {
  show(event, value, label) {
    const box = document.getElementById("tooltip");
    box.replaceChildren(el("strong", {}, value), el("span", {}, label));
    box.hidden = false;
    const target = event.clientX === undefined ? event.target.getBoundingClientRect() : null;
    const x = target ? target.left + target.width / 2 : event.clientX;
    const y = target ? target.top : event.clientY;
    box.style.left = `${Math.min(x + 14, innerWidth - box.offsetWidth - 8)}px`;
    box.style.top = `${Math.max(y - box.offsetHeight - 10, 8)}px`;
  },
  hide() {
    document.getElementById("tooltip").hidden = true;
  },
};

function ticks(low, high, count = 4) {
  const rough = (high - low) / count || 1;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough);
  const out = [];
  for (let v = Math.floor(low / step) * step; v < high + step * 0.999; v += step) out.push(Number(v.toPrecision(12)));
  return out;
}

function lineChart(chart, width) {
  const points = chart.points.filter((p) => p.value !== null);
  const height = 220, left = 46, right = 64, top = 14, bottom = 26;
  const values = points.flatMap((p) => (p.high === undefined ? [p.value] : [p.value, p.low, p.high])).concat(chart.reference ? [chart.reference.value] : []);
  const scale = ticks(Math.min(0, ...values), Math.max(...values));
  const low = scale[0], high = scale[scale.length - 1];
  const x = (i) => left + ((width - left - right) * i) / Math.max(points.length - 1, 1);
  const y = (v) => top + (height - top - bottom) * (1 - (v - low) / (high - low));
  const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": chart.title });
  for (const t of scale) {
    svg.append(el("line", { x1: left, x2: width - right, y1: y(t), y2: y(t), stroke: "var(--line)" }));
    svg.append(el("text", { x: left - 8, y: y(t) + 4, "text-anchor": "end" }, compact(t)));
  }
  const every = Math.ceil(points.length / Math.max(2, Math.floor((width - left - right) / 78)));
  points.forEach((p, i) => {
    if (i % every === 0) svg.append(el("text", { x: x(i), y: height - 6, "text-anchor": "middle" }, p.label));
  });
  if (chart.reference) {
    const at = y(chart.reference.value);
    svg.append(el("line", { x1: left, x2: width - right, y1: at, y2: at, stroke: "var(--ink-2)", "stroke-width": 1.5, "stroke-dasharray": "6 4" }));
    svg.append(el("text", { x: left + 4, y: at + 16 }, `${chart.reference.label} ${compact(chart.reference.value)}`));
  }
  const ahead = points.findIndex((p) => p.high !== undefined);
  const trace = (from, to) => points.slice(from, to).map((p, i) => `${i ? "L" : "M"}${x(from + i)} ${y(p.value)}`).join("");
  if (ahead > 0) {
    const edge = (key) => points.slice(ahead).map((p, i) => `${x(ahead + i)} ${y(p[key])}`);
    const start = `${x(ahead - 1)} ${y(points[ahead - 1].value)}`;
    svg.append(el("path", { d: `M${[start, ...edge("high"), ...edge("low").reverse()].join("L")}Z`, fill: "var(--accent)", opacity: 0.14 }));
    svg.append(el("path", { d: trace(ahead - 1), fill: "none", stroke: "var(--accent)", "stroke-width": 2, "stroke-dasharray": "2 5", "stroke-linecap": "round" }));
    svg.append(el("text", { x: x(ahead), y: top - 2 }, "Forecast"));
  }
  const path = trace(0, ahead > 0 ? ahead : undefined);
  svg.append(el("path", { d: path, fill: "none", stroke: "var(--accent)", "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
  const dot = (i, extra = {}) =>
    el("circle", { cx: x(i), cy: y(points[i].value), r: 4.5, fill: "var(--accent)", stroke: "var(--surface)", "stroke-width": 2, ...extra });
  const marked = new Set(chart.marks || []);
  points.forEach((p, i) => marked.has(p.label) && svg.append(dot(i, { fill: "var(--down)" })));
  const last = points.length - 1;
  svg.append(dot(last), el("text", { class: "value", x: x(last) + 9, y: y(points[last].value) + 4 }, compact(points[last].value)));

  const guide = el("line", { y1: top, y2: height - bottom, stroke: "var(--ink-2)", visibility: "hidden" });
  const cursor = dot(0, { visibility: "hidden" });
  svg.append(guide, cursor);
  let current = last;
  const focus = (i, event) => {
    current = i;
    for (const [k, v] of [["x1", x(i)], ["x2", x(i)], ["visibility", "visible"]]) guide.setAttribute(k, v);
    for (const [k, v] of [["cx", x(i)], ["cy", y(points[i].value)], ["visibility", "visible"]]) cursor.setAttribute(k, v);
    const p = points[i];
    const range = p.high === undefined ? "" : `, forecast, likely ${full(p.low)} to ${full(p.high)}`;
    tooltip.show(event.clientX === undefined ? { target: cursor } : event, full(p.value), p.label + range);
  };
  const leave = () => {
    guide.setAttribute("visibility", "hidden");
    cursor.setAttribute("visibility", "hidden");
    tooltip.hide();
  };
  svg.append(el("rect", {
    class: "hit", x: left - 10, y: 0, width: width - left - right + 20, height, fill: "transparent", tabindex: 0,
    "aria-label": `${chart.title}. Use the arrow keys to read values.`,
    onpointermove: (e) => {
      const box = svg.getBoundingClientRect();
      const at = ((e.clientX - box.left) * width) / box.width;
      const i = Math.round(((at - left) / (width - left - right)) * last);
      focus(Math.max(0, Math.min(last, i)), e);
    },
    onpointerleave: leave, onblur: leave, onfocus: (e) => focus(current, { target: e.target }),
    onkeydown: (e) => {
      const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (move) { e.preventDefault(); focus(Math.max(0, Math.min(last, current + move)), {}); }
    },
  }));
  return svg;
}

function barChart(chart, width) {
  const points = chart.points.filter((p) => p.value !== null);
  const row = 34, thick = 18, top = 4, value = 64;
  const name = Math.min(width * 0.34, 10 + 7 * Math.max(...points.map((p) => p.label.length)));
  const low = Math.min(0, ...points.map((p) => p.value)), high = Math.max(0, ...points.map((p) => p.value));
  const start = name + (low < 0 ? value : 4), end = width - (high > 0 ? value : 4);
  const x = (v) => start + ((end - start) * (v - low)) / (high - low || 1);
  const height = top * 2 + row * points.length;
  const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, role: "group", "aria-label": chart.title });
  points.forEach((p, i) => {
    const y = top + i * row + (row - thick) / 2, a = x(0), b = x(p.value), size = Math.abs(b - a);
    const sign = b >= a ? 1 : -1, r = Math.min(4, size);
    const shape = `M${a} ${y}H${b - sign * r}Q${b} ${y} ${b} ${y + r}V${y + thick - r}Q${b} ${y + thick} ${b - sign * r} ${y + thick}H${a}Z`;
    const room = Math.floor(name / 7);
    const label = p.label.length > room ? `${p.label.slice(0, room - 1)}…` : p.label;
    const color = chart.type === "diverging" ? (p.value < 0 ? "var(--down)" : "var(--up)") : "var(--accent)";
    const text = chart.type === "diverging" && p.value > 0 ? `+${compact(p.value)}` : compact(p.value);
    const show = (e) => tooltip.show(e, chart.type === "diverging" && p.value > 0 ? `+${full(p.value)}` : full(p.value), p.label);
    svg.append(el("g", { class: "row" },
      el("text", { x: name - 6, y: y + thick / 2 + 4, "text-anchor": "end" }, label),
      size > 0 ? el("path", { class: "bar", d: shape, fill: color }) : null,
      el("text", { class: "value", x: b + sign * 7, y: y + thick / 2 + 4, "text-anchor": sign > 0 ? "start" : "end" }, text),
      el("rect", { class: "hit", x: 0, y: top + i * row, width, height: row, fill: "transparent", tabindex: 0, role: "img",
        "aria-label": `${p.label}: ${full(p.value)}`, onpointermove: show, onpointerleave: tooltip.hide, onfocus: show, onblur: tooltip.hide }),
    ));
  });
  svg.append(el("line", { x1: x(0), x2: x(0), y1: 0, y2: height, stroke: "var(--line)" }));
  return svg;
}

function drawChart(chart) {
  const box = el("div", { class: "chart" },
    el("div", { class: "chart-title" }, chart.title),
    chart.subtitle ? el("div", { class: "chart-subtitle" }, chart.subtitle) : null);
  const plot = el("div");
  const table = el("table", {}, ...chart.points.map((p) => el("tr", {}, el("td", {}, p.label),
    el("td", {}, p.high === undefined ? full(p.value) : `${full(p.value)} (likely ${full(p.low)} to ${full(p.high)})`))));
  box.append(plot, el("details", {}, el("summary", {}, "View as table"), table));
  let drawn = 0;
  new ResizeObserver(() => {
    const width = Math.round(box.clientWidth);
    if (!width || width === drawn) return;
    drawn = width;
    plot.replaceChildren((chart.type === "line" ? lineChart : barChart)(chart, width));
  }).observe(box);
  return box;
}
