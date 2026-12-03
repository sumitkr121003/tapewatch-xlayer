/**
 * TapeWatch Frontend Application Logic
 * Single Page Application (SPA) for Circuit Integrity & Dependency Monitoring
 */

const API_BASE = "";

// Global App State
const state = {
  currentPage: "overview",
  stats: null,
  circuits: [],
  selectedCircuitId: 1,
  selectedCircuitData: null,
  checks: [],
  alerts: [],
  graphZoom: 1.0,
  graphPan: { x: 0, y: 0 },
  graphBaseScale: 1,
  graphResizeObserver: null,
  graphLayoutSize: null,
  isDraggingGraph: false,
  dragStart: { x: 0, y: 0 },
};

// Utilities
function showToast(message, type = "success") {
  const container = document.getElementById("toast-container");
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.innerHTML = `
    <span class="toast-icon">${type === "success" ? "✓" : "⚠"}</span>
    <span class="toast-msg">${message}</span>
  `;
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = "0";
    setTimeout(() => toast.remove(), 300);
  }, 4000);
}

function truncateAddress(addr) {
  if (!addr || addr.length < 12) return addr || "--";
  return `${addr.slice(0, 6)}...${addr.slice(-4)}`;
}

function truncateHash(hash) {
  if (!hash || hash.length < 14) return hash || "--";
  return `${hash.slice(0, 10)}...${hash.slice(-8)}`;
}

function formatHealthBadge(health) {
  switch (health) {
    case "Healthy":
      return '<span class="badge badge-healthy"><span class="pulse-dot"></span> Healthy</span>';
    case "Change detected":
      return '<span class="badge badge-warning">⚠ Change Detected</span>';
    case "Test mismatch":
      return '<span class="badge badge-danger">✖ Test Mismatch</span>';
    case "Unable to verify":
      return '<span class="badge badge-purple">? Unable to Verify</span>';
    default:
      return `<span class="badge badge-secondary">${health}</span>`;
  }
}

// Router
function navigateTo(page, param = null) {
  document.querySelector(".sidebar")?.classList.remove("open");
  state.currentPage = page;
  window.location.hash = param ? `${page}/${param}` : page;

  document.querySelectorAll(".nav-item").forEach((el) => {
    el.classList.toggle("active", el.getAttribute("data-page") === page);
  });

  document.querySelectorAll(".page-view").forEach((el) => {
    el.classList.remove("active");
  });

  const pageEl = document.getElementById(`page-${page}`);
  if (pageEl) {
    pageEl.classList.add("active");
  }

  // Update Top Bar titles
  const titleMap = {
    overview: { title: "Overview", sub: "Real-time circuit verification & on-chain state monitoring" },
    register: { title: "Register Circuit", sub: "Capture an immutable on-chain baseline and start cryptographic verification" },
    circuit: { title: "Circuit Details", sub: "Cryptographic breakdown, netlist signals, and on-chain evaluations" },
    dependencies: { title: "Dependency Explorer", sub: "Cross-contract dependency graph & recursive REF resolution" },
    history: { title: "Monitoring History", sub: "Audit trail of automated verification checks and snapshot comparisons" },
    alerts: { title: "Alert Details", sub: "Cryptographic mutations and evaluation mismatch alerts" },
  };

  const info = titleMap[page] || { title: "Dashboard", sub: "" };
  document.getElementById("page-title").textContent = info.title;
  document.getElementById("page-subtitle").textContent = info.sub;

  if (page === "overview") {
    loadOverviewData();
  } else if (page === "circuit") {
    loadCircuitDetails(param || state.selectedCircuitId);
  } else if (page === "dependencies") {
    loadDependencyGraph(param || state.selectedCircuitId);
  } else if (page === "history") {
    loadMonitoringHistory();
  } else if (page === "alerts") {
    loadAlertsView(param);
  }
}

function handleHashChange() {
  const hash = window.location.hash.replace(/^#/, "");
  if (!hash) {
    navigateTo("overview");
    return;
  }
  const parts = hash.split("/");
  const page = parts[0] === "circuits" ? "circuit" : parts[0];
  const param = parts[1] || null;
  navigateTo(page, param);
}

// Data Fetching: Overview
async function loadOverviewData() {
  try {
    const [statsRes, circuitsRes, checksRes] = await Promise.all([
      fetch(`${API_BASE}/api/stats`),
      fetch(`${API_BASE}/api/circuits`),
      fetch(`${API_BASE}/api/checks?limit=5`),
    ]);

    state.stats = await statsRes.json();
    state.circuits = await circuitsRes.json();
    const options = document.getElementById("global-search-options");
    if (options) options.innerHTML = state.circuits.map(c => `<option value="${c.id}">Circuit #${c.circuit_id} · ${c.processor}</option>`).join("");
    const recentChecks = await checksRes.json();

    // Render Stats
    document.getElementById("stat-total-circuits").textContent = state.stats.total_circuits;
    document.getElementById("stat-healthy-count").textContent = `${state.stats.healthy_circuits} Healthy`;
    document.getElementById("stat-changed-count").textContent = `${state.stats.change_detected_circuits} Changed`;
    document.getElementById("stat-total-snapshots").textContent = state.stats.total_snapshots;
    document.getElementById("stat-total-checks").textContent = state.stats.total_checks;
    document.getElementById("stat-total-alerts").textContent = state.stats.total_alerts;

    // Update alert badge in sidebar
    const alertBadge = document.getElementById("nav-alert-badge");
    if (state.stats.total_alerts > 0) {
      alertBadge.style.display = "inline-block";
      alertBadge.textContent = state.stats.total_alerts;
    } else {
      alertBadge.style.display = "none";
    }

    // Render Overview Circuits Table
    const tbodyCircuits = document.getElementById("tbody-overview-circuits");
    if (state.circuits.length === 0) {
      tbodyCircuits.innerHTML = `<tr><td colspan="9" class="text-center text-muted py-4">No circuits registered. Click 'Register Circuit' to begin.</td></tr>`;
    } else {
      tbodyCircuits.innerHTML = state.circuits
        .map((c) => {
          const meta = c.metadata || { nIn: 0, nOut: 0, nState: 0, gateCount: 0 };
          const monitoring = c.monitoring || {};
          return `
          <tr>
            <td><strong>#${c.circuit_id}</strong></td>
            <td class="font-mono text-cyan"><span data-copy="${c.processor}" title="Copy full processor address">${truncateAddress(c.processor)}</span></td>
            <td>${formatHealthBadge(c.health)}</td>
            <td class="font-mono">${meta.nIn} / ${meta.nOut} / ${meta.nState}</td>
            <td class="font-mono">${meta.gateCount} declared / ${c.expanded_gate_count || meta.gateCount} expanded</td>
            <td><span class="badge badge-secondary">${c.dependency_count} REF nodes</span></td>
            <td class="font-mono">#${c.last_block || "--"}</td>
            <td class="font-mono monitoring-summary"><span class="badge ${monitoring.enabled ? "badge-healthy" : "badge-secondary"}">${monitoring.enabled ? "Enabled" : "Paused"}</span> <input aria-label="Circuit ${c.circuit_id} interval in minutes" title="Interval in minutes (5–10080)" type="number" min="5" max="10080" value="${monitoring.interval_minutes || 15}" onchange="updateMonitoring(${c.id}, { interval_minutes: Number(this.value) })"><br><small>Next: ${monitoring.next_check_at ? new Date(monitoring.next_check_at).toLocaleString() : "--"}<br>Attempt: ${monitoring.last_attempt_at ? new Date(monitoring.last_attempt_at).toLocaleString() : "Never"}<br>Success: ${monitoring.last_successful_check_at ? new Date(monitoring.last_successful_check_at).toLocaleString() : "Never"}</small><br><button onclick="updateMonitoring(${c.id}, { enabled: ${!monitoring.enabled} })" class="btn btn-outline btn-xs">${monitoring.enabled ? "Pause" : "Resume"}</button></td>
            <td>
              <div class="btn-group-sm">
                <a href="#circuits/${c.id}" class="btn btn-secondary btn-xs">Details</a>
                <a href="#dependencies/${c.id}" class="btn btn-outline btn-xs">Graph</a>
                <button onclick="triggerRecheck(${c.id})" class="btn btn-primary btn-xs">Run Check Now</button>
              </div>
            </td>
          </tr>
        `;
        })
        .join("");
    }

    // Render Recent Checks
    const tbodyChecks = document.getElementById("tbody-recent-checks");
    if (recentChecks.length === 0) {
      tbodyChecks.innerHTML = `<tr><td colspan="6" class="text-center text-muted py-4">No verification checks recorded yet.</td></tr>`;
    } else {
      tbodyChecks.innerHTML = recentChecks
        .map((chk) => {
          const summary = chk.details?.changes?.length
            ? `${chk.details.changes.length} difference(s) detected`
            : "Cryptographic state match (OK)";
          return `
          <tr>
            <td class="font-mono">#${chk.id}</td>
            <td><strong>Circuit #${chk.circuit_id}</strong> (${truncateAddress(chk.processor)})</td>
            <td>${formatHealthBadge(chk.status === "Baseline" || chk.status === "No change" ? "Healthy" : ["Circuit changed", "Dependency changed", "Implementation changed"].includes(chk.status) ? "Change detected" : chk.status === "Test output mismatch" ? "Test mismatch" : chk.status)}</td>
            <td class="font-mono">${chk.block_number ? `#${chk.block_number}` : "--"}</td>
            <td class="text-secondary">${summary}</td>
            <td class="text-muted">${chk.created_at}</td>
          </tr>
        `;
        })
        .join("");
    }
  } catch (err) {
    console.error("Failed to load overview data:", err);
    showToast("Failed to connect to TapeWatch backend API", "error");
  }
}

// Data Fetching: Circuit Details
async function loadCircuitDetails(circuitId) {
  try {
    state.selectedCircuitId = circuitId;
    const res = await fetch(`${API_BASE}/api/circuits/${circuitId}`);
    if (!res.ok) throw new Error("Circuit not found");
    const data = await res.json();
    state.selectedCircuitData = data;

    const snap = data.latest_snapshot || {};
    const meta = snap.metadata || { nIn: 0, nOut: 0, nState: 0, gateCount: 0 };

    document.getElementById("cd-circuit-badge").textContent = `Circuit #${data.circuit_id}`;
    document.getElementById("cd-title").textContent = `Circuit #${data.circuit_id} (${meta.nIn}-In / ${meta.nOut}-Out)`;
    document.getElementById("cd-processor").textContent = data.processor;
    document.getElementById("cd-chain").textContent = `Chain ID: ${data.chain_id}`;
    document.getElementById("cd-created").textContent = `Registered ${data.created_at}`;
    renderMonitoringControls(data.monitoring, circuitId);

    const healthBadge = document.getElementById("cd-health-badge");
    healthBadge.className = `badge badge-lg ${data.health === "Healthy" ? "badge-healthy" : "badge-warning"}`;
    healthBadge.textContent = data.health;

    document.getElementById("cd-nin").textContent = meta.nIn;
    document.getElementById("cd-nout").textContent = meta.nOut;
    document.getElementById("cd-nstate").textContent = meta.nState;
    document.getElementById("cd-gates").textContent = meta.gateCount;
    document.getElementById("cd-expanded-gates").textContent = snap.expanded_gate_count || meta.gateCount;

    const validGates = snap.expanded_gate_count_valid !== false;
    document.getElementById("cd-gate-match").innerHTML = validGates
      ? `<span class="text-healthy">✓ Valid (${snap.expanded_gate_count} == ${meta.gateCount})</span>`
      : `<span class="text-danger">✖ Mismatch</span>`;

    document.getElementById("cd-netlist-hash").textContent = snap.netlist_hash || "--";
    document.getElementById("cd-dep-hash").textContent = snap.dependency_hash || "--";
    document.getElementById("cd-bytecode-hash").textContent = snap.implementation?.runtime_code_hash || "--";
    document.getElementById("cd-block").textContent = snap.block ? `#${snap.block.number} (${snap.block.hash})` : "--";

    // Test Vectors
    const tbodyVectors = document.getElementById("tbody-circuit-vectors");
    const testResults = snap.test_results || [];
    if (testResults.length === 0) {
      tbodyVectors.innerHTML = `<tr><td colspan="4" class="text-center text-muted">No test vectors registered for this circuit.</td></tr>`;
    } else {
      tbodyVectors.innerHTML = testResults
        .map(
          (t) => `
        <tr>
          <td class="font-mono text-cyan">${t.input}</td>
          <td class="font-mono">${t.expected}</td>
          <td class="font-mono">${t.actual}</td>
          <td>${t.matches ? '<span class="badge badge-healthy">Pass (Matched)</span>' : '<span class="badge badge-danger">Mismatch</span>'}</td>
        </tr>
      `
        )
        .join("");
    }

    // Netlist Instructions
    const tbodyNetlist = document.getElementById("tbody-circuit-netlist");
    const netlist = snap.netlist || [];
    if (netlist.length === 0) {
      tbodyNetlist.innerHTML = `<tr><td colspan="5" class="text-center text-muted">No netlist instructions decoded.</td></tr>`;
    } else {
      tbodyNetlist.innerHTML = netlist
        .map((rec) => {
          let inputsStr = "";
          let outStr = "";
          let refStr = "--";
          if (rec.type === "NAND") {
            inputsStr = `wires [${rec.a}, ${rec.b}]`;
            outStr = `wire [${rec.output_signal}]`;
          } else if (rec.type === "LATCH") {
            inputsStr = `d: wire [${rec.d}]`;
            outStr = `wire [${rec.output_signal}]`;
          } else if (rec.type === "REF") {
            inputsStr = `inputs [${rec.inputs.join(", ")}] (${rec.nIn} bits)`;
            outStr = `outputs [${rec.output_signals.join(", ")}] (${rec.nOut} bits)`;
            refStr = `<span class="font-mono text-cyan">Circuit #${rec.circuit_id}</span> on ${truncateAddress(rec.processor)}`;
          }
          return `
          <tr>
            <td class="font-mono text-muted">+${rec.offset}</td>
            <td><span class="badge ${rec.type === "REF" ? "badge-purple" : "badge-secondary"}">${rec.type}</span></td>
            <td class="font-mono">${inputsStr}</td>
            <td class="font-mono">${outStr}</td>
            <td>${refStr}</td>
          </tr>
        `;
        })
        .join("");
    }

    // Snapshots table
    const tbodySnaps = document.getElementById("tbody-circuit-snapshots");
    tbodySnaps.innerHTML = (data.snapshots || [])
      .map(
        (s) => `
      <tr>
        <td class="font-mono">#${s.id}</td>
        <td class="font-mono">#${s.block_number}</td>
        <td class="font-mono text-muted"><span data-copy="${s.block_hash}" title="Copy full block hash">${truncateHash(s.block_hash)}</span></td>
        <td class="font-mono text-cyan"><span data-copy="${s.snapshot_hash}" title="Copy full snapshot hash">${truncateHash(s.snapshot_hash)}</span></td>
        <td class="text-secondary">${s.created_at}</td>
      </tr>
    `
      )
      .join("");

    // Wire up recheck button
    const btnRecheck = document.getElementById("btn-recheck-circuit");
    btnRecheck.onclick = () => triggerRecheck(circuitId);
  } catch (err) {
    console.error("Failed to load circuit details:", err);
    showToast("Failed to load circuit details", "error");
  }
}

function renderMonitoringControls(monitoring, circuitId) {
  const settings = monitoring || {};
  document.getElementById("monitoring-state").textContent = settings.enabled ? "Automatic monitoring enabled" : "Monitoring paused";
  document.getElementById("monitoring-state").className = `badge ${settings.enabled ? "badge-healthy" : "badge-secondary"}`;
  document.getElementById("monitoring-interval").value = settings.interval_minutes || 15;
  document.getElementById("monitoring-next-check").textContent = settings.next_check_at ? new Date(settings.next_check_at).toLocaleString() : "Paused";
  document.getElementById("monitoring-last-attempt").textContent = settings.last_attempt_at ? new Date(settings.last_attempt_at).toLocaleString() : "Never";
  document.getElementById("monitoring-last-success").textContent = settings.last_successful_check_at ? new Date(settings.last_successful_check_at).toLocaleString() : "Never";
  const toggle = document.getElementById("btn-monitoring-toggle");
  toggle.textContent = settings.enabled ? "Pause" : "Resume";
  toggle.onclick = () => updateMonitoring(circuitId, { enabled: !settings.enabled });
  document.getElementById("monitoring-interval").onchange = (event) => updateMonitoring(circuitId, { interval_minutes: Number(event.target.value) });
}

async function updateMonitoring(circuitId, payload) {
  try {
    const res = await fetch(`${API_BASE}/api/circuits/${circuitId}/monitoring`, {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Could not update monitoring settings");
    showToast(data.enabled ? "Automatic monitoring enabled" : "Monitoring paused", "success");
    if (state.currentPage === "circuit") await loadCircuitDetails(circuitId);
    else await loadOverviewData();
  } catch (err) {
    showToast(err.message, "error");
  }
}

// Recheck Action
async function triggerRecheck(circuitId) {
  showToast(`Running live on-chain recheck for circuit #${circuitId}...`, "success");
  try {
    const res = await fetch(`${API_BASE}/api/circuits/${circuitId}/recheck`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const result = await res.json();
    if (!result.success) {
      showToast(`Verification issue: ${result.error || result.classification}`, "error");
      return;
    }
    showToast(`Recheck complete! Status: ${result.status} (Health: ${result.health})`, "success");
    if (state.currentPage === "circuit") {
      loadCircuitDetails(circuitId);
    } else {
      loadOverviewData();
    }
  } catch (err) {
    showToast(`Network error during recheck: ${err.message}`, "error");
  }
}

// Interactive Dependency Graph
async function loadDependencyGraph(circuitId) {
  try {
    state.selectedCircuitId = circuitId;
    const res = await fetch(`${API_BASE}/api/circuits/${circuitId}`);
    const data = await res.json();
    state.selectedCircuitData = data;

    const snap = data.latest_snapshot;
    if (!snap) return;

    // Populate dropdown
    const select = document.getElementById("select-graph-circuit");
    select.innerHTML = state.circuits.map((c) => `<option value="${c.id}" ${c.id == circuitId ? "selected" : ""}>Circuit #${c.circuit_id} (${truncateAddress(c.processor)})</option>`).join("");
    select.onchange = (e) => navigateTo("dependencies", e.target.value);

    // Build Graph Structure from dependency_graph & dependencies
    const graphMap = snap.dependency_graph || {};
    const rootKey = `${data.processor.toLowerCase()}:${data.circuit_id}`;

    document.getElementById("graph-node-count").textContent = Object.keys(graphMap).length || 1;
    document.getElementById("graph-gate-count").textContent = snap.expanded_gate_count || snap.metadata.gateCount;

    renderSvgGraph(rootKey, graphMap, snap);
  } catch (err) {
    console.error("Failed to load dependency graph:", err);
  }
}

function renderSvgGraph(rootKey, graphMap, snap) {
  const svg = document.getElementById("dep-svg-canvas");
  const container = document.getElementById("graph-container");
  if (state.graphResizeObserver) state.graphResizeObserver.disconnect();
  svg.replaceChildren();
  const layoutSize = { width: container.clientWidth, height: container.clientHeight };

  const root = graphMap[rootKey] || {
    processor: snap.processor,
    circuit_id: snap.circuit_id,
    metadata: snap.metadata,
    netlist_hash: snap.netlist_hash,
    netlist: snap.netlist || [],
    dependencies: snap.dependencies || [],
    expanded_gate_count: snap.expanded_gate_count,
  };
  const graph = new Map();
  graph.set(rootKey, { ...root, key: rootKey, depth: 0 });
  const edges = [];
  const queue = [rootKey];
  const visited = new Set([rootKey]);
  let hasCycle = false;
  let maxDepth = 0;

  while (queue.length) {
    const from = queue.shift();
    const parent = graph.get(from);
    for (const dep of parent.dependencies || []) {
      const to = `${dep.processor.toLowerCase()}:${dep.circuit_id}`;
      edges.push({ from, to });
      if (visited.has(to)) {
        // Repeated dependencies are valid; only an edge to an ancestor is a cycle.
        let ancestor = from;
        while (ancestor) {
          if (ancestor === to) { hasCycle = true; break; }
          ancestor = graph.get(ancestor)?.parent;
        }
        continue;
      }
      const child = graphMap[to];
      if (!child) continue;
      const depth = parent.depth + 1;
      graph.set(to, { ...child, key: to, depth, parent: from });
      visited.add(to);
      queue.push(to);
      maxDepth = Math.max(maxDepth, depth);
    }
  }

  const nodes = [...graph.values()];
  const layers = Array.from({ length: maxDepth + 1 }, (_, depth) => nodes.filter(node => node.depth === depth));
  const stacked = layoutSize.width < 640;
  const nodeWidth = node => node.key === rootKey ? 240 : 200;
  const nodeHeight = node => node.key === rootKey ? 72 : 64;
  const horizontalGap = stacked ? 0 : 96;
  const verticalGap = stacked ? 40 : 96;
  const marginX = 56;
  const marginY = 48;
  const rowWidths = layers.map(layer => layer.reduce((sum, node) => sum + nodeWidth(node), 0) + Math.max(0, layer.length - 1) * horizontalGap);
  const graphWidth = stacked
    ? Math.max(layoutSize.width, Math.max(...nodes.map(nodeWidth)) + marginX * 2)
    : Math.max(layoutSize.width, Math.max(0, ...rowWidths) + marginX * 2);
  const rowHeights = stacked
    ? nodes.map(nodeHeight)
    : layers.map(layer => Math.max(1, ...layer.map(nodeHeight)));
  const graphHeight = marginY * 2 + rowHeights.reduce((sum, height) => sum + height, 0) + Math.max(0, rowHeights.length - 1) * verticalGap;
  let priorRowsHeight = 0;
  let stackedRow = 0;
  layers.forEach((layer, depth) => {
    const span = rowWidths[depth];
    let cursorX = (graphWidth - span) / 2;
    layer.forEach(node => {
      const width = nodeWidth(node);
      const height = nodeHeight(node);
      if (stacked) {
        node.x = graphWidth / 2;
        node.y = marginY + priorRowsHeight + height / 2;
        priorRowsHeight += height + (stackedRow < nodes.length - 1 ? verticalGap : 0);
        stackedRow += 1;
      } else {
        node.x = cursorX + width / 2;
        node.y = marginY + priorRowsHeight + rowHeights[depth] / 2;
        cursorX += width + horizontalGap;
      }
    });
    if (!stacked) priorRowsHeight += rowHeights[depth] + (depth < layers.length - 1 ? verticalGap : 0);
  });

  svg.setAttribute("viewBox", `0 0 ${graphWidth} ${graphHeight}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `Dependency graph with ${nodes.length} circuits and ${edges.length} REF edges`);
  const group = document.createElementNS("http://www.w3.org/2000/svg", "g");
  group.setAttribute("id", "graph-transform-group");
  group.setAttribute("transform", `translate(${state.graphPan.x}, ${state.graphPan.y}) scale(${state.graphZoom})`);
  svg.appendChild(group);

  const defs = document.createElementNS("http://www.w3.org/2000/svg", "defs");
  defs.innerHTML = `<marker id="arrow-active" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z" fill="#00E5FF" /></marker><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z" fill="#2C2C2C" /></marker>`;
  group.appendChild(defs);

  for (const edge of edges) {
    const source = graph.get(edge.from);
    const target = graph.get(edge.to);
    if (!source || !target) continue;
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    const startY = source.y + (source.key === rootKey ? 36 : 32);
    const endY = target.y - 32;
    path.setAttribute("d", `M ${source.x} ${startY} C ${source.x} ${(startY + endY) / 2}, ${target.x} ${(startY + endY) / 2}, ${target.x} ${endY}`);
    path.setAttribute("class", "dependency-edge");
    path.setAttribute("data-from", edge.from);
    path.setAttribute("data-to", edge.to);
    path.setAttribute("stroke", "#2C2C2C");
    path.setAttribute("stroke-width", "2");
    path.setAttribute("fill", "none");
    path.setAttribute("marker-end", "url(#arrow)");
    group.appendChild(path);
  }

  for (const node of nodes) {
    const isRoot = node.key === rootKey;
    const width = isRoot ? 240 : 200;
    const height = isRoot ? 72 : 64;
    const processor = node.processor || node.key.split(":")[0];
    const circuitId = node.circuit_id ?? Number(node.key.split(":").at(-1));
    const metadata = node.metadata || {};
    const groupNode = document.createElementNS("http://www.w3.org/2000/svg", "g");
    groupNode.setAttribute("class", `dependency-node${isRoot ? " is-root" : ""}`);
    groupNode.setAttribute("transform", `translate(${node.x - width / 2}, ${node.y - height / 2})`);
    groupNode.setAttribute("tabindex", "0");
    groupNode.setAttribute("role", "button");
    groupNode.setAttribute("aria-label", `Inspect circuit ${circuitId} at ${processor}`);
    groupNode.dataset.nodeKey = node.key;
    const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    rect.setAttribute("width", width);
    rect.setAttribute("height", height);
    rect.setAttribute("rx", "8");
    groupNode.appendChild(rect);
    const lines = [
      [`Circuit #${circuitId}${isRoot ? " · ROOT" : ""}`, 20, isRoot],
      [`${metadata.gateCount ?? "?"} gates · ${metadata.nIn ?? "?"} in → ${metadata.nOut ?? "?"} out`, 39, false],
      [truncateAddress(processor), 56, false],
    ];
    lines.forEach(([label, y, emphasized], index) => {
      const text = document.createElementNS("http://www.w3.org/2000/svg", "text");
      text.setAttribute("x", "12");
      text.setAttribute("y", String(y));
      text.setAttribute("class", index === 2 ? "node-address" : emphasized ? "node-title" : "node-meta");
      text.textContent = label;
      groupNode.appendChild(text);
    });
    const fullNode = {
      id: node.key, circuit_id: circuitId, processor,
      label: `Circuit #${circuitId}${isRoot ? " (ROOT)" : ""}`,
      gates: metadata.gateCount, expanded: node.expanded_gate_count,
      nIn: metadata.nIn, nOut: metadata.nOut,
      hash: node.netlist_hash, netlist: node.netlist || [], isRoot,
    };
    groupNode.addEventListener("click", () => selectGraphNode(groupNode, fullNode));
    groupNode.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); selectGraphNode(groupNode, fullNode); }
    });
    group.appendChild(groupNode);
  }

  document.getElementById("graph-node-count").textContent = String(nodes.length);
  document.getElementById("graph-gate-count").textContent = snap.expanded_gate_count ?? snap.metadata.gateCount;
  const acyclic = document.getElementById("graph-acyclic-status");
  acyclic.textContent = hasCycle ? "Cycle detected" : "Acyclic";
  acyclic.className = `badge ${hasCycle ? "badge-danger" : "badge-healthy"}`;
  const depthStatus = document.getElementById("graph-depth-status");
  depthStatus.textContent = `${maxDepth} / 16 levels`;
  depthStatus.className = `badge ${maxDepth <= 16 ? "badge-healthy" : "badge-warning"}`;

  const fit = () => {
    const width = container.clientWidth;
    const height = container.clientHeight;
    if (!width || !height) return;
    // The SVG viewBox already scales to its CSS viewport. Convert the desired
    // screen fit back into viewBox units before applying the inner-group transform.
    state.graphBaseScale = Math.min(width / graphWidth, height / graphHeight);
    const fittedScreenScale = Math.min((width - 48) / graphWidth, (height - 48) / graphHeight);
    state.graphZoom = Math.max(0.05, fittedScreenScale / state.graphBaseScale);
    // The browser letterboxes the viewBox with xMidYMid meet when aspect ratios
    // differ. Center the group in viewBox units so that offset stays symmetric.
    state.graphPan = {
      x: (graphWidth - graphWidth * state.graphZoom) / 2,
      y: (graphHeight - graphHeight * state.graphZoom) / 2,
    };
    updateGraphTransform();
  };
  const relayout = () => requestAnimationFrame(() => {
    const nextSize = { width: container.clientWidth, height: container.clientHeight };
    if (!nextSize.width || !nextSize.height) return;
    if (!state.graphLayoutSize || nextSize.width !== state.graphLayoutSize.width || nextSize.height !== state.graphLayoutSize.height) {
      renderSvgGraph(rootKey, graphMap, snap);
    } else {
      fit();
    }
  });
  state.graphLayoutSize = layoutSize;
  state.graphResizeObserver = new ResizeObserver(relayout);
  state.graphResizeObserver.observe(container);
  document.getElementById("btn-zoom-fit").onclick = fit;
  window.onresize = relayout;
  // The active page can finish its responsive layout after route navigation.
  requestAnimationFrame(relayout);
  document.getElementById("btn-zoom-export").onclick = () => {
    const clone = svg.cloneNode(true);
    clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    const blob = new Blob([new XMLSerializer().serializeToString(clone)], { type: "image/svg+xml" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url; link.download = `tapewatch-dependencies-${snap.circuit_id}.svg`;
    link.click(); URL.revokeObjectURL(url);
  };
  setupGraphInteractions(svg);
  fit();
}

function selectGraphNode(element, node) {
  document.querySelectorAll(".dependency-node.is-selected").forEach(item => item.classList.remove("is-selected"));
  element.classList.add("is-selected");
  document.querySelectorAll(".dependency-edge").forEach(edge => {
    const connected = edge.dataset.from === node.id || edge.dataset.to === node.id;
    edge.classList.toggle("is-connected", connected);
    if (connected) edge.setAttribute("marker-end", "url(#arrow-active)");
    else edge.setAttribute("marker-end", "url(#arrow)");
  });
  openNodeInspector(node);
}
function openNodeInspector(node) {
  const panel = document.getElementById("node-inspector-panel");
  panel.style.display = "block";

  document.getElementById("inspect-title").textContent = `Node Inspector: ${node.label}`;
  document.getElementById("inspect-key").textContent = node.id;
  document.getElementById("inspect-processor").textContent = node.processor;
  document.getElementById("inspect-cid").textContent = node.circuit_id;
  document.getElementById("inspect-gates").textContent = `${node.gates} declared`;
  document.getElementById("inspect-expanded").textContent = `${node.expanded ?? "Unavailable"} primitive NAND/LATCH`;
  document.getElementById("inspect-arity").textContent = `${node.nIn} inputs, ${node.nOut} outputs`;
  document.getElementById("inspect-hash").textContent = node.hash;

  const tbody = document.getElementById("tbody-inspect-instructions");
  if (!node.netlist || node.netlist.length === 0) {
    tbody.innerHTML = `<tr><td colspan="4" class="text-muted">No raw instructions loaded for this node.</td></tr>`;
  } else {
    tbody.innerHTML = node.netlist
      .map((r) => {
        let inStr = r.type === "NAND" ? `[${r.a}, ${r.b}]` : r.type === "LATCH" ? `[${r.d}]` : `[${(r.inputs || []).join(", ")}]`;
        let outStr = r.type === "REF" ? `[${(r.output_signals || []).join(", ")}]` : `[${r.output_signal}]`;
        return `
        <tr>
          <td class="font-mono text-muted">+${r.offset}</td>
          <td><span class="badge ${r.type === "REF" ? "badge-purple" : "badge-secondary"}">${r.type}</span></td>
          <td class="font-mono">${inStr}</td>
          <td class="font-mono">${outStr}</td>
        </tr>
      `;
      })
      .join("");
  }

  document.getElementById("btn-close-inspector").onclick = () => {
    panel.style.display = "none";
  };
}

function setupGraphInteractions(svg) {
  const container = document.getElementById("graph-container");

  container.onmousedown = (e) => {
    state.isDraggingGraph = true;
    const scale = state.graphBaseScale || 1;
    state.dragStart = { x: e.clientX / scale - state.graphPan.x, y: e.clientY / scale - state.graphPan.y };
  };

  window.onmousemove = (e) => {
    if (!state.isDraggingGraph) return;
    const scale = state.graphBaseScale || 1;
    state.graphPan.x = e.clientX / scale - state.dragStart.x;
    state.graphPan.y = e.clientY / scale - state.dragStart.y;
    updateGraphTransform();
  };

  window.onmouseup = () => {
    state.isDraggingGraph = false;
  };

  // Scroll-to-zoom
  container.addEventListener("wheel", (e) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? -0.1 : 0.1;
    state.graphZoom = Math.min(Math.max(state.graphZoom + delta, 0.05), 3.0);
    updateGraphTransform();
  }, { passive: false });

  document.getElementById("btn-zoom-in").onclick = () => {
    state.graphZoom = Math.min(state.graphZoom + 0.15, 2.5);
    updateGraphTransform();
  };

  document.getElementById("btn-zoom-out").onclick = () => {
    state.graphZoom = Math.max(state.graphZoom - 0.15, 0.05);
    updateGraphTransform();
  };

  document.getElementById("btn-zoom-reset").onclick = () => {
    state.graphZoom = 1.0;
    state.graphPan = { x: 0, y: 0 };
    updateGraphTransform();
  };
}

function updateGraphTransform() {
  const g = document.getElementById("graph-transform-group");
  if (g) {
    g.setAttribute("transform", `translate(${state.graphPan.x}, ${state.graphPan.y}) scale(${state.graphZoom})`);
  }
}

// Data Fetching: Monitoring History
async function loadMonitoringHistory() {
  try {
    const res = await fetch(`${API_BASE}/api/checks?limit=100`);
    state.checks = await res.json();
    renderHistoryTable();

    document.getElementById("filter-history-status").onchange = renderHistoryTable;
    document.getElementById("filter-history-from").onchange = renderHistoryTable;
    document.getElementById("filter-history-to").onchange = renderHistoryTable;
    document.getElementById("filter-history-circuit").oninput = renderHistoryTable;
  } catch (err) {
    console.error("Failed to load monitoring history:", err);
  }
}

function renderHistoryTable() {
  const tbody = document.getElementById("tbody-full-history");
  const filter = document.getElementById("filter-history-status").value;
  const from = document.getElementById("filter-history-from").value;
  const to = document.getElementById("filter-history-to").value;
  const circuitQuery = document.getElementById("filter-history-circuit").value.trim().toLowerCase();
  let filtered = state.checks.filter(chk => {
    const day = String(chk.created_at || "").slice(0, 10);
    if (from && day < from) return false;
    if (to && day > to) return false;
    if (circuitQuery && !String(chk.circuit_id).includes(circuitQuery) && !String(chk.circuit_ref).includes(circuitQuery)) return false;
    if (filter === "Healthy") return chk.status === "No change" || chk.status === "Baseline";
    if (filter === "Change detected") return ["Circuit changed", "Dependency changed", "Implementation changed"].includes(chk.status);
    if (filter === "Test mismatch") return chk.status === "Test output mismatch";
    if (filter === "Unable to verify") return chk.status === "Unable to verify";
    return true;
  });

  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="text-center text-muted py-4">No records found matching filters.</td></tr>`;
    return;
  }
  tbody.innerHTML = filtered.map(chk => {
    const summary = chk.details?.changes?.length
      ? chk.details.changes.map(change => change.explanation || change.field).join(" | ")
      : "Cryptographic baseline match (OK)";
    return `
      <tr>
        <td class="font-mono">#${chk.id}</td>
        <td><strong>Circuit #${chk.circuit_id}</strong></td>
        <td class="font-mono text-cyan">${truncateAddress(chk.processor)}</td>
        <td>${formatHealthBadge(chk.status === "Baseline" || chk.status === "No change" ? "Healthy" : ["Circuit changed", "Dependency changed", "Implementation changed"].includes(chk.status) ? "Change detected" : chk.status === "Test output mismatch" ? "Test mismatch" : chk.status)}</td>
        <td class="font-mono">${chk.block_number ? `#${chk.block_number}` : "--"}</td>
        <td class="text-secondary" style="max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">${summary}</td>
        <td class="text-muted">${chk.created_at}</td>
      </tr>`;
  }).join("");
}

// Data Fetching: Alert Details
async function loadAlertsView(alertId = null) {
  try {
    const res = await fetch(`${API_BASE}/api/alerts?limit=50`);
    state.alerts = await res.json();

    const emptyState = document.getElementById("alerts-empty-state");
    const tableContainer = document.getElementById("alerts-table-container");
    const tbody = document.getElementById("tbody-alerts-list");

    if (state.alerts.length === 0) {
      emptyState.style.display = "flex";
      tableContainer.style.display = "none";
    } else {
      emptyState.style.display = "none";
      tableContainer.style.display = "block";

      tbody.innerHTML = state.alerts
        .map((a) => {
          const diffs = a.details?.changes?.length ? a.details.changes.map((c) => c.field).join(", ") : "Detected Difference";
          return `
          <tr>
            <td class="font-mono">#${a.id}</td>
            <td><strong>Circuit #${a.circuit_id}</strong></td>
            <td>${formatHealthBadge(a.status === "Test output mismatch" ? "Test mismatch" : ["Circuit changed", "Dependency changed", "Implementation changed"].includes(a.status) ? "Change detected" : a.status)}</td>
            <td class="font-mono">#${a.block_number || "--"}</td>
            <td class="text-warning">${diffs}</td>
            <td class="text-muted">${a.created_at}</td>
            <td>
              <button onclick="viewAlertDeepDive(${a.id})" class="btn btn-outline btn-xs">Inspect Diff</button>
            </td>
          </tr>
        `;
        })
        .join("");
    }

    if (alertId) {
      viewAlertDeepDive(alertId);
    }
  } catch (err) {
    console.error("Failed to load alerts:", err);
  }
}

async function viewAlertDeepDive(alertId) {
  const panel = document.getElementById("alert-detail-view");
  try {
    const res = await fetch(`${API_BASE}/api/alerts/${alertId}`);
    const alert = await res.json();

    panel.style.display = "block";
    document.getElementById("alert-view-title").textContent = `Alert Deep Dive: Alert #${alert.id}`;
    document.getElementById("alert-view-status").textContent = alert.status;
    document.getElementById("alert-view-circuit").textContent = `Circuit #${alert.circuit_id} (${alert.processor})`;
    document.getElementById("alert-view-time").textContent = alert.created_at;
    const details = alert.details || {};
    const baselineBlock = details.baseline_block || {};
    const checkedBlock = details.checked_block || {};
    document.getElementById("alert-baseline-block").textContent = baselineBlock.number != null ? `#${baselineBlock.number}` : "Not captured";
    document.getElementById("alert-baseline-hash").textContent = baselineBlock.hash || "Not captured";
    document.getElementById("alert-checked-block").textContent = checkedBlock.number != null ? `#${checkedBlock.number}` : (alert.block_number != null ? `#${alert.block_number}` : "Not captured");
    document.getElementById("alert-checked-hash").textContent = checkedBlock.hash || alert.block_hash || "Not captured";
    const comparisonBody = document.getElementById("tbody-alert-comparison");
    comparisonBody.replaceChildren();
    const comparisonChanges = details.changes || [];
    if (comparisonChanges.length) {
      comparisonChanges.forEach(change => {
        const row = document.createElement("tr");
        [change.field || "Unspecified field", change.before, change.after].forEach(value => {
          const cell = document.createElement("td");
          cell.className = "font-mono";
          cell.textContent = value === undefined || value === null ? "Not captured" : (typeof value === "string" ? value : JSON.stringify(value));
          row.appendChild(cell);
        });
        comparisonBody.appendChild(row);
      });
    } else {
      const row = document.createElement("tr");
      const cell = document.createElement("td"); cell.colSpan = 3; cell.textContent = "No field-level comparison was captured.";
      row.appendChild(cell); comparisonBody.appendChild(row);
    }

    const changesContainer = document.getElementById("alert-view-changes");
    const changes = alert.details?.changes || [];

    if (changes.length === 0) {
      changesContainer.innerHTML = `<div class="diff-item"><div class="diff-expl">No explicit changes recorded.</div></div>`;
    } else {
      changesContainer.innerHTML = changes
        .map(
          (c) => `
        <div class="diff-item">
          <div class="diff-field">${c.field}</div>
          <div class="diff-expl">${c.explanation || "Detected cryptographic difference against baseline."}</div>
        </div>
      `
        )
        .join("");
    }

    document.getElementById("alert-view-raw-json").textContent = JSON.stringify(alert.details, null, 2);
    document.getElementById("btn-close-alert-view").onclick = () => {
      panel.style.display = "none";
    };
  } catch (err) {
    showToast("Failed to load alert details", "error");
  }
}

// Register Circuit Flow
function setupRegistrationForm() {
  const form = document.getElementById("form-register-circuit");
  const btnXor = document.getElementById("btn-load-preset-xor");
  const btnClear = document.getElementById("btn-clear-vectors");
  const textarea = document.getElementById("reg-vectors");

  btnXor.onclick = () => {
    textarea.value = JSON.stringify(
      [
        { input: "0x00", expected: "0x00" },
        { input: "0x01", expected: "0x01" },
        { input: "0x02", expected: "0x01" },
        { input: "0x03", expected: "0x00" },
      ],
      null,
      2
    );
  };

  btnClear.onclick = () => {
    textarea.value = "[]";
  };

  form.onsubmit = async (e) => {
    e.preventDefault();
    const processor = document.getElementById("reg-processor").value.trim();
    const circuitId = parseInt(document.getElementById("reg-circuit-id").value, 10);
    const rpcUrl = document.getElementById("reg-rpc").value.trim();
    let vectors = [];

    try {
      vectors = JSON.parse(textarea.value);
    } catch (err) {
      showToast("Invalid JSON in Test Vectors textarea", "error");
      return;
    }

    const progressCard = document.getElementById("reg-progress-card");
    progressCard.style.display = "block";

    const steps = Array.from({ length: 6 }, (_, index) => document.getElementById(`step-${index + 1}`));

    steps.forEach((s) => (s.className = "pipe-step"));
    steps[0].className = "pipe-step active";

    try {
      const res = await fetch(`${API_BASE}/api/circuits`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          processor: processor,
          circuit_id: circuitId,
          test_vectors: vectors,
          rpc_url: rpcUrl,
        }),
      });

      const data = await res.json();
      if (!data.success) {
        throw new Error(data.error || "Registration failed");
      }

      steps.forEach((s) => (s.className = "pipe-step done"));
      showToast(`Circuit #${circuitId} registered successfully! Baseline saved.`, "success");
      setTimeout(() => {
        navigateTo("circuit", data.circuit_ref);
      }, 1000);
    } catch (err) {
      showToast(`Registration error: ${err.message}`, "error");
    }
  };
}

// Quick E2E Demonstration (Part C)
async function setupE2EDemo() {
  const runDemo = async () => {
    showToast("Starting live Part C verification pipeline on X Layer...", "success");
    try {
      const res = await fetch(`${API_BASE}/api/demo/run-e2e`, { method: "POST" });
      const data = await res.json();
      if (!data.success) {
        showToast(`Demo pipeline failed: ${data.error}`, "error");
        return;
      }
      showToast(`E2E Pipeline Passed! Resolved deps: [${data.dependencies_resolved.join(", ")}], XOR tests: 4/4 PASS`, "success");
      navigateTo("circuit", data.circuit_ref);
    } catch (err) {
      showToast(`Error running demonstration: ${err.message}`, "error");
    }
  };

  const btnQuick = document.getElementById("btn-quick-e2e");
  const btnBanner = document.getElementById("btn-banner-demo");
  if (btnQuick) btnQuick.onclick = runDemo;
  if (btnBanner) btnBanner.onclick = runDemo;
}

// Global Refresh & Mobile Menu
function setupGlobalControls() {
  document.querySelector(".sidebar-nav")?.addEventListener("click", () => {
    document.querySelector(".sidebar")?.classList.remove("open");
  });
  const btnRefresh = document.getElementById("btn-refresh-global");
  if (btnRefresh) {
    btnRefresh.onclick = () => {
      showToast("Refreshing data...", "success");
      handleHashChange();
    };
  }

  const search = document.getElementById("global-search");
  search?.addEventListener("keydown", event => {
    if (event.key !== "Enter") return;
    const query = search.value.trim().toLowerCase();
    const match = state.circuits.find(c => String(c.id) === query || String(c.circuit_id) === query || c.processor.toLowerCase() === query);
    if (match) navigateTo("circuit", match.id);
    else showToast("No registered circuit matches that reference", "info");
  });
  document.addEventListener("click", async event => {
    const element = event.target.closest("[data-copy], .font-mono");
    if (!element) return;
    const value = element.dataset.copy || element.textContent.trim();
    if (!/^0x[0-9a-f]{40,64}$/i.test(value)) return;
    try {
      await navigator.clipboard.writeText(value);
      showToast("Copied to clipboard", "success");
    } catch (_) {
      showToast("Clipboard access is unavailable in this browser", "error");
    }
  });
  const mobileToggle = document.getElementById("mobile-menu-toggle");
  const sidebar = document.querySelector(".sidebar");
  if (mobileToggle) {
    mobileToggle.onclick = () => {
      sidebar.classList.toggle("open");
    };
  }
}

// App Initialization
window.addEventListener("DOMContentLoaded", () => {
  setupRegistrationForm();
  setupE2EDemo();
  setupGlobalControls();

  window.addEventListener("hashchange", handleHashChange);
  window.addEventListener("keydown", event => {
    const target = event.target;
    const editing = target instanceof HTMLElement && (target.matches("input, textarea, select") || target.isContentEditable);
    if (event.key === "/" && !editing) {
      event.preventDefault();
      document.getElementById("global-search")?.focus();
      return;
    }
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      if (state.currentPage === "register") document.getElementById("form-register-circuit")?.requestSubmit();
      else if (state.currentPage === "circuit") document.getElementById("btn-recheck-circuit")?.click();
      return;
    }
    if (event.key === "Escape") {
      const inspector = document.getElementById("node-inspector-panel");
      const alert = document.getElementById("alert-detail-view");
      if (inspector) inspector.style.display = "none";
      if (alert) alert.style.display = "none";
      document.querySelector(".sidebar")?.classList.remove("open");
      document.getElementById("global-search")?.blur();
    }
  });
  handleHashChange();
});



