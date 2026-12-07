/* Registration Printing dashboard */
const $ = (sel) => document.querySelector(sel);

const state = {
  data: null,
  batchId: null,
  selected: new Set(),
  knownIds: new Set(),
  duplex: localStorage.getItem("ps.duplex") || "simplex",
  busy: false,
  flash: null,
};

function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

async function api(url, opts) {
  const res = await fetch(url, opts);
  let body = {};
  try { body = await res.json(); } catch (e) { /* ignore */ }
  return { status: res.status, ok: res.ok, body };
}

function showOverlay(text) {
  $("#overlayText").textContent = text || "Working\u2026";
  $("#overlay").classList.remove("hidden");
}
function hideOverlay() { $("#overlay").classList.add("hidden"); }

function showNotice(type, text) {
  const el = $("#notice");
  el.className = `notice ${type}`;
  el.textContent = text;
  el.classList.remove("hidden");
}
function hideNotice() {
  $("#notice").classList.add("hidden");
}

function prettyDate(iso) {
  try {
    return new Date(iso + "T00:00:00").toLocaleDateString("en-GB", {
      weekday: "short", day: "numeric", month: "short", year: "numeric",
    });
  } catch (e) { return iso; }
}

function sheetCount() {
  if (!state.data || !state.data.batch) return 0;
  let total = 0;
  for (const item of state.data.batch.items) {
    if (!state.selected.has(item.id)) continue;
    total += state.duplex === "duplexlong" ? Math.ceil(item.pages / 2) : item.pages;
  }
  return total;
}

function reconcileSelection(data) {
  const items = (data.batch && data.batch.items) || [];
  const newBatchId = data.batch && data.batch.batch ? data.batch.batch.id : null;
  const ids = new Set(items.map((i) => i.id));

  if (newBatchId !== state.batchId) {
    state.batchId = newBatchId;
    state.knownIds = new Set();
    state.selected = new Set();
  }

  const next = new Set();
  for (const id of state.selected) if (ids.has(id)) next.add(id);
  for (const item of items) {
    if (!state.knownIds.has(item.id) && !item.printed && !item.previously_printed) {
      next.add(item.id);
    }
  }
  state.knownIds = ids;
  state.selected = next;
}

async function load(showSpinner) {
  if (showSpinner) showOverlay("Refreshing\u2026");
  const target = $("#targetDate").value;
  const query = target ? `?date=${encodeURIComponent(target)}` : "";
  const res = await api("/api/state" + query);
  hideOverlay();
  if (!res.ok) {
    showNotice("error", (res.body && res.body.error) || "Could not load state.");
    return;
  }
  state.data = res.body;
  $("#targetDate").value = res.body.target_date;
  reconcileSelection(res.body);
  render();
}

function statCard(label, value, hint) {
  return `<div class="stat"><div class="label">${esc(label)}</div>` +
    `<div class="value">${esc(value)}</div>` +
    (hint ? `<div class="hint">${esc(hint)}</div>` : "") + `</div>`;
}

function render() {
  const data = state.data;
  if (!data) return;
  const batch = data.batch;
  const totals = batch ? batch.totals : { companies: 0, registrations: 0, pages: 0, printed: 0 };
  const orientationStale = Boolean(
    batch && batch.batch.orientation !== data.orientation
  );
  if (!state.busy) $("#orientation").value = data.orientation || "landscape";
  $("#orientation").disabled = state.busy;

  // ---- source bar -------------------------------------------------------
  const service = data.service || {};
  const dot = $("#watchDot");
  const sourceText = $("#sourceText");
  if (service.last_error) {
    dot.classList.add("off");
    sourceText.textContent = "Error: " + service.last_error;
  } else if (data.source) {
    dot.classList.remove("off");
    sourceText.textContent = `Forecast: ${data.source.name} \u00b7 prepared ${new Date(service.last_prepare).toLocaleTimeString("en-GB")}`;
  } else if (batch && batch.batch.source_file) {
    dot.classList.remove("off");
    const name = batch.batch.source_file.split(/[\\/]/).pop();
    sourceText.textContent = `Forecast: ${name}`;
  } else {
    dot.classList.remove("off");
    sourceText.textContent = "Watching your Downloads folder for the Banquet Forecast\u2026";
  }

  // ---- stats ------------------------------------------------------------
  $("#stats").innerHTML =
    statCard("Companies", totals.companies, prettyDate(data.target_date)) +
    statCard("Registrations", totals.registrations, "numbered rows") +
    statCard("Pages", totals.pages, `${sheetCount()} sheets at current sides`) +
    statCard("Printed", `${totals.printed}/${totals.companies}`, batch && batch.batch.printed_at ? "last batch printed" : "awaiting approval");

  // ---- batch meta -------------------------------------------------------
  $("#batchMeta").textContent = batch
    ? `${totals.companies} registers \u00b7 ${totals.registrations} registrations \u00b7 ${totals.pages} pages`
    : "No batch prepared yet";

  // ---- notice -----------------------------------------------------------
  if (state.flash) {
    showNotice(state.flash.type, state.flash.text);
    state.flash = null;
  } else if (service.last_error) {
    showNotice("error", "Last run failed: " + service.last_error);
  } else if (orientationStale) {
    showNotice("warn", "Orientation changed \u2014 click Prepare batch to rebuild before printing.");
  } else if (!batch) {
    showNotice("info", "No batch for this date yet. Click Prepare batch to read the forecast and build registers.");
  } else if (batch.batch.status === "empty") {
    showNotice("warn", `No meetings were found for ${prettyDate(data.target_date)} in the forecast.`);
  } else if (batch.batch.status === "partial" || batch.batch.status === "failed") {
    showNotice("warn", "Some registers could not be generated. Check the logs and try regenerating.");
  } else if (batch.batch.printed_at) {
    showNotice("success", "This batch was printed at " + new Date(batch.batch.printed_at).toLocaleString("en-GB") + ".");
  } else {
    hideNotice();
  }

  // ---- cards ------------------------------------------------------------
  const cards = $("#cards");
  cards.innerHTML = "";
  if (!batch || batch.items.length === 0) {
    cards.innerHTML = `<div class="empty"><h3>Nothing to print yet</h3>
      <p>${batch ? "No meetings for this date." : "Prepare a batch to see the registers here."}</p></div>`;
  } else {
    for (const item of batch.items) {
      const card = document.createElement("div");
      card.className = "card" + (state.selected.has(item.id) ? " selected" : "") + (item.printed ? " printed" : "");
      card.innerHTML = `
        <input type="checkbox" ${state.selected.has(item.id) ? "checked" : ""} />
        <div class="card-body">
          <div class="card-title">${esc(item.title)}</div>
          <div class="card-meta">${item.rows} registrations \u00b7 ${item.pages} page${item.pages === 1 ? "" : "s"}</div>
          ${item.printed ? '<span class="badge printed">Already printed</span>' : '<span class="badge pending">Ready</span>'}
        </div>
        <button class="preview" type="button">Preview</button>`;

      card.addEventListener("click", (event) => {
        if (event.target.closest(".preview")) return;
        toggleItem(item.id);
      });
      card.querySelector(".preview").addEventListener("click", (event) => {
        event.stopPropagation();
        openPreview(item.pdf_url, item.title);
      });
      cards.appendChild(card);
    }
  }

  // ---- print bar --------------------------------------------------------
  const printerState = $("#printerState");
  const printer = data.printer || {};
  $("#printerName").textContent = printer.configured || "Not set";
  printerState.textContent = printer.available ? "ready" : "not detected";
  printerState.style.color = printer.available ? "#86efac" : "#fca5a5";
  $("#scheduleText").textContent = data.schedule && data.schedule.enabled
    ? "daily " + data.schedule.time : "manual only";
  $("#sheetCount").textContent = sheetCount();
  const canPrint = batch && !orientationStale && state.selected.size > 0 && printer.available && !state.busy;
  $("#printBtn").disabled = !canPrint;
  $("#printBtn").textContent = state.selected.size > 0
    ? `Approve & Print (${state.selected.size})` : "Approve & Print";

  // ---- history ----------------------------------------------------------
  const historyEl = $("#history");
  historyEl.innerHTML = "";
  const history = data.history || [];
  if (!history.length) {
    historyEl.innerHTML = '<p class="muted">No previous batches.</p>';
  }
  for (const h of history) {
    const row = document.createElement("div");
    row.className = "history-row";
    row.innerHTML = `
      <div>
        <div class="h-date">${esc(prettyDate(h.target_date))}</div>
        <div class="h-meta">${h.item_count} registers \u00b7 ${h.total_pages || 0} pages \u00b7 ${h.printed_count || 0} printed</div>
      </div>
      <span class="status-pill status-${esc(h.status)}">${esc(h.status)}</span>`;
    row.addEventListener("click", () => {
      $("#targetDate").value = h.target_date;
      load(false);
    });
    historyEl.appendChild(row);
  }
}

function toggleItem(id) {
  if (state.selected.has(id)) state.selected.delete(id);
  else state.selected.add(id);
  render();
}

function openPreview(url, title) {
  $("#modalTitle").textContent = title || "Preview";
  $("#pdfFrame").src = url + "#view=FitH";
  $("#modal").classList.remove("hidden");
}

function closePreview() {
  $("#modal").classList.add("hidden");
  $("#pdfFrame").src = "about:blank";
}

async function prepare() {
  if (state.busy) return;
  state.busy = true;
  $("#prepareBtn").disabled = true;
  showOverlay("Reading the forecast and building registers\u2026 this can take a moment.");
  const target = $("#targetDate").value;
  const res = await api("/api/prepare", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ date: target }),
  });
  state.busy = false;
  $("#prepareBtn").disabled = false;
  hideOverlay();
  if (!res.ok) {
    showNotice("error", (res.body && res.body.error) || "Prepare failed.");
    return;
  }
  const batch = res.body.batch;
  if (batch && batch.totals.companies > 0) {
    state.flash = {
      type: "success",
      text: `Prepared ${batch.totals.companies} registers with ${batch.totals.registrations} registrations.`,
    };
  } else {
    state.flash = { type: "warn", text: "The forecast has no meetings for that date." };
  }
  await load(false);
}

async function saveOrientation() {
  if (state.busy || !state.data) return;
  const orientation = $("#orientation").value;
  state.busy = true;
  render();
  try {
    const res = await api("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ orientation }),
    });
    if (!res.ok) throw new Error((res.body && res.body.error) || "Could not save orientation.");
    await load(false);
  } catch (error) {
    $("#orientation").value = state.data.orientation || "landscape";
    state.flash = {
      type: "error",
      text: error.message || "Could not save orientation.",
    };
  } finally {
    state.busy = false;
    render();
  }
}

async function printSelected() {
  const data = state.data;
  if (!data || !data.batch || state.selected.size === 0 || state.busy) return;
  const mode = state.duplex === "duplexlong" ? "two-sided (long edge)" : "one-sided";
  const sheets = sheetCount();
  const ok = confirm(
    `Print ${state.selected.size} register(s) \u2014 ${sheets} sheet(s) \u2014 ${mode}\n` +
    `to "${data.printer.configured}"?`
  );
  if (!ok) return;

  state.busy = true;
  render();
  showOverlay("Sending the registers to the printer\u2026");
  const res = await api("/api/print", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      batch_id: data.batch.batch.id,
      item_ids: [...state.selected],
      duplex: state.duplex,
    }),
  });
  state.busy = false;
  hideOverlay();
  if (res.body && res.body.results) {
    const failed = res.body.results.filter((r) => !r.ok);
    if (failed.length === 0) {
      state.flash = { type: "success", text: `Sent ${res.body.results.length} register(s) to ${data.printer.configured}.` };
    } else {
      state.flash = {
        type: "error",
        text: `${failed.length} register(s) failed to print: ` +
          failed.map((f) => `${f.company} (${f.message})`).join("; "),
      };
    }
  } else {
    state.flash = { type: "error", text: (res.body && res.body.error) || "Printing failed." };
  }
  await load(false);
}

async function openFolder() {
  if (!state.data || !state.data.batch) return;
  await api("/api/open-folder", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ batch_id: state.data.batch.batch.id }),
  });
}

function previewAll() {
  if (!state.data || !state.data.batch || !state.data.batch.items.length) return;
  openPreview(`/api/preview/${state.data.batch.batch.id}`, "All registers \u2014 " + prettyDate(state.data.target_date));
}

function init() {
  $("#duplex").value = state.duplex;
  $("#orientation").addEventListener("change", saveOrientation);
  $("#duplex").addEventListener("change", (event) => {
    state.duplex = event.target.value;
    localStorage.setItem("ps.duplex", state.duplex);
    render();
  });
  $("#prepareBtn").addEventListener("click", prepare);
  $("#printBtn").addEventListener("click", printSelected);
  $("#selectAll").addEventListener("click", () => {
    if (!state.data || !state.data.batch) return;
    state.selected = new Set(state.data.batch.items.map((i) => i.id));
    render();
  });
  $("#selectNone").addEventListener("click", () => {
    state.selected = new Set();
    render();
  });
  $("#previewAll").addEventListener("click", previewAll);
  $("#openFolder").addEventListener("click", openFolder);
  $("#modalClose").addEventListener("click", closePreview);
  $("#modal").addEventListener("click", (event) => {
    if (event.target === $("#modal")) closePreview();
  });
  $("#targetDate").addEventListener("change", () => load(true));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closePreview();
  });

  load(true);
  setInterval(() => {
    if (!document.hidden && !state.busy && $("#modal").classList.contains("hidden")) {
      load(false);
    }
  }, 25000);
}

document.addEventListener("DOMContentLoaded", init);
