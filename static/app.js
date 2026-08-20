const state = {
  run: null,
  scan: null,
  sampleIndex: 0,
  payload: null,
};

const els = {
  serverStatus: document.querySelector("#serverStatus"),
  runStatus: document.querySelector("#runStatus"),
  datasetMetric: document.querySelector("#datasetMetric"),
  modelMetric: document.querySelector("#modelMetric"),
  f1Metric: document.querySelector("#f1Metric"),
  iouMetric: document.querySelector("#iouMetric"),
  detectionsMetric: document.querySelector("#detectionsMetric"),
  runReal: document.querySelector("#runReal"),
  exportPayload: document.querySelector("#exportPayload"),
  annotatedImage: document.querySelector("#annotatedImage"),
  sampleStrip: document.querySelector("#sampleStrip"),
  precisionValue: document.querySelector("#precisionValue"),
  recallValue: document.querySelector("#recallValue"),
  f1Value: document.querySelector("#f1Value"),
  iouValue: document.querySelector("#iouValue"),
  detectionList: document.querySelector("#detectionList"),
  map: document.querySelector("#map"),
  payloadBox: document.querySelector("#payloadBox"),
};

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`);
  }
  return response.json();
}

function severityBucket(value) {
  if (value >= 0.74) return "high";
  if (value >= 0.46) return "medium";
  return "low";
}

function fmt(value) {
  if (value === null || value === undefined) return "--";
  if (typeof value === "number") return value.toFixed(3).replace(/0+$/, "").replace(/\.$/, "");
  return value;
}

async function loadInitial() {
  const status = await api("/api/status");
  els.serverStatus.textContent = status.ok ? "server active" : "server unavailable";

  const latest = await api("/api/real/latest");
  if (latest.run) {
    state.run = latest.run;
    const scans = await api("/api/scans");
    state.scan = scans.scans.find((scan) => scan.mode === "real_model") || scans.scans[0] || null;
    await refreshPayload();
    render();
    els.runStatus.textContent = `loaded ${latest.run.run_id}`;
  } else {
    els.runStatus.textContent = "start processing";
    clearView();
  }
}

function clearView() {
  els.annotatedImage.removeAttribute("src");
  els.sampleStrip.innerHTML = "";
  els.detectionList.innerHTML = '<p class="muted">No results yet.</p>';
  els.map.innerHTML = "";
  els.payloadBox.textContent = "{}";
}

async function runRealInference() {
  els.runReal.disabled = true;
  els.runStatus.textContent = "preparing data and processing";
  const result = await api("/api/real/scan", { method: "POST", body: "{}" });
  state.run = result.run;
  state.scan = result.scan;
  state.sampleIndex = 0;
  await refreshPayload();
  render();
  els.runStatus.textContent = `ready: ${result.run.run_id}`;
  els.runReal.disabled = false;
}

async function refreshPayload() {
  if (!state.scan) {
    state.payload = null;
    els.payloadBox.textContent = "{}";
    return;
  }
  const result = await api("/api/openegiz/payload", {
    method: "POST",
    body: JSON.stringify({ scan_id: state.scan.id }),
  });
  state.payload = result;
  els.payloadBox.textContent = JSON.stringify(result, null, 2);
}

function render() {
  const run = state.run;
  if (!run) return;
  const aggregate = run.aggregate || {};
  els.datasetMetric.textContent = "CrackForest";
  els.modelMetric.textContent = "RoadScan v1";
  els.f1Metric.textContent = fmt(aggregate.mean_f1);
  els.iouMetric.textContent = fmt(aggregate.mean_iou);
  els.detectionsMetric.textContent = aggregate.detections_total ?? "--";

  renderSamples();
  renderSampleDetails();
  renderMap();
}

function renderSamples() {
  const samples = state.run.samples || [];
  els.sampleStrip.innerHTML = samples
    .map((sample, index) => {
      const active = index === state.sampleIndex ? " active" : "";
      return `<button class="sample-button${active}" data-index="${index}" type="button">Кадр ${sample.id}</button>`;
    })
    .join("");

  for (const button of els.sampleStrip.querySelectorAll("button")) {
    button.addEventListener("click", () => {
      state.sampleIndex = Number(button.dataset.index);
      render();
    });
  }
}

function renderSampleDetails() {
  const sample = state.run.samples[state.sampleIndex];
  if (!sample) return;
  els.annotatedImage.src = `${sample.annotated_url}?t=${encodeURIComponent(sample.summary.inferred_at)}`;
  els.annotatedImage.alt = `CrackForest ${sample.id}: annotated frame`;

  const metrics = sample.metrics_against_ground_truth || {};
  els.precisionValue.textContent = fmt(metrics.precision);
  els.recallValue.textContent = fmt(metrics.recall);
  els.f1Value.textContent = fmt(metrics.f1);
  els.iouValue.textContent = fmt(metrics.iou);

  const detections = sample.detections || [];
  if (!detections.length) {
    els.detectionList.innerHTML = '<p class="muted">No defect candidates were detected.</p>';
    return;
  }

  els.detectionList.innerHTML = detections
    .slice()
    .sort((a, b) => b.confidence - a.confidence)
    .map((detection) => {
      const bucket = severityBucket(detection.severity);
      return `
        <article class="detection-item ${bucket}">
          <header>
            <span>${detection.id}</span>
            <span>${Math.round(detection.confidence * 100)}%</span>
          </header>
          <p>box [${detection.bbox.join(", ")}], area ${detection.area_px} px, severity ${fmt(detection.severity)}</p>
        </article>
      `;
    })
    .join("");
}

function projectPoint(point, bounds, width, height) {
  const padding = 42;
  return {
    x: padding + ((point.lon - bounds.minLon) / (bounds.maxLon - bounds.minLon || 1)) * (width - padding * 2),
    y: height - padding - ((point.lat - bounds.minLat) / (bounds.maxLat - bounds.minLat || 1)) * (height - padding * 2),
  };
}

function renderMap() {
  const scan = state.scan;
  if (!scan) return;
  const width = 820;
  const height = 420;
  const points = [...scan.route, ...scan.defects];
  const bounds = {
    minLat: Math.min(...points.map((item) => item.lat)),
    maxLat: Math.max(...points.map((item) => item.lat)),
    minLon: Math.min(...points.map((item) => item.lon)),
    maxLon: Math.max(...points.map((item) => item.lon)),
  };
  const routePath = scan.route.map((point) => {
    const p = projectPoint(point, bounds, width, height);
    return `${p.x},${p.y}`;
  }).join(" ");
  const markers = scan.defects.slice(0, 60).map((defect) => {
    const p = projectPoint(defect, bounds, width, height);
    const bucket = severityBucket(defect.severity);
    return `<circle class="${bucket}" cx="${p.x}" cy="${p.y}" r="${bucket === "high" ? 6 : 4}"><title>${defect.label} ${Math.round(defect.confidence * 100)}%</title></circle>`;
  }).join("");

  els.map.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" role="img" aria-label="OpenEgiz layer preview">
      <defs>
        <style>
          .grid { stroke: rgba(36,111,78,.12); stroke-width:1; }
          .route-shadow { fill:none; stroke:rgba(23,32,25,.18); stroke-width:18; stroke-linecap:round; stroke-linejoin:round; }
          .route { fill:none; stroke:#fbfcf8; stroke-width:10; stroke-linecap:round; stroke-linejoin:round; }
          circle { stroke:#fbfcf8; stroke-width:2; }
          circle.high { fill:#c44732; }
          circle.medium { fill:#b37a18; }
          circle.low { fill:#246f4e; }
        </style>
      </defs>
      ${Array.from({ length: 10 }, (_, i) => `<line class="grid" x1="${i * 90}" y1="0" x2="${i * 90}" y2="${height}"></line>`).join("")}
      ${Array.from({ length: 7 }, (_, i) => `<line class="grid" x1="0" y1="${i * 70}" x2="${width}" y2="${i * 70}"></line>`).join("")}
      <polyline class="route-shadow" points="${routePath}"></polyline>
      <polyline class="route" points="${routePath}"></polyline>
      ${markers}
    </svg>
  `;
}

els.runReal.addEventListener("click", () => runRealInference().catch(showError));
els.exportPayload.addEventListener("click", () => refreshPayload().catch(showError));

function showError(error) {
  els.runStatus.textContent = `ошибка: ${error.message}`;
  els.runReal.disabled = false;
}

loadInitial().catch(showError);
