"use strict";

const $ = id => document.getElementById(id);
const numeric = value => Number.isFinite(value) && value >= 0;
const number = Number.isFinite;
const byLabel = (a, b) => a.localeCompare(b, undefined, { numeric: true });
const unique = values => [...new Set(values)];
const maximum = values => values.reduce((max, value) => Math.max(max, value), -Infinity);
const minimum = values => values.reduce((min, value) => Math.min(min, value), Infinity);
const formatNumber = new Intl.NumberFormat("en");
const formatValue = value => Number.isInteger(value)
  ? formatNumber.format(value)
  : Number(value.toPrecision(3)).toLocaleString("en", { maximumFractionDigits: 6 });
const formatSeconds = value => (Math.abs(value) < .0005 ? 0 : value).toFixed(3).replace(/\.?0+$/, "");
const duration = ms => ms < 1000 ? `${formatValue(ms)} ms` : `${formatValue(ms / 1000)} s`;
const nodeColors = ["#185bbb", "#077d65", "#a34c17", "#7953a1", "#a62657", "#426273"];
const dashes = [[], [6, 3], [2, 3], [9, 3, 2, 3]];
const statusOK = row => row.http_status >= 200 && row.http_status < 300;
const nodeOK = row => row.state === "completed" || statusOK(row);
const timeMs = input => {
  if (typeof input !== "string") return NaN;
  const match = input.match(/^(.*:\d\d)\.(\d+)(Z|[+-]\d\d:\d\d)$/);
  return match ? Date.parse(match[1] + match[3]) + Number("0." + match[2]) * 1000 : Date.parse(input);
};

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function quantile(values, percent) {
  if (!values.length) return null;
  values.sort((a, b) => a - b);
  return values[Math.ceil(values.length * percent / 100) - 1];
}

function distinct(values) {
  return unique(values.filter(value => value !== null && value !== undefined && value !== ""));
}

function displayDataset(value) {
  const key = String(value || "").toLowerCase().replaceAll("-", "");
  return ({ sift1m: "SIFT1M", deep1m: "Deep1M", glove100: "GloVe-100" })[key] || value;
}

function detectDataset(manifest) {
  const explicit = manifest?.index?.dataset_profile ?? manifest?.dataset_profile;
  if (explicit) return displayDataset(explicit);
  const paths = [manifest?.resolved_config?.index?.path, manifest?.resolved_config?.index?.manifest_path];
  for (const path of paths) {
    if (typeof path !== "string") continue;
    const match = path.split(/[\\/]/).find(part => ["sift1m", "deep1m", "glove100"].includes(
      part.toLowerCase().replaceAll("-", "")));
    if (match) return displayDataset(match);
  }
  return null;
}

function policyName(policy) {
  return ({
    round_robin: "round-robin",
    health_p2c: "health P2C",
    health_p2c_tolerant: "tolerant health P2C",
    p2c_inflight: "in-flight P2C"
  })[policy] || policy;
}

function scheduleLabel(schedule) {
  if (!Array.isArray(schedule) || !schedule.length) return null;
  const rates = schedule.map(phase => Number(phase.rate));
  if (rates.length > 5) {
    return `${rates.length} steps · ${formatValue(Math.min(...rates))}–${formatValue(Math.max(...rates))} req/s`;
  }
  return `${rates.map(formatValue).join(" → ")} req/s`;
}

async function jsonFile(entry, warnings) {
  try {
    return JSON.parse((await entry.file.text()).replace(/^\uFEFF/, ""));
  } catch {
    warnings.push(`Invalid JSON: ${entry.path}`);
    return null;
  }
}

async function jsonLinesFile(entry, warnings) {
  const raw = (await entry.file.text()).replace(/^\uFEFF/, "");
  const rows = [];
  let invalid = 0;
  for (const line of raw.split(/\r?\n/)) {
    if (!line.trim()) continue;
    try {
      const row = JSON.parse(line);
      if (row && typeof row === "object" && !Array.isArray(row)) rows.push(row);
      else invalid++;
    } catch {
      invalid++;
    }
  }
  if (invalid) warnings.push(`${entry.path}: skipped ${formatNumber.format(invalid)} invalid rows.`);
  return rows;
}

function timelineRows(rows, getTime, path, warnings) {
  const timed = rows.flatMap(row => {
    const time = getTime(row);
    return number(time) ? [{ ...row, time }] : [];
  });
  if (timed.length < rows.length) {
    warnings.push(`${path}: ${formatNumber.format(rows.length - timed.length)} rows have an invalid timestamp.`);
  }
  return timed.sort((a, b) => a.time - b.time);
}

function processFiles(paths) {
  const groups = new Map();
  const setup = [];
  const cpuSnapshots = [];
  const known = new Set([
    "manifest.json", "requests.jsonl", "nodes.jsonl", "control.jsonl",
    "sent-requests.jsonl", "summary.json", "config.json"
  ]);
  for (const entry of paths) {
    const parts = entry.path.split("/");
    const filename = parts.pop();
    if (filename === "compose.json") {
      setup.push(entry);
      continue;
    }
    if (/^node-[^.]+-cpu-(start|end)\.json$/.test(filename) || /^cpu-(before|after)\.json$/.test(filename)) {
      cpuSnapshots.push(entry);
      continue;
    }
    if (!known.has(filename)) continue;
    const directory = parts.join("/");
    if (!groups.has(directory)) groups.set(directory, {});
    groups.get(directory)[filename] = entry;
  }
  return { groups, setup, cpuSnapshots };
}

async function readCpu(nodes, setup, snapshots, warnings) {
  const values = new Map(nodes.map(node => [node.id, new Set()]));
  for (const entry of setup) {
    const compose = await jsonFile(entry, warnings);
    for (const [name, service] of Object.entries(compose?.services || {})) {
      if (!name.startsWith("node-") || !numeric(service?.cpus)) continue;
      if (!values.has(name)) values.set(name, new Set());
      values.get(name).add(Number(service.cpus));
    }
  }
  for (const entry of snapshots) {
    const snapshot = await jsonFile(entry, warnings);
    const match = entry.path.split("/").at(-1).match(/^node-(.+)-cpu-(?:start|end)\.json$/);
    const nodeId = match ? `node-${match[1]}` : nodes.length === 1 ? nodes[0].id : null;
    if (nodeId && numeric(snapshot?.nano_cpus / 1e9)) {
      if (!values.has(nodeId)) values.set(nodeId, new Set());
      values.get(nodeId).add(snapshot.nano_cpus / 1e9);
    }
  }
  for (const node of nodes) {
    node.cpu = [...(values.get(node.id) || [])].sort((a, b) => a - b).map(formatValue).join("/") || null;
    const threads = distinct(node.sessions.map(session => session.manifest?.resolved_config?.faiss_threads));
    node.faissThreads = threads.map(formatValue).join("/") || null;
  }
}

async function loadRun(entries) {
  const warnings = [];
  const { groups, setup, cpuSnapshots } = processFiles(entries);
  const processes = [], proxy = [], transitions = [], clients = [];
  const nodes = new Map();
  let hasProxy = false;
  const getNode = id => {
    if (!nodes.has(id)) nodes.set(id, { id, requests: [], sessions: [] });
    return nodes.get(id);
  };

  for (const [directory, group] of [...groups].sort(([a], [b]) => byLabel(a, b))) {
    const name = directory.split("/").pop() || "Dropped files";
    const read = (filename, lines = true) => group[filename]
      ? (lines ? jsonLinesFile(group[filename], warnings) : jsonFile(group[filename], warnings))
      : Promise.resolve(lines ? [] : null);
    const manifest = await read("manifest.json", false);
    const summary = await read("summary.json", false);
    if (group["sent-requests.jsonl"] || summary) {
      const rows = await read("sent-requests.jsonl");
      if (rows.length || numeric(summary?.sent_searches)) clients.push({ name, rows, summary });
    }
    if (manifest?.proxy_run_id || group["nodes.jsonl"]) {
      const [rows, events] = await Promise.all([read("requests.jsonl"), read("nodes.jsonl")]);
      for (const row of timelineRows(rows, row => timeMs(row.received_at_utc), name + "/requests.jsonl", warnings)) {
        proxy.push({ ...row, finish: numeric(row.total_ms) ? row.time + row.total_ms : null });
      }
      for (const row of timelineRows(events, row => timeMs(row.changed_at_utc), name + "/nodes.jsonl", warnings)) {
        transitions.push(row);
      }
      for (const node of manifest?.resolved_config?.nodes || []) getNode(node.id);
      if (group["requests.jsonl"]) hasProxy = true;
      else warnings.push(`${name}: proxy request log is missing.`);
      processes.push({ name, manifest, role: "proxy" });
    } else if (manifest?.service_run_id && number(timeMs(manifest.started_at_utc))) {
      const [rows, decisions] = await Promise.all([read("requests.jsonl"), read("control.jsonl")]);
      const start = timeMs(manifest.started_at_utc);
      const at = ns => numeric(ns) ? start + ns / 1e6 : NaN;
      const requests = timelineRows(rows, row => at(row.received_ns), name + "/requests.jsonl", warnings)
        .map(row => ({ ...row, finish: at(row.terminal_ns), enqueue: at(row.enqueued_ns) }));
      const control = timelineRows(decisions, row => at(row.decision_ns), name + "/control.jsonl", warnings);
      const end = timeMs(manifest.ended_at_utc);
      const observedEnd = Math.max(start, control.at(-1)?.time ?? start,
        maximum(requests.map(row => number(row.finish) ? row.finish : row.time)));
      const node = getNode(manifest.node_id || manifest.resolved_config?.node_id || name);
      node.requests.push(...requests);
      node.sessions.push({ start, end: number(end) ? Math.max(end, observedEnd) : observedEnd, control, manifest });
      if (!group["requests.jsonl"]) warnings.push(`${name}: node request log is missing.`);
      if (!group["control.jsonl"] && manifest.resolved_config?.mode === "adaptive") {
        warnings.push(`${name}: adaptive controller log is missing.`);
      }
      processes.push({ name, manifest, role: "node" });
    } else if (group["requests.jsonl"] || group["control.jsonl"]) {
      warnings.push(`${name}: a readable manifest with a start time is required.`);
    }
  }

  if (!processes.length) {
    throw new Error("No run logs found. Drop a run folder, or select several files from one process.");
  }

  proxy.sort((a, b) => a.time - b.time);
  transitions.sort((a, b) => a.time - b.time);
  for (const row of proxy) if (row.node_id) getNode(row.node_id);
  for (const row of transitions) if (row.node_id) getNode(row.node_id);
  const peers = [...nodes.values()].sort((a, b) => byLabel(a.id, b.id));
  peers.forEach((node, index) => {
    node.requests.sort((a, b) => a.time - b.time);
    node.sessions.sort((a, b) => a.start - b.start);
    node.style = { label: node.id, color: nodeColors[index % nodeColors.length], dash: dashes[index % dashes.length] };
  });
  await readCpu(peers, setup, cpuSnapshots, warnings);

  const requestsById = new Map();
  for (const row of proxy) {
    if (!row.request_id) continue;
    if (!requestsById.has(row.request_id)) requestsById.set(row.request_id, []);
    requestsById.get(row.request_id).push(row);
  }
  const client = [];
  let clientRows = 0;
  let unmatched = 0;
  for (const batch of clients) {
    for (const row of batch.rows) {
      clientRows++;
      const runId = batch.summary?.proxy_run_id;
      const matches = (requestsById.get(row.request_id) || []).filter(match => !runId || match.proxy_run_id === runId);
      if (matches.length === 1) {
        client.push({ ...row, time: matches[0].time, node_id: row.node_id ?? matches[0].node_id });
      }
      else unmatched++;
    }
  }
  if (unmatched) {
    warnings.push(`${formatNumber.format(unmatched)} of ${formatNumber.format(clientRows)} client rows could not be matched to a proxy request.`);
  }

  const measured = clients.flatMap(batch => {
    if (/(warmup|warm-up)/i.test(batch.name)) return [];
    const started = timeMs(batch.summary?.started_at_utc);
    const ended = timeMs(batch.summary?.finished_at_utc);
    return number(started) && number(ended) ? [{ started, ended }] : [];
  });
  const nodeRequests = peers.flatMap(node => node.requests);
  const traffic = proxy.concat(nodeRequests);
  const trafficStart = proxy[0]?.time ?? minimum(nodeRequests.map(row => row.time));
  const trafficEnd = maximum(traffic.map(row => number(row.finish) ? row.finish : row.time));
  if (!number(trafficStart) || !number(trafficEnd)) {
    throw new Error("The selected logs contain no readable request timestamps.");
  }
  const unfinished = processes.filter(({ manifest }) => manifest?.observation_complete !== true);
  if (unfinished.length) {
    warnings.push(`${unfinished.length} of ${processes.length} process logs lack a finalized, complete manifest.`);
  }
  let rangeStart = trafficStart;
  let rangeEnd = trafficEnd;
  if (measured.length) {
    const measuredStart = Math.max(trafficStart, minimum(measured.map(item => item.started)));
    const measuredEnd = Math.min(trafficEnd, maximum(measured.map(item => item.ended)));
    if (measuredEnd - measuredStart >= 1000) {
      rangeStart = measuredStart;
      rangeEnd = measuredEnd;
    }
  }
  const range = [rangeStart, Math.max(rangeStart + 1000, rangeEnd)];
  const firstParts = entries.map(entry => entry.path.split("/")[0]);
  const folder = unique(firstParts).length === 1 ? firstParts[0] : "Dropped files";
  return {
    folder, warnings, processes, peers, proxy, nodeRequests, transitions,
    client, clientRows, clients, hasProxy, range
  };
}

function renderFacts(run) {
  const manifests = run.peers.flatMap(node => node.sessions.map(session => session.manifest));
  const measured = run.clients
    .filter(client => !/(warmup|warm-up)/i.test(client.name))
    .map(client => client.summary)
    .filter(Boolean);
  const summary = measured
    .sort((a, b) => (b.sent_searches || 0) - (a.sent_searches || 0))[0];
  const datasets = distinct([
    summary?.dataset,
    ...manifests.map(manifest => detectDataset(manifest))
  ].map(displayDataset));
  const modes = distinct(manifests.map(manifest => manifest.resolved_config?.mode));
  const algorithms = distinct(manifests.map(manifest => manifest.resolved_config?.controller?.algorithm));
  const initialProbes = distinct(manifests.map(manifest => manifest.resolved_config?.initial_nprobe));
  const measuredPolicies = distinct(measured.map(item => item.policy).filter(Boolean));
  const configuredPolicies = distinct(run.processes.filter(process => process.role === "proxy")
    .map(process => process.manifest?.resolved_config?.policy).filter(Boolean));
  const policies = (measuredPolicies.length ? measuredPolicies : configuredPolicies).sort((a, b) => {
    const order = ["round_robin", "p2c_inflight", "health_p2c", "health_p2c_tolerant"];
    return order.indexOf(a) - order.indexOf(b) || a.localeCompare(b);
  });
  const threads = distinct(run.peers.flatMap(node => node.faissThreads ? [node.faissThreads] : []));
  const cpus = run.peers.map(node => node.cpu);
  const sameCpu = cpus.length && cpus.every(Boolean) && distinct(cpus).length === 1;
  const nodeSummary = run.peers.length
    ? [
        `${run.peers.length} ${run.peers.length === 1 ? "node" : "nodes"}`,
        run.peers.every(node => !node.cpu)
          ? "CPU quota not recorded"
          : sameCpu
            ? `${cpus[0]} CPU each`
            : run.peers.map(node => `${node.id} ${node.cpu || "?"} CPU`).join(" · "),
        threads.length ? `FAISS ${threads.join("/")} thread${threads.length === 1 && threads[0] === "1" ? "" : "s"}` : null
      ].filter(Boolean).join(" · ")
    : "Not recorded";
  let search = "Not recorded";
  if (modes.length) {
    if (modes.length === 1 && modes[0] === "fixed") {
      search = `fixed · nprobe ${initialProbes.join("/") || "?"}`;
    } else {
      search = `${algorithms.join("/") || modes.join("/")} adaptive · start ${initialProbes.join("/") || "?"}`;
    }
  }
  const schedules = distinct(measured.map(item => scheduleLabel(item.schedule)).filter(Boolean));
  const sentCounts = distinct(measured.map(item => item.sent_searches).filter(numeric));
  const workload = measured.length
    ? [
        measured.length > 1 ? `${measured.length} measured runs` : null,
        schedules.join(" / "),
        sentCounts.length === 1
          ? `${formatNumber.format(sentCounts[0])} requests${measured.length > 1 ? " each" : ""}`
          : null
      ].filter(Boolean).join(" · ")
    : "Not recorded";
  const facts = [
    ["Dataset", datasets.join(" / ") || "Not recorded"],
    ["Search", search],
    ["Routing", policies.map(policyName).join(" / ") || "Not recorded"],
    ["Nodes", nodeSummary],
    ["Workload", workload]
  ];
  $("facts").replaceChildren(...facts.map(([label, value]) => {
    const item = element("div", "fact");
    item.append(element("dt", "", label), element("dd", "", value));
    return item;
  }));
  const started = run.range[0];
  $("run-meta").textContent = `${run.folder} · ${new Date(started).toISOString().replace("T", " ").slice(0, 19)} UTC`;
  if (run.warnings.length) {
    $("notices-summary").textContent = `${run.warnings.length} log ${run.warnings.length === 1 ? "notice" : "notices"}`;
    $("notices-list").replaceChildren(...run.warnings.map(message => element("li", "", message)));
    $("notices").hidden = false;
  } else {
    $("notices").hidden = true;
  }
}

let run;
let viewStart;
let viewEnd;
let bucketWidth;
let binCount;
let cursorTime;
let drag;
let chartViews = [];
let nodeLatencyPercentile = 90;
let faissLatencyPercentile = 90;
const resizeObserver = new ResizeObserver(entries => {
  for (const { target } of entries) {
    const view = chartViews.find(item => item.canvas === target);
    if (view) drawChart(view);
  }
});

const bucketSeconds = index => {
  const start = viewStart + index * bucketWidth;
  const end = Math.min(viewEnd, start + bucketWidth);
  return Math.max(0.001, (end - start) / 1000);
};
const elapsed = time => (time - run.range[0]) / 1000;
const inWindow = time => number(time) && time >= viewStart && time <= viewEnd;
const bucketIndex = time => Math.min(binCount - 1, Math.max(0, Math.floor((time - viewStart) / bucketWidth)));

function bucketize(style, rows, getTime, getValue, aggregate, asRate = false) {
  const buckets = Array.from({ length: binCount }, () => []);
  for (const row of rows) {
    const time = getTime(row);
    const value = getValue(row);
    if (inWindow(time) && number(value)) buckets[bucketIndex(time)].push(value);
  }
  return {
    ...style,
    values: buckets.map((samples, index) => {
      const value = aggregate(samples);
      return value === null ? null : asRate ? value / bucketSeconds(index) : value;
    }),
    counts: buckets.map(samples => samples.length)
  };
}

const count = samples => samples.length;
const p50 = samples => quantile(samples, 50);
const p90 = samples => quantile(samples, 90);
const p95 = samples => quantile(samples, 95);
const mean = samples => samples.length ? samples.reduce((sum, value) => sum + value, 0) / samples.length : null;
const last = samples => samples.length ? samples.at(-1) : null;
const one = () => 1;
const mode = samples => {
  const counts = new Map();
  let best = null, bestCount = 0;
  for (const value of samples) {
    const next = (counts.get(value) || 0) + 1;
    counts.set(value, next);
    if (next > bestCount || (next === bestCount && (best === null || value < best))) {
      best = value;
      bestCount = next;
    }
  }
  return best;
};

function requestRateChart() {
  const source = run.hasProxy ? run.proxy : run.nodeRequests;
  const success = run.hasProxy ? statusOK : nodeOK;
  const arrivalRows = source;
  const successRows = source.filter(success);
  const failureRows = source.filter(row => !success(row));
  const series = [
    bucketize({ label: "Arrival", color: "#185bbb", dash: [6, 3] },
      arrivalRows, row => row.time, one, count, true),
    bucketize({ label: "Success", color: "#077d65", dash: [] },
      successRows, row => number(row.finish) ? row.finish : row.time, one, count, true)
  ];
  if (failureRows.length) {
    series.push(bucketize({ label: "Failed", color: "#ac3e20", dash: [2, 3] },
      failureRows, row => number(row.finish) ? row.finish : row.time, one, count, true));
  }
  return {
    title: run.hasProxy ? "Request rate" : "Node completion rate",
    unit: "req/s",
    kind: "line",
    hideTitle: true,
    series
  };
}

function latencyChart() {
  const client = run.client.filter(row => statusOK(row) && numeric(row.elapsed_ms));
  let rows = client, field = "elapsed_ms", source = "Client end-to-end";
  if (!rows.length && run.hasProxy) {
    rows = run.proxy.filter(row => statusOK(row) && numeric(row.total_ms));
    field = "total_ms";
    source = "Proxy";
  }
  if (!rows.length) {
    rows = run.nodeRequests.filter(row => nodeOK(row) && numeric(row.service_ms));
    field = "service_ms";
    source = "Node service";
  }
  if (!rows.length) return null;
  return {
    title: "P95 latency",
    unit: "ms",
    kind: "line",
    subtitle: source,
    series: [bucketize({ label: null, color: "#185bbb", dash: [] },
      rows, row => row.time, row => row[field], p95)]
  };
}

function trafficChart() {
  if (run.hasProxy) {
    const series = run.peers.map(node => bucketize(node.style, run.proxy.filter(row => row.node_id === node.id),
      row => row.time, one, count, true));
    const unassigned = run.proxy.filter(row => !row.node_id);
    if (unassigned.length) {
      series.push(bucketize({ label: "Unassigned", color: "#778493", dash: [] },
        unassigned, row => row.time, one, count, true));
    }
    return { title: "Traffic by node", unit: "req/s", kind: "stack", series };
  }
  const series = run.peers.map(node => bucketize(node.style, node.requests,
    row => row.time, one, count, true));
  return { title: "Traffic by node", unit: "req/s", kind: "stack", series };
}

function recallLowerBound(series) {
  const values = series.flatMap(item => item.values || []).filter(number);
  if (!values.length) return 0.99;
  const minimum = Math.min(...values);
  return Math.max(0, Math.floor((minimum - 0.01) * 100) / 100);
}

function recallChart() {
  const rows = run.client.filter(row => numeric(row.recall_at_10));
  if (!rows.length) return null;
  const series = [bucketize(
    { label: "Recall@10", color: "#7d4bb3", dash: [] },
    rows, row => row.time, row => row.recall_at_10, mean
  )];
  return {
    title: "Recall@10 over time",
    subtitle: "Mean over successful requests",
    unit: "ratio",
    kind: "line",
    yMin: recallLowerBound(series),
    yMax: 1,
    series
  };
}

function nodeRecallChart() {
  const series = run.peers.flatMap(node => {
    const rows = run.client.filter(row => row.node_id === node.id && numeric(row.recall_at_10));
    return rows.length
      ? [bucketize(node.style, rows, row => row.time, row => row.recall_at_10, mean)]
      : [];
  });
  if (!series.length) return null;
  return {
    title: "Per-node Recall@10",
    subtitle: "Mean over successful requests",
    unit: "ratio",
    kind: "line",
    yMin: recallLowerBound(series),
    yMax: 1,
    series
  };
}

function queueChart() {
  const series = run.peers.flatMap(node => {
    const rows = node.requests.filter(row => numeric(row.queue_depth_after_enqueue));
    return rows.length
      ? [bucketize(node.style, rows, row => row.enqueue, row => row.queue_depth_after_enqueue, p95)]
      : [];
  });
  return series.length ? { title: "P95 queue depth", unit: "requests", kind: "line", series } : null;
}

function nodeLatencyChart(percentile) {
  const aggregate = percentile === 50 ? p50 : p90;
  const series = run.peers.flatMap(node => {
    const rows = node.requests.filter(row => nodeOK(row) && numeric(row.service_ms));
    return rows.length
      ? [bucketize(node.style, rows, row => row.finish, row => row.service_ms, aggregate)]
      : [];
  });
  return series.length
    ? {
        title: "Node latency",
        subtitle: "Queue + search time, by completion",
        unit: "ms",
        kind: "line",
        series,
        control: {
          label: "Node latency percentile",
          value: percentile,
          options: [90, 50],
          onChange: value => {
            nodeLatencyPercentile = value;
            renderCharts();
          }
        }
      }
    : null;
}

function faissLatencyChart(percentile) {
  const aggregate = percentile === 50 ? p50 : p90;
  const series = run.peers.flatMap(node => {
    const rows = node.requests.filter(row => nodeOK(row) && numeric(row.search_ms));
    return rows.length
      ? [bucketize(node.style, rows, row => row.finish, row => row.search_ms, aggregate)]
      : [];
  });
  return series.length
    ? {
        title: "FAISS search latency",
        subtitle: "Per-node search execution time",
        unit: "ms",
        kind: "line",
        series,
        control: {
          label: "FAISS search latency percentile",
          value: percentile,
          options: [90, 50],
          onChange: value => {
            faissLatencyPercentile = value;
            renderCharts();
          }
        }
      }
    : null;
}

function probeChart() {
  const used = run.peers.flatMap(node => node.requests
    .filter(row => numeric(row.nprobe_used))
    .map(row => row.nprobe_used));
  if (!used.length) return null;
  const adaptive = run.peers.some(node => node.sessions.some(session =>
    session.manifest?.resolved_config?.mode !== "fixed" ||
    session.control.some(row => numeric(row.new_nprobe)))) || unique(used).length > 1;
  if (!adaptive) return null;
  const series = run.peers.flatMap(node => {
    const rows = node.requests.filter(row => nodeOK(row) && numeric(row.nprobe_used));
    return rows.length
      ? [bucketize(node.style, rows, row => row.finish, row => row.nprobe_used, mode)]
      : [];
  });
  return series.length
    ? {
        title: "nprobe used",
        subtitle: "Most common actual probe per second",
        unit: "nprobe",
        kind: "step",
        series
      }
    : null;
}

function healthChart() {
  const controlled = run.peers.flatMap(node => {
    const rows = node.sessions.flatMap(session => session.control)
      .filter(row => numeric(row.health_score));
    return rows.length
      ? [bucketize(node.style, rows, row => row.time, row => row.health_score, last)]
      : [];
  });
  if (controlled.length) {
    return {
      title: "Controller health",
      subtitle: "Per-node controller score",
      unit: "score",
      kind: "line",
      ceiling: 100,
      series: controlled
    };
  }
  if (run.proxy.some(row => row.view?.some(view => numeric(view.health)))) {
    const series = run.peers.map(node => bucketize(node.style, run.proxy,
      row => row.time, row => row.view?.find(view => view.node_id === node.id)?.health, last));
    return {
      title: "Health seen by proxy",
      subtitle: "Per-node score in routing snapshots",
      unit: "score",
      kind: "line",
      ceiling: 100,
      series
    };
  }
  return null;
}

function niceStep(target) {
  const power = 10 ** Math.floor(Math.log10(Math.max(target, 1e-6)));
  const ratio = target / power;
  return power * (ratio <= 1 ? 1 : ratio <= 2 ? 2 : ratio <= 5 ? 5 : 10);
}

function chartCeiling(chart) {
  let max = 0;
  const total = Array.from({ length: binCount }, () => 0);
  for (const series of chart.series) {
    for (let index = 0; index < binCount; index++) {
      const value = series.values?.[index];
      if (!number(value)) continue;
      if (chart.kind === "stack") total[index] += value;
      else max = Math.max(max, value);
    }
  }
  if (chart.kind === "stack") max = maximum(total);
  if (chart.ceiling) return { ceiling: chart.ceiling, step: chart.ceiling / 4 };
  const step = chart.unit === "nprobe" ? Math.max(1, Math.round(max / 4)) : niceStep(max / 4 || 1);
  return { ceiling: Math.max(step, Math.ceil(max / step) * step), step };
}

function chartRange(chart) {
  if (number(chart.yMin) && number(chart.yMax) && chart.yMax > chart.yMin) {
    return {
      min: chart.yMin,
      max: chart.yMax,
      step: niceStep((chart.yMax - chart.yMin) / 4)
    };
  }
  const { ceiling, step } = chartCeiling(chart);
  return { min: 0, max: ceiling, step };
}

function axisTicks(chart) {
  if (chart.unit === "nprobe") {
    const values = unique(chart.series.flatMap(series => series.values || []).filter(number)).sort((a, b) => a - b);
    if (values.length && values.length <= 6) return values;
  }
  const { min, max, step } = chartRange(chart);
  if (number(chart.yMin)) {
    const start = Math.ceil((min - 1e-12) / step) * step;
    const ticks = [];
    for (let value = start; value <= max + step * 1e-6; value += step) ticks.push(value);
    if (!ticks.some(value => Math.abs(value - max) < 1e-9)) ticks.push(max);
    return ticks;
  }
  return Array.from({ length: Math.round(max / step) + 1 }, (_, index) => index * step);
}

function drawChart(view) {
  const { canvas, chart } = view;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);

  const area = view.area = {
    left: chart.unit === "ratio" ? 72 : 60,
    right: width - 14,
    top: 10,
    bottom: height - 34
  };
  const plotWidth = area.right - area.left;
  const plotHeight = area.bottom - area.top;
  const ticks = axisTicks(chart);
  const range = chartRange(chart);
  const hasValues = chart.series.some(series => series.values?.some(number));
  const x = time => area.left + (time - viewStart) / (viewEnd - viewStart) * plotWidth;
  const y = value => area.bottom - (value - range.min) / (range.max - range.min) * plotHeight;
  const line = (ax, ay, bx, by) => {
    ctx.beginPath();
    ctx.moveTo(ax, ay);
    ctx.lineTo(bx, by);
    ctx.stroke();
  };

  ctx.font = "14px ui-monospace, monospace";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  ctx.strokeStyle = "#e3e9f0";
  ctx.fillStyle = "#5c6b7e";
  for (const value of ticks) {
    const row = y(value);
    line(area.left, row, area.right, row);
    const label = chart.unit === "ratio"
      ? `${(value * 100).toFixed(2)}%`
      : formatValue(Number(value.toPrecision(8)));
    ctx.fillText(label, area.left - 7, row);
  }

  const first = elapsed(viewStart);
  const lastSecond = elapsed(viewEnd);
  const tickSize = niceStep((lastSecond - first) / Math.max(3, Math.floor(plotWidth / 82)));
  ctx.textAlign = "center";
  for (let value = Math.ceil(first / tickSize) * tickSize; value <= lastSecond; value += tickSize) {
    const column = x(run.range[0] + value * 1000);
    line(column, area.top, column, area.bottom);
    const label = `${formatSeconds(value)} s`;
    const half = ctx.measureText(label).width / 2;
    ctx.fillText(label, Math.max(half, Math.min(width - half, column)), area.bottom + 17);
  }

  ctx.save();
  ctx.beginPath();
  ctx.rect(area.left, area.top - 2, plotWidth, plotHeight + 4);
  ctx.clip();
  if (chart.kind === "stack") {
    const soFar = Array.from({ length: binCount }, () => 0);
    for (const series of chart.series) {
      ctx.fillStyle = series.color;
      series.values.forEach((value, index) => {
        if (!number(value) || !value) return;
        const left = x(viewStart + index * bucketWidth);
        const right = Math.min(area.right, x(viewStart + (index + 1) * bucketWidth));
        const bottom = y(soFar[index]);
        soFar[index] += value;
        const top = y(soFar[index]);
        const gap = right - left > 4 ? 1 : 0;
        ctx.fillRect(left + gap, top, Math.max(0, right - left - gap * 2), bottom - top);
      });
    }
  } else {
    for (const series of chart.series) {
      ctx.strokeStyle = series.color;
      ctx.lineWidth = 2.5;
      ctx.setLineDash(series.dash || []);
      ctx.beginPath();
      let previous = null;
      series.values.forEach((value, index) => {
        if (!number(value)) {
          previous = null;
          return;
        }
        const left = x(viewStart + index * bucketWidth);
        const right = Math.min(area.right, x(viewStart + (index + 1) * bucketWidth));
        const row = y(value);
        const column = (left + right) / 2;
        if (previous === null) ctx.moveTo(column, row);
        else if (chart.kind === "step") {
          ctx.lineTo(column, y(previous));
          ctx.lineTo(column, row);
        } else {
          ctx.lineTo(column, row);
        }
        previous = value;
      });
      ctx.stroke();
    }
  }
  ctx.restore();
  if (!hasValues) {
    ctx.textAlign = "center";
    ctx.font = "16px system-ui, sans-serif";
    ctx.fillStyle = "#637589";
    ctx.fillText("No samples in this window", (area.left + area.right) / 2, (area.top + area.bottom) / 2);
  }
  updateCursor(view);
}

function valueAt(series, time) {
  const index = bucketIndex(time);
  return { value: series.values[index], count: series.counts?.[index] };
}

function readoutValue(chart, series, time) {
  const { value, count } = valueAt(series, time);
  if (!number(value)) return element("span", "", `${series.label ? series.label + " " : ""}—`);
  let rendered;
  if (chart.unit === "ms") rendered = `${formatValue(value)} ms`;
  else if (chart.unit === "req/s") rendered = `${formatValue(value)} req/s`;
  else if (chart.unit === "requests") rendered = `${formatValue(value)} requests`;
  else if (chart.unit === "score") rendered = formatValue(value);
  else if (chart.unit === "ratio") rendered = `${(value * 100).toFixed(2)}%`;
  else rendered = formatValue(value);
  const suffix = count && chart.kind === "line" && ["ms", "requests", "score", "ratio"].includes(chart.unit)
    ? ` (n=${formatNumber.format(count)})`
    : "";
  return element("span", "", `${series.label ? series.label + " " : ""}${rendered}${suffix}`);
}

function renderReadout(view) {
  const { chart, readout, area } = view;
  if (!number(cursorTime) || !inWindow(cursorTime)) {
    readout.replaceChildren(element("span", "", "Hover to inspect this interval."));
    if (area) {
      view.cursor.hidden = true;
      view.brush.hidden = true;
    }
    return;
  }
  const start = viewStart + bucketIndex(cursorTime) * bucketWidth;
  const end = Math.min(viewEnd, start + bucketWidth);
  const time = element("b", "", `${formatSeconds(elapsed(start))}–${formatSeconds(elapsed(end))} s`);
  const values = chart.series.map(series => readoutValue(chart, series, cursorTime));
  readout.replaceChildren(time, ...values);
}

function updateCursor(view) {
  if (!view.area) return;
  const { left, right } = view.area;
  const x = time => left + (time - viewStart) * (right - left) / (viewEnd - viewStart);
  view.cursor.hidden = !inWindow(cursorTime);
  if (!view.cursor.hidden) view.cursor.style.left = x(cursorTime) + "px";
  view.brush.hidden = !drag || Math.abs(drag.time - drag.start) < 1;
  if (!view.brush.hidden) {
    view.brush.style.left = x(Math.min(drag.time, drag.start)) + "px";
    view.brush.style.width = Math.abs(x(drag.time) - x(drag.start)) + "px";
  }
  renderReadout(view);
}

function updateCursors() {
  for (const view of chartViews) updateCursor(view);
}

function addChart(container, chart) {
  const figure = element("figure");
  figure.style.margin = "0";
  const heading = element("div", "chart-heading");
  if (!chart.hideTitle) heading.append(element("h3", "", chart.title));
  if (chart.subtitle) heading.append(element("p", "chart-subtitle", chart.subtitle));
  if (!chart.hideTitle || chart.subtitle || chart.control) {
    const head = element("div", "chart-head");
    head.append(heading);
    if (chart.control) {
      const select = element("select");
      select.setAttribute("aria-label", chart.control.label);
      for (const value of chart.control.options) {
        const option = element("option", "", `P${value}`);
        option.value = String(value);
        option.selected = value === chart.control.value;
        select.append(option);
      }
      select.addEventListener("change", () => chart.control.onChange(Number(select.value)));
      head.append(select);
    }
    figure.append(head);
  }
  const legend = element("div", "legend");
  for (const series of chart.series) {
    if (!series.label) continue;
    const item = element("span");
    const key = element("i", "key");
    key.setAttribute("aria-hidden", "true");
    key.style.setProperty("--series", series.color);
    if (series.dash?.length) key.classList.add(series.dash[0] === 2 ? "dot" : "dash");
    item.append(key, document.createTextNode(series.label));
    legend.append(item);
  }
  const plot = element("div", "plot");
  const canvas = element("canvas");
  canvas.tabIndex = 0;
  canvas.setAttribute("aria-label", `${chart.title}, ${chart.unit}. Use the arrow keys to inspect values across time.`);
  const cursor = element("div", "cursor");
  const brush = element("div", "brush");
  const readout = element("figcaption", "readout");
  readout.style.setProperty("--readout-lines", chart.readoutLines || Math.max(1, Math.ceil((chart.series.length + 1) / 3)));
  plot.append(canvas, cursor, brush);
  figure.append(legend, plot, readout);
  container.replaceChildren(figure);

  const view = { chart, canvas, cursor, brush, readout, area: null };
  chartViews.push(view);
  drawChart(view);
  resizeObserver.observe(canvas);

  const position = event => {
    const { left, right } = view.area;
    const clientX = event.clientX - canvas.getBoundingClientRect().left;
    return {
      x: clientX,
      time: viewStart + (viewEnd - viewStart) * Math.max(0, Math.min(1, (clientX - left) / (right - left)))
    };
  };
  canvas.addEventListener("pointermove", event => {
    const { x, time } = position(event);
    if (drag?.canvas === canvas) drag.time = time;
    if (drag || !pin) cursorTime = drag || (x >= view.area.left && x <= view.area.right) ? time : undefined;
    updateCursors();
  });
  canvas.addEventListener("pointerdown", event => {
    if (event.button !== 0 || event.pointerType === "touch") return;
    const { x, time } = position(event);
    if (x < view.area.left || x > view.area.right) return;
    canvas.setPointerCapture(event.pointerId);
    drag = { canvas, x, start: time, time };
  });
  canvas.addEventListener("pointerup", event => {
    const { x, time } = position(event);
    const selection = drag;
    drag = null;
    if (selection?.canvas === canvas && Math.abs(x - selection.x) > 8 && Math.abs(time - selection.start) >= 500) {
      setWindow(Math.min(time, selection.start), Math.max(time, selection.start));
    } else {
      pin = !pin;
      cursorTime = time;
      updateCursors();
    }
  });
  canvas.addEventListener("pointercancel", () => {
    drag = null;
    updateCursors();
  });
  canvas.addEventListener("pointerleave", () => {
    if (!pin && !drag) {
      cursorTime = undefined;
      updateCursors();
    }
  });
  canvas.addEventListener("keydown", event => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const direction = event.key === "ArrowRight" ? 1 : -1;
    const current = inWindow(cursorTime) ? cursorTime : viewStart;
    cursorTime = Math.max(viewStart, Math.min(viewEnd, current + direction * bucketWidth));
    pin = true;
    updateCursors();
  });
  canvas.addEventListener("dblclick", resetWindow);
}

let pin = false;

function setWindow(start, end) {
  if (end - start < 500) return;
  viewStart = start;
  viewEnd = end;
  cursorTime = undefined;
  pin = false;
  renderCharts();
}

function resetWindow() {
  viewStart = run.range[0];
  viewEnd = run.range[1];
  cursorTime = undefined;
  pin = false;
  renderCharts();
}

function renderCharts() {
  resizeObserver.disconnect();
  chartViews = [];
  const span = viewEnd - viewStart;
  bucketWidth = Math.max(1000, Math.ceil(span / 900 / 1000) * 1000);
  binCount = Math.max(1, Math.ceil(span / bucketWidth));
  $("window-label").textContent =
    `${formatSeconds(elapsed(viewStart))}–${formatSeconds(elapsed(viewEnd))} s · ${duration(bucketWidth)} buckets`;
  $("reset-view").hidden = viewStart === run.range[0] && viewEnd === run.range[1];

  addChart($("rate-chart"), requestRateChart());
  const latency = latencyChart();
  const traffic = trafficChart();
  const recall = recallChart();
  const nodeRecall = nodeRecallChart();
  const nodeLatency = nodeLatencyChart(nodeLatencyPercentile);
  const faissLatency = faissLatencyChart(faissLatencyPercentile);
  const queue = queueChart();
  const probe = probeChart();
  const health = healthChart();
  for (const [id, chart] of [
    ["latency-chart", latency],
    ["traffic-chart", traffic],
    ["recall-chart", recall],
    ["node-recall-chart", nodeRecall],
    ["node-latency-chart", nodeLatency],
    ["faiss-chart", faissLatency],
    ["queue-chart", queue],
    ["probe-chart", probe],
    ["health-chart", health]
  ]) {
    const container = $(id);
    container.hidden = !chart;
    if (chart) addChart(container, chart);
    else container.replaceChildren();
  }
}

function configureRun(result) {
  run = result;
  nodeLatencyPercentile = 90;
  faissLatencyPercentile = 90;
  renderFacts(run);
  $("drop-zone").hidden = true;
  $("dashboard").hidden = false;
  $("load-message").hidden = true;
  viewStart = run.range[0];
  viewEnd = run.range[1];
  cursorTime = undefined;
  pin = false;
  renderCharts();
  window.scrollTo(0, 0);
}

function normalizeFileList(files) {
  return [...files]
    .filter(file => !file.name.endsWith("/.DS_Store") && file.name !== ".DS_Store")
    .map(file => ({ path: file.webkitRelativePath || file.name, file }));
}

function readDirectory(entry, prefix, files) {
  if (entry.isFile) {
    return new Promise((resolve, reject) => {
      entry.file(file => {
        if (file.name !== ".DS_Store") files.push({ path: prefix + entry.name, file });
        resolve();
      }, reject);
    });
  }
  if (!entry.isDirectory) return Promise.resolve();
  const reader = entry.createReader();
  return new Promise((resolve, reject) => {
    const readBatch = () => {
      reader.readEntries(async entries => {
        if (!entries.length) {
          resolve();
          return;
        }
        await Promise.all(entries.map(child => readDirectory(child, prefix + entry.name + "/", files)));
        readBatch();
      }, reject);
    };
    readBatch();
  });
}

async function droppedFiles(dataTransfer) {
  const roots = [];
  if (dataTransfer.items?.length) {
    for (const item of dataTransfer.items) {
      if (item.kind !== "file") continue;
      const entry = item.webkitGetAsEntry?.();
      if (entry) roots.push({ entry, prefix: "" });
    }
  }
  if (!roots.length) return normalizeFileList(dataTransfer.files);
  const files = [];
  await Promise.all(roots.map(({ entry, prefix }) => readDirectory(entry, prefix, files)));
  return files;
}

async function openFiles(entries) {
  if (!entries.length) return;
  const buttons = [$("open"), $("choose-empty")];
  buttons.forEach(button => button.disabled = true);
  const message = $("load-message");
  message.hidden = false;
  message.classList.remove("error");
  message.textContent = "Reading local logs…";
  try {
    if (entries.length === 1 && !entries[0].path.includes("/")) {
      throw new Error("A single file does not include the process manifest and logs. Drop the run folder, or drop several files from one process.");
    }
    configureRun(await loadRun(entries));
  } catch (error) {
    message.classList.add("error");
    message.textContent = `Could not open the logs. ${error.message}`;
  } finally {
    buttons.forEach(button => button.disabled = false);
  }
}

let dragDepth = 0;
const hasFiles = event => Array.from(event.dataTransfer?.types || []).includes("Files");
document.addEventListener("dragenter", event => {
  if (!hasFiles(event)) return;
  event.preventDefault();
  dragDepth++;
  document.body.classList.add("drag-over");
});
document.addEventListener("dragover", event => {
  if (!hasFiles(event)) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "copy";
});
document.addEventListener("dragleave", event => {
  if (!dragDepth) return;
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) document.body.classList.remove("drag-over");
});
document.addEventListener("drop", async event => {
  if (!hasFiles(event)) return;
  event.preventDefault();
  dragDepth = 0;
  document.body.classList.remove("drag-over");
  try {
    await openFiles(await droppedFiles(event.dataTransfer));
  } catch (error) {
    const message = $("load-message");
    message.hidden = false;
    message.classList.add("error");
    message.textContent = `Could not read the dropped files. ${error.message}`;
  }
});

$("open").addEventListener("click", () => $("folder").click());
$("choose-empty").addEventListener("click", () => $("folder").click());
$("drop-zone").addEventListener("click", event => {
  if (event.target.closest("button")) return;
  $("folder").click();
});
$("folder").addEventListener("change", event => {
  const files = normalizeFileList(event.target.files);
  event.target.value = "";
  openFiles(files);
});
$("reset-view").addEventListener("click", resetWindow);
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && run) {
    cursorTime = undefined;
    pin = false;
    updateCursors();
  }
});
