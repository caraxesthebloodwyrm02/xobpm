// xobpm Studio — knob → chain DSL → /api/chain/emit → screen.
//
// Deliberately holds no pedal names, no ranges, no defaults, no chain-DSL
// grammar of its own. Everything about what a knob is comes from GET
// /api/rack (which serialises Pedal.to_dict() / Knob.to_dict() straight from
// automation.py). Everything about what a chain PRODUCES comes from
// POST /api/chain/emit, i.e. real Board.resolve() + emit() in Python. If this
// file ever hardcodes a number that also appears in automation.py, that's a
// sixth copy of a range this project has already had drift from five times.

const DEBOUNCE_MS = 120;
const DEFAULT_MAX_FRAMES = 256; // xobpm.board.DEFAULT_MAX_FRAMES — a board-wide
                                 // cap, not a per-knob range, so it isn't part
                                 // of the anti-drift guard below.

// state[pedalName][knobName] = raw DSL token, always a string.
const state = {};
const widgets = {};
let presets = [];
let pedalOrder = [];
let debounceHandle = null;
let currentTarget = "phrase";
const bypassed = new Set(); // pedal names dropped from the emitted chain entirely
async function loadPresets() {
  const presetSelect = document.getElementById("presetSelect");
  const statusLine = document.getElementById("presetStatusLine");
  try {
    const res = await fetch("/api/boards");
    if (!res.ok) throw new Error(`GET /api/boards -> ${res.status}`);
    const data = await res.json();
    presets = data.boards;

    presets.forEach((p) => {
      const opt = el("option", { value: p.name }, [p.name]);
      presetSelect.appendChild(opt);
    });
  } catch (err) {
    statusLine.textContent = `Error loading presets: ${err}`;
  }
}

async function handlePresetChange() {
  const presetName = document.getElementById("presetSelect").value;
  if (!presetName) return;

  const preset = presets.find((p) => p.name === presetName);
  if (!preset) return;

  const statusLine = document.getElementById("presetStatusLine");
  statusLine.textContent = "expanding…";

  try {
    const res = await fetch("/api/chain/expand", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ chain: preset.chain }),
    });
    if (!res.ok) throw new Error(`POST /api/chain/expand -> ${res.status}`);
    const data = await res.json();
    const tokens = data.tokens;

    // Update state and widgets
    for (const [pedalName, knobTokens] of Object.entries(tokens)) {
      if (!state[pedalName]) continue;
      for (const [knobName, raw] of Object.entries(knobTokens)) {
        state[pedalName][knobName] = raw;
        const widget = widgets[pedalName]?.[knobName];
        if (widget) {
          if (widget.valueField) widget.valueField.value = raw;
          if (widget.rotary && widget.rotary._setAngleFromValue && !looksLikeSweep(raw)) {
            const numeric = Number(raw);
            if (Number.isFinite(numeric)) widget.rotary._setAngleFromValue(numeric);
          }
        }
      }
      refreshSweepHighlight(pedalName);
    }
    statusLine.textContent = "loaded";
    scheduleEmit();
  } catch (err) {
    statusLine.textContent = `Error: ${err}`;
  }
}

function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  Object.entries(props).forEach(([k, v]) => {
    if (k === "class") node.className = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  });
  children.forEach((c) => node.appendChild(typeof c === "string" ? document.createTextNode(c) : c));
  return node;
}

function looksLikeSweep(raw) {
  // Cosmetic only — highlights the panel and disables the rotary. The server
  // is the actual authority on whether a token parses as a sweep.
  return /[~^|(]/.test(raw);
}

function formatNumber(value, kind) {
  if (kind === "int") return String(Math.round(value));
  const rounded = Math.round(value * 10000) / 10000;
  return String(rounded);
}

function defaultToken(knob) {
  if (knob.default !== undefined && knob.default !== null) return String(knob.default);
  if (knob.kind === "bool") return "false";
  if (knob.kind === "str") return "";
  if (typeof knob.lo === "number") return formatNumber(knob.lo, knob.kind);
  return "0";
}

function buildRotary(knob, onDrag) {
  const hasRange = typeof knob.lo === "number" && typeof knob.hi === "number";
  const rotary = el("div", { class: hasRange ? "rotary" : "rotary disabled", role: "slider" });
  if (!hasRange) return rotary;

  const setAngleFromValue = (value) => {
    const pct = Math.min(1, Math.max(0, (value - knob.lo) / (knob.hi - knob.lo)));
    rotary.style.setProperty("--angle", `${-135 + pct * 270}deg`);
  };
  rotary._setAngleFromValue = setAngleFromValue;

  rotary.addEventListener("pointerdown", (ev) => {
    if (rotary.classList.contains("disabled")) return;
    rotary.setPointerCapture(ev.pointerId);
    const startY = ev.clientY;
    const startValue = Number(state[knob._pedal][knob.name]);
    const startRaw = Number.isFinite(startValue) ? startValue : knob.lo;

    const onMove = (moveEv) => {
      const deltaPx = startY - moveEv.clientY; // up = increase
      const span = knob.hi - knob.lo;
      const next = Math.min(knob.hi, Math.max(knob.lo, startRaw + (deltaPx / 150) * span));
      onDrag(next);
      setAngleFromValue(next);
    };
    const onUp = () => {
      rotary.releasePointerCapture(ev.pointerId);
      rotary.removeEventListener("pointermove", onMove);
      rotary.removeEventListener("pointerup", onUp);
    };
    rotary.addEventListener("pointermove", onMove);
    rotary.addEventListener("pointerup", onUp);
  });

  return rotary;
}

function buildKnobWidget(pedalName, knob) {
  knob._pedal = pedalName; // tag for the rotary handler above
  const raw = state[pedalName][knob.name];
  const wrap = el("div", { class: "knob" });
  const label = el("div", { class: "knob-label" }, [
    el("span", {}, [knob.name]),
    el("span", { class: "unit" }, [knob.unit || knob.kind]),
  ]);
  wrap.appendChild(label);

  if (knob.kind === "bool") {
    const check = el("input", { type: "checkbox", class: "knob-bool" });
    check.checked = raw === "true";
    check.addEventListener("change", () => {
      state[pedalName][knob.name] = check.checked ? "true" : "false";
      scheduleEmit();
    });
    wrap.appendChild(el("div", { class: "rotary-row" }, [check]));
    return wrap;
  }

  const valueField = el("input", { type: "text", class: "knob-value", value: raw });
  const hasRange = typeof knob.lo === "number" && typeof knob.hi === "number";
  const rotary = hasRange
    ? buildRotary(knob, (value) => {
        const token = formatNumber(value, knob.kind);
        state[pedalName][knob.name] = token;
        valueField.value = token;
        scheduleEmit();
      })
    : null;

  valueField.addEventListener("change", () => {
    state[pedalName][knob.name] = valueField.value.trim() || defaultToken(knob);
    if (rotary && rotary._setAngleFromValue && !looksLikeSweep(state[pedalName][knob.name])) {
      const numeric = Number(state[pedalName][knob.name]);
      if (Number.isFinite(numeric)) rotary._setAngleFromValue(numeric);
    }
    refreshSweepHighlight(pedalName);
    scheduleEmit();
  });

  const row = el("div", { class: "rotary-row" }, rotary ? [rotary, valueField] : [valueField]);
  wrap.appendChild(row);

  if (!widgets[pedalName]) widgets[pedalName] = {};
  widgets[pedalName][knob.name] = { rotary, valueField };

  if (hasRange) {
    const numeric = Number(raw);
    if (Number.isFinite(numeric)) rotary._setAngleFromValue(numeric);
    else rotary.classList.add("disabled"); // currently holding a sweep token
  }

  return wrap;
}

function refreshSweepHighlight(pedalName) {
  const panel = document.getElementById(`pedal-${pedalName}`);
  if (!panel) return;
  const anySweep = Object.values(state[pedalName]).some(looksLikeSweep);
  panel.classList.toggle("has-sweep", anySweep);
}

function renderPanels(pedals) {
  const root = document.getElementById("panels");
  root.innerHTML = "";
  pedalOrder = pedals.map((p) => p.name);

  pedals.forEach((pedal) => {
    state[pedal.name] = {};
    pedal.knobs.forEach((knob) => {
      state[pedal.name][knob.name] = defaultToken(knob);
    });

    const bypassToggle = el("input", {
      type: "checkbox",
      class: "bypass-toggle",
      title: "bypass — drop this pedal from the emitted chain entirely",
    });
    bypassToggle.addEventListener("change", () => {
      const panel = document.getElementById(`pedal-${pedal.name}`);
      if (bypassToggle.checked) {
        bypassed.add(pedal.name);
        panel?.classList.add("bypassed");
      } else {
        bypassed.delete(pedal.name);
        panel?.classList.remove("bypassed");
      }
      scheduleEmit();
    });

    // `mutates` comes straight from /api/rack (Pedal.to_dict), so the marker
    // tracks whatever the rack actually reports — including harvested racks,
    // where mutating pedals are real. Never keyed to a pedal name.
    const panelClass = pedal.mutates ? "pedal mutating" : "pedal";

    const panel = el("div", { class: panelClass, id: `pedal-${pedal.name}` }, [
      el("div", { class: "pedal-head" }, [
        el("label", { class: "bypass-label", title: "bypass" }, [bypassToggle, " bypass"]),
        el("span", { class: "name" }, [pedal.name]),
        el("span", { class: "doc" }, [pedal.doc || ""]),
      ]),
      el(
        "div",
        { class: "knobs" },
        pedal.knobs.map((knob) => buildKnobWidget(pedal.name, knob))
      ),
    ]);
    root.appendChild(panel);
  });
}

function buildChainString() {
  return pedalOrder
    .filter((pedalName) => !bypassed.has(pedalName))
    .map((pedalName) => {
      const knobs = state[pedalName];
      const args = Object.entries(knobs)
        .map(([knobName, raw]) => `${knobName}=${raw}`)
        .join(",");
      return args ? `${pedalName}:${args}` : pedalName;
    })
    .join("/");
}

function scheduleEmit() {
  clearTimeout(debounceHandle);
  debounceHandle = setTimeout(emitChain, DEBOUNCE_MS);
}

function renderTargetStrip() {
  const strip = document.getElementById("targetStrip");
  const targets = ["phrase", "plan", "env", "argv", "json", "easyeffects", "placement"];
  strip.innerHTML = "";

  targets.forEach((t) => {
    const btn = el("button", {
      class: `target-btn ${t === currentTarget ? "active" : ""}`,
      onclick: () => {
        currentTarget = t;
        renderTargetStrip();
        scheduleEmit();
      },
    }, [t]);
    strip.appendChild(btn);
  });
}

function renderTimeline(placements) {
  const container = document.getElementById("timelinePane");
  if (!container) return;
  container.innerHTML = "";

  if (!Array.isArray(placements) || placements.length === 0) {
    container.appendChild(el("p", { class: "status-line" }, ["No placement frames to display."]));
    return;
  }

  // Calculate statistics
  const count = placements.length;
  const displacedFrames = placements.filter((p) => p.displaced);
  const displacedCount = displacedFrames.length;
  const maxNominal = Math.max(...placements.map((p) => p.nominal_s));
  const maxPlaced = Math.max(...placements.map((p) => p.placed_s));
  const maxLead = Math.max(...placements.map((p) => p.lead_s));
  const maxSat = Math.max(...placements.map((p) => p.saturation));
  const division = placements[0].division || "16";

  // Total span for positioning percentages
  const lastEventTime = Math.max(maxNominal, maxPlaced);
  const totalSpan = lastEventTime > 0 ? lastEventTime : 1;

  // 1. Summary header
  const summaryRow = el("div", { class: "timeline-summary" }, [
    el("div", { class: "timeline-stat" }, [
      el("span", { class: "stat-label" }, ["Division:"]),
      el("span", { class: "stat-value" }, [division]),
    ]),
    el("div", { class: "timeline-stat" }, [
      el("span", { class: "stat-label" }, ["Frames:"]),
      el("span", { class: "stat-value" }, [String(count)]),
    ]),
    el("div", { class: "timeline-stat" }, [
      el("span", { class: "stat-label" }, ["Displaced:"]),
      el("span", { class: "stat-value" }, [`${displacedCount} / ${count}`]),
    ]),
    el("div", { class: "timeline-stat" }, [
      el("span", { class: "stat-label" }, ["Span:"]),
      el("span", { class: "stat-value" }, [`${lastEventTime.toFixed(3)}s`]),
    ]),
    el("div", { class: "timeline-stat" }, [
      el("span", { class: "stat-label" }, ["Max Lead:"]),
      el("span", { class: "stat-value" }, [`${(maxLead * 1000).toFixed(1)}ms`]),
    ]),
    el("div", { class: "timeline-stat" }, [
      el("span", { class: "stat-label" }, ["Max Saturation:"]),
      el("span", { class: "stat-value" }, [`${(maxSat * 100).toFixed(0)}%`]),
    ]),
  ]);
  container.appendChild(summaryRow);

  // 2. Track & Ruler
  const trackWrap = el("div", { class: "timeline-track-wrap" });

  // Ruler markings (0%, 25%, 50%, 75%, 100%)
  const ruler = el("div", { class: "timeline-ruler" });
  [0, 25, 50, 75, 100].forEach((pct) => {
    const timeAtPct = (totalSpan * pct) / 100;
    const tick = el("span", {
      class: "timeline-ruler-tick",
      style: `left: ${pct}%`,
    }, [`${timeAtPct.toFixed(3)}s`]);
    ruler.appendChild(tick);
  });
  trackWrap.appendChild(ruler);

  // Track area
  const track = el("div", { class: "timeline-track" });
  track.appendChild(el("div", { class: "timeline-baseline" }));

  // Event nodes and displacement connectors
  placements.forEach((p) => {
    const nomPct = Math.min(100, Math.max(0, (p.nominal_s / totalSpan) * 100));
    const placePct = Math.min(100, Math.max(0, (p.placed_s / totalSpan) * 100));

    // Nominal grid tick
    const nomTick = el("div", {
      class: "timeline-nominal-tick",
      style: `left: ${nomPct}%`,
      title: `Nominal Grid Step ${p.index}: ${p.nominal_s.toFixed(3)}s`,
    });
    track.appendChild(nomTick);

    // Lead displacement bar connector
    if (p.displaced && nomPct > placePct) {
      const barWidth = nomPct - placePct;
      const connector = el("div", {
        class: "timeline-lead-connector",
        style: `left: ${placePct}%; width: ${barWidth}%`,
        title: `Frame ${p.index} Lead: -${(p.lead_s * 1000).toFixed(1)}ms (${(p.saturation * 100).toFixed(0)}% saturation)`,
      });
      track.appendChild(connector);
    }

    // Placed event marker node
    const tag = el("span", { class: "timeline-node-tag" }, [`#${p.index}`]);
    const node = el("div", {
      class: `timeline-node ${p.displaced ? "displaced" : ""}`,
      id: `timeline-node-${p.index}`,
      style: `left: ${placePct}%`,
      title: `Frame ${p.index}: placed at ${p.placed_s.toFixed(3)}s (nominal ${p.nominal_s.toFixed(3)}s, lead ${(p.lead_s * 1000).toFixed(1)}ms)`,
    }, [tag, String(p.index)]);

    node.addEventListener("click", () => {
      selectTimelineFrame(p.index);
    });

    track.appendChild(node);
  });
  trackWrap.appendChild(track);
  container.appendChild(trackWrap);

  // 3. Table / Inspector view
  const tableWrap = el("div", { class: "timeline-table-wrap" });
  const table = el("table", { class: "timeline-table" });
  const thead = el("thead", {}, [
    el("tr", {}, [
      el("th", {}, ["Frame"]),
      el("th", {}, ["Placed (s)"]),
      el("th", {}, ["Nominal (s)"]),
      el("th", {}, ["Lead (ms)"]),
      el("th", {}, ["Tail Saturation"]),
      el("th", {}, ["Division"]),
      el("th", {}, ["Status"]),
    ]),
  ]);
  table.appendChild(thead);

  const tbody = el("tbody", { id: "timelineTableBody" });
  placements.forEach((p) => {
    const satPct = (p.saturation * 100).toFixed(0);
    const satMeter = el("div", { class: "sat-bar-wrap" }, [
      el("div", { class: "sat-bar" }, [
        el("div", { class: "sat-bar-fill", style: `width: ${satPct}%` }),
      ]),
      el("span", {}, [`${satPct}%`]),
    ]);

    const badge = el(
      "span",
      { class: `timeline-badge ${p.displaced ? "displaced" : "grid"}` },
      [p.displaced ? `LED -${(p.lead_s * 1000).toFixed(1)}ms` : "ON GRID"]
    );

    const row = el(
      "tr",
      {
        id: `timeline-row-${p.index}`,
        style: "cursor: pointer;",
        onclick: () => selectTimelineFrame(p.index),
      },
      [
        el("td", { style: "font-weight: 700; color: var(--sr-highlight);" }, [`#${p.index}`]),
        el("td", {}, [`${p.placed_s.toFixed(3)}s`]),
        el("td", {}, [`${p.nominal_s.toFixed(3)}s`]),
        el("td", {}, [`${p.lead_s > 0 ? "-" + (p.lead_s * 1000).toFixed(1) + "ms" : "0.0ms"}`]),
        el("td", {}, [satMeter]),
        el("td", {}, [p.division]),
        el("td", {}, [badge]),
      ]
    );
    tbody.appendChild(row);
  });
  table.appendChild(tbody);
  tableWrap.appendChild(table);
  container.appendChild(tableWrap);
}

function selectTimelineFrame(index) {
  // Highlight node
  document.querySelectorAll(".timeline-node").forEach((n) => n.classList.remove("selected"));
  const node = document.getElementById(`timeline-node-${index}`);
  if (node) node.classList.add("selected");

  // Highlight table row
  document.querySelectorAll("#timelineTableBody tr").forEach((r) => r.classList.remove("highlighted"));
  const row = document.getElementById(`timeline-row-${index}`);
  if (row) {
    row.classList.add("highlighted");
    row.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
}

async function emitChain() {
  const chain = buildChainString();
  const target = currentTarget;
  document.getElementById("chainLine").textContent = chain;

  const statusLine = document.getElementById("statusLine");
  const outputPane = document.getElementById("outputPane");
  const timelinePane = document.getElementById("timelinePane");
  statusLine.textContent = "resolving…";

  let res;
  try {
    res = await fetch("/api/chain/emit", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ chain, target, max_frames: DEFAULT_MAX_FRAMES }),
    });
  } catch (err) {
    statusLine.textContent = "";
    if (outputPane) {
      outputPane.style.display = "block";
      outputPane.classList.add("is-error");
      outputPane.textContent = `Could not reach the xobpm API server: ${err}`;
    }
    if (timelinePane) timelinePane.style.display = "none";
    return;
  }

  const data = await res.json().catch(() => ({}));

  if (!res.ok) {
    statusLine.textContent = `${res.status}`;
    if (outputPane) {
      outputPane.style.display = "block";
      outputPane.classList.add("is-error");
      outputPane.textContent = data.error || `HTTP ${res.status}`;
    }
    if (timelinePane) timelinePane.style.display = "none";
    updateFrameMeter(0);
    return;
  }

  statusLine.textContent = "";
  if (target === "placement" || Array.isArray(data.output)) {
    if (outputPane) outputPane.style.display = "none";
    if (timelinePane) {
      timelinePane.style.display = "flex";
      renderTimeline(data.output);
    }
  } else {
    if (timelinePane) timelinePane.style.display = "none";
    if (outputPane) {
      outputPane.style.display = "block";
      outputPane.classList.remove("is-error");
      outputPane.textContent = typeof data.output === "string" ? data.output : JSON.stringify(data.output, null, 2);
    }
  }
  updateFrameMeter(data.frame_count);
}

function updateFrameMeter(count) {
  document.getElementById("frameCountText").textContent = `${count} / ${DEFAULT_MAX_FRAMES} frames`;
  const pct = Math.min(100, (count / DEFAULT_MAX_FRAMES) * 100);
  document.getElementById("frameBar").style.width = `${pct}%`;
  document.getElementById("frameMeter").classList.toggle("near-cap", pct > 80);
}

async function runChain() {
  const chain = buildChainString();
  const statusLine = document.getElementById("runStatusLine");
  const outputPane = document.getElementById("outputPane");
  const timelinePane = document.getElementById("timelinePane");
  const runBtn = document.getElementById("runButton");

  statusLine.textContent = "executing…";
  runBtn.disabled = true;

  try {
    const res = await fetch("/api/chain/run", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ chain }),
    });
    if (!res.ok) throw new Error(`POST /api/chain/run -> ${res.status}`);
    const data = await res.json();
    const results = data.results;

    let outputText = "";
    let isDeferred = false;

    results.forEach((r) => {
      if (r.status === "deferred") {
        isDeferred = true;
        outputText += `[Frame ${r.frame}] DEFERRED: ${r.reason}\n`;
      } else if (r.status === "failed") {
        outputText += `[Frame ${r.frame}] FAILED: ${r.reason || "execution error"}\n`;
      } else {
        // For executed frames, we show the summary of actions
        const actionSummary = r.actions.map((a) => `${a.pedal}(${a.kind}): ${a.status}`).join(", ");
        outputText += `[Frame ${r.frame}] OK: ${actionSummary}\n`;
      }
    });

    if (timelinePane) timelinePane.style.display = "none";
    if (outputPane) {
      outputPane.style.display = "block";
      outputPane.classList.toggle("is-error", isDeferred);
      if (isDeferred) {
        outputText = "⚠️ DEFERRED: " + outputText;
      }
      outputPane.textContent = outputText || "Chain executed with no output.";
    }
    statusLine.textContent = isDeferred ? "deferred" : "done";
  } catch (err) {
    statusLine.textContent = "error";
    if (timelinePane) timelinePane.style.display = "none";
    if (outputPane) {
      outputPane.style.display = "block";
      outputPane.classList.add("is-error");
      outputPane.textContent = `Run failed: ${err}`;
    }
  } finally {
    runBtn.disabled = false;
  }
}

async function loadRack() {
  const notice = document.getElementById("loadingNotice");
  try {
    const res = await fetch("/api/rack");
    if (!res.ok) throw new Error(`GET /api/rack -> ${res.status}`);
    const data = await res.json();
    notice?.remove();
    renderPanels(data.pedals);
    renderTargetStrip();
    await loadPresets();
    scheduleEmit();
  } catch (err) {
    notice.textContent = `Could not load /api/rack: ${err}. Is 'xobpm serve' running?`;
  }
}

document.getElementById("presetSelect").addEventListener("change", handlePresetChange);
document.getElementById("runButton").addEventListener("click", runChain);
loadRack();

