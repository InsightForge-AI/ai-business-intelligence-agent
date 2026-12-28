"use strict";

const $ = (id) => document.getElementById(id);
const TOOL_NAMES = {
  query_data: "Calculated from your data", compare_periods: "Compared two periods", find_anomalies: "Looked for unusual periods",
  review_themes: "Analysed customer reviews", search_text: "Searched documents and reviews",
};

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(`/api/${path}`, options);
  } catch {
    throw new Error("The InsightForge server is not responding. Check that it is still running.");
  }
  if (response.status === 204) return null;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "That request was not accepted.");
  return body;
}

function describe(file) {
  if (file.kind === "document") return `Document, ${file.pages} ${file.pages === 1 ? "page" : "pages"}`;
  const rows = `${file.rows.toLocaleString("en-US")} ${file.kind === "reviews" ? "reviews" : "rows"}`;
  return file.from ? `${rows}, ${file.from} to ${file.to}` : rows;
}

async function refresh() {
  const [files, overview] = await Promise.all([api("files"), api("overview")]);
  $("files").replaceChildren(...files.map((file) => el("li", {},
    el("div", {}, el("strong", {}, file.name), el("span", {}, describe(file))),
    el("button", { class: "remove", "aria-label": `Remove ${file.name}`, title: "Remove", onclick: () => remove(file) }, "×"),
  )));
  $("empty").hidden = files.length > 0;
  $("ask").hidden = files.length === 0;
  $("overview").hidden = overview.tiles.length === 0;
  $("tiles").replaceChildren(...overview.tiles.map((tile) => {
    const change = tile.change_pct;
    const delta = change === null ? `in ${tile.period}` : `${change > 0 ? "▲" : change < 0 ? "▼" : ""} ${Math.abs(change)}% vs ${tile.versus}`;
    return el("div", { class: "tile" }, el("div", { class: "label" }, `${tile.label}, ${tile.period}`),
      el("div", { class: "value" }, compact(tile.value)), el("div", { class: "delta" }, delta));
  }));
  $("trend").hidden = !overview.trend;
  if (overview.trend) $("trend").replaceChildren(drawChart(overview.trend));
  $("suggestions").replaceChildren(...overview.suggestions.map((text) =>
    el("button", { type: "button", onclick: () => ask(text) }, text)));
}

async function remove(file) {
  if (!confirm(`Remove ${file.name}?`)) return;
  await guard(() => api(`files/${file.id}`, { method: "DELETE" }));
}

async function guard(action, working = "") {
  $("upload-status").textContent = working;
  try {
    await action();
    $("upload-status").textContent = "";
  } catch (error) {
    $("upload-status").textContent = error.message;
  }
  await refresh().catch((error) => { $("upload-status").textContent = error.message; });
}

const upload = (list) => guard(async () => {
  const failed = [];
  for (const file of list) {
    const body = new FormData();
    body.append("file", file);
    await api("files", { method: "POST", body }).catch((error) => failed.push(`${file.name}: ${error.message}`));
  }
  if (failed.length) throw new Error(failed.join(" "));
}, "Reading files…");

function answerCard(question, result) {
  const card = el("article", { class: "card answer" }, el("h3", {}, question));
  if (result.notice) card.append(el("p", { class: "warning" }, result.notice));
  if (result.ungrounded.length) {
    card.append(el("p", { class: "warning" }, `Check before using: ${result.ungrounded.join(", ")} could not be matched to your data.`));
  }
  const steps = {};
  const evidence = result.steps.map((step) => {
    const body = el("details", {},
      el("summary", {}, `${step.id}: ${step.ok ? TOOL_NAMES[step.tool] || step.tool : "No result"} `, el("code", {}, JSON.stringify(step.arguments))),
      el("pre", {}, step.ok ? JSON.stringify(step.data, null, 2) : step.error));
    return (steps[step.id] = body);
  });
  const text = el("p", { class: "text" });
  for (const part of result.answer.split(/(\[E\d+(?:\s*,\s*E\d+)*\])/)) {
    const ids = part.startsWith("[E") ? part.match(/E\d+/g).filter((id) => steps[id]) : [];
    if (!ids.length) text.append(part);
    for (const id of ids) {
      text.append(el("button", { type: "button", class: "cite", "aria-label": `Show evidence ${id}`, onclick: () => {
        steps[id].open = true;
        steps[id].scrollIntoView({ block: "nearest" });
      } }, id));
    }
  }
  card.append(text);
  const charts = result.steps.map((s) => s.chart).filter(Boolean).slice(0, 4);
  if (charts.length) card.append(el("div", { class: "charts" }, ...charts.map(drawChart)));
  card.append(...evidence);
  const used = result.steps.some((s) => s.ok);
  card.append(el("div", { class: "meta" },
    used && !result.ungrounded.length ? el("span", { class: "checked" }, "✓ Every number was found in the evidence") : null,
    el("span", {}, result.mode === "llm" ? result.model : "Built-in planner"), el("span", {}, result.seconds < 1 ? "Under 1 s" : `${result.seconds} s`)));
  return card;
}

let busy = false;
async function ask(question) {
  if (busy) return;
  busy = true;
  $("question").value = "";
  const waiting = el("article", { class: "card answer" }, el("h3", {}, question), el("p", { class: "text" }, "Working through your data…"));
  $("answers").prepend(waiting);
  try {
    const result = await api("ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }) });
    waiting.replaceWith(answerCard(question, result));
  } catch (error) {
    waiting.lastChild.textContent = error.message;
  }
  busy = false;
}

$("form").addEventListener("submit", (event) => {
  event.preventDefault();
  const question = $("question").value.trim();
  if (question.length > 1) ask(question);
});
$("picker").addEventListener("change", (event) => { upload([...event.target.files]); event.target.value = ""; });
for (const id of ["samples", "samples-main"]) {
  $(id).addEventListener("click", () => guard(() => api("samples", { method: "POST" }), "Loading sample data…"));
}
const drop = $("drop");
for (const name of ["dragover", "dragleave", "drop"]) {
  drop.addEventListener(name, (event) => {
    event.preventDefault();
    drop.classList.toggle("over", name === "dragover");
    if (name === "drop") upload([...event.dataTransfer.files]);
  });
}

(async () => {
  await guard(async () => {
    const health = await api("health");
    $("engine").textContent = health.llm_available ? `Answering with ${health.model}` : "Answering with the built-in planner";
  });
  const runs = await api("runs").catch(() => []);
  $("answers").append(...runs.slice(0, 5).map((run) => answerCard(run.question, run.result)));
})();
