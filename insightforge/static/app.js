"use strict";

const $ = (id) => document.getElementById(id);
const TOOL_NAMES = {
  query_data: "Calculated from your data", compare_periods: "Compared two periods", find_anomalies: "Looked for unusual periods",
  forecast: "Forecast from past data", look_at_image: "Looked at an image", review_themes: "Analysed customer reviews", search_text: "Searched documents and reviews",
};

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(`/api/${path}`, options);
  } catch {
    throw new Error("The InsightForge server is not responding. Check that it is still running.");
  }
  if (response.status === 401 && path !== "me") showWelcome();
  if (response.status === 204) return null;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "That request was not accepted.");
  return body;
}

function describe(file) {
  if (file.kind === "image") return "Image";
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
    el("span", {}, result.mode === "llm" ? result.model : "Built-in planner"),
    el("span", {}, result.seconds < 1 ? "Under 1 s" : `${result.seconds} s`)));
  card.append(actions(card, result, charts));
  return card;
}

function actions(card, result, charts) {
  const label = () => (result.saved ? "★ Saved" : "☆ Save");
  const save = el("button", { type: "button", "aria-pressed": String(result.saved) }, label());
  save.addEventListener("click", () => attempt(async () => {
    await api(`runs/${result.id}`, { method: "PATCH", ...json({ saved: !result.saved }) });
    result.saved = !result.saved;
    save.textContent = label();
    save.setAttribute("aria-pressed", String(result.saved));
    await loadHistory();
  }));
  const print = el("button", { type: "button", onclick: () => {
    card.classList.add("print-me");
    document.body.classList.add("printing");
    window.print();
    card.classList.remove("print-me");
    document.body.classList.remove("printing");
  } }, "Print or save as PDF");
  const remove = el("button", { type: "button", onclick: () => attempt(async () => {
    if (!confirm("Delete this answer from your history?")) return;
    await api(`runs/${result.id}`, { method: "DELETE" });
    card.remove();
    await loadHistory();
  }) }, "Delete");
  return el("div", { class: "actions" }, save,
    el("a", { class: "button", href: `/api/runs/${result.id}/report` }, "Download"),
    charts.length ? el("button", { type: "button", onclick: () => downloadCsv(charts) }, "Chart data (CSV)") : null, print, remove);
}

function downloadCsv(charts) {
  // A leading = + - or @ in a text cell would run as a formula in a spreadsheet.
  const cell = (v) => {
    const text = typeof v === "string" && /^[=+\-@\t\r]/.test(v) ? `'${v}` : String(v ?? "");
    return `"${text.replaceAll('"', '""')}"`;
  };
  const rows = [["chart", "label", "value", "low", "high"]];
  for (const chart of charts) for (const p of chart.points) rows.push([chart.title, p.label, p.value, p.low, p.high]);
  const url = URL.createObjectURL(new Blob(["\ufeff" + rows.map((r) => r.map(cell).join(",")).join("\r\n")], { type: "text/csv" }));
  el("a", { href: url, download: "insightforge-chart.csv" }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const json = (body) => ({ headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

async function attempt(action) {
  try {
    await action();
  } catch (error) {
    alert(error.message);
  }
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
    await loadHistory();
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

// History

let shown = 0;
async function loadHistory(more = false) {
  if (!more) shown = 0;
  const query = new URLSearchParams({ search: $("history-search").value, saved: $("history-saved").checked, offset: shown });
  const runs = await api(`runs?${query}`);
  shown += runs.length;
  const items = runs.map((run) => el("li", {}, el("button", { type: "button", onclick: () => openRun(run.id) },
    `${run.saved ? "★ " : ""}${run.question}`, el("span", {}, new Date(run.created).toLocaleString()))));
  if (more) $("history").append(...items);
  else $("history").replaceChildren(...(items.length ? items : [el("li", {}, el("span", {}, "Nothing here yet."))]));
  $("history-more").hidden = runs.length < 50;
}

const openRun = (id) => attempt(async () => {
  const run = await api(`runs/${id}`);
  $("answers").replaceChildren(answerCard(run.question, run));
  $("ask").hidden = false;
  $("answers").scrollIntoView({ behavior: "smooth", block: "start" });
});

let typing;
$("history-search").addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(() => attempt(loadHistory), 250); });
$("history-saved").addEventListener("change", () => attempt(loadHistory));
$("history-more").addEventListener("click", () => attempt(() => loadHistory(true)));
$("history-clear").addEventListener("click", () => attempt(async () => {
  if (!confirm("Delete every answer you have not saved?")) return;
  await api("runs", { method: "DELETE" });
  $("answers").replaceChildren();
  await loadHistory();
}));
$("report").addEventListener("click", () => attempt(async () => {
  if (!(await api("runs?saved=true")).length) throw new Error("Save an answer first, then download the report.");
  location.href = "/api/report";
}));

// Accounts

let mode = "login";
function setMode(next) {
  mode = next;
  const registering = mode === "register";
  $("tab-login").setAttribute("aria-pressed", String(!registering));
  $("tab-register").setAttribute("aria-pressed", String(registering));
  $("auth-submit").textContent = registering ? "Create account" : "Sign in";
  $("password").autocomplete = registering ? "new-password" : "current-password";
  $("password").minLength = registering ? 10 : 0;
  $("auth-hint").hidden = !registering;
  $("auth-error").textContent = "";
}

function showWelcome() {
  setMode("login");
  $("app").hidden = true;
  $("welcome").hidden = false;
  $("account-open").hidden = true;
  if ($("account").open) $("account").close();
  for (const id of ["answers", "files", "history", "tiles", "trend"]) $(id).replaceChildren();
}

async function showApp(user) {
  $("welcome").hidden = true;
  $("app").hidden = false;
  $("account-open").hidden = false;
  $("account-open").textContent = user.is_guest ? "Demo" : "Account";
  $("account-email").textContent = user.is_guest ? "This is a temporary demo. It is deleted after a day." : user.email;
  $("account-title").textContent = user.is_guest ? "Demo session" : "Your account";
  $("delete-what").textContent = user.is_guest ? "demo data" : "account";
  for (const id of ["member-tools", "delete-password-row", "drop"]) $(id).hidden = user.is_guest;
  $("guest-note").hidden = !user.is_guest;
  await guard(async () => {});
  await loadHistory();
}

async function enter(button, action) {
  $("auth-error").textContent = "";
  button.disabled = true;
  try {
    const user = await action();
    $("password").value = "";
    await showApp(user);
  } catch (error) {
    $("auth-error").textContent = error.message;
  }
  button.disabled = false;
}

$("tab-login").addEventListener("click", () => setMode("login"));
$("tab-register").addEventListener("click", () => setMode("register"));
$("auth").addEventListener("submit", (event) => {
  event.preventDefault();
  enter($("auth-submit"), () => api(mode, { method: "POST", ...json({ email: $("email").value, password: $("password").value }) }));
});
$("demo").addEventListener("click", () => enter($("demo"), () => api("guest", { method: "POST" })));
$("guest-register").addEventListener("click", () => { showWelcome(); setMode("register"); $("email").focus(); });
$("account-open").addEventListener("click", () => { $("account-status").textContent = ""; $("account").showModal(); });
$("account-close").addEventListener("click", () => $("account").close());

async function accountAction(action) {
  try {
    $("account-status").textContent = (await action()) || "";
  } catch (error) {
    $("account-status").textContent = error.message;
  }
}
$("password-form").addEventListener("submit", (event) => {
  event.preventDefault();
  accountAction(async () => {
    await api("account/password", { method: "POST", ...json({ current: $("current-password").value, new: $("new-password").value }) });
    event.target.reset();
    return "Password changed.";
  });
});
$("delete-form").addEventListener("submit", (event) => {
  event.preventDefault();
  accountAction(async () => {
    if (!confirm("Permanently delete your files and history?")) return "";
    await api("account/delete", { method: "POST", ...json({ password: $("delete-password").value }) });
    event.target.reset();
    showWelcome();
  });
});
$("logout").addEventListener("click", () => accountAction(async () => { await api("logout", { method: "POST" }); showWelcome(); }));

(async () => {
  try {
    const health = await api("health");
    $("engine").textContent = !health.model ? "Built-in planner" : health.sends_data_to
      ? `${health.model}: questions and results go to ${health.sends_data_to}` : `${health.model}, on this server`;
    $("tab-register").hidden = !health.signups;
  } catch (error) {
    $("auth-error").textContent = error.message;
  }
  const user = await api("me").catch(() => null);
  if (user) await showApp(user).catch((error) => { $("upload-status").textContent = error.message; });
  else showWelcome();
})();
