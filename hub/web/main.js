const $ = (id) => document.getElementById(id);
const status = $("status");
const armedMsg = $("armed-msg");
const measList = $("meas-list");
const preview = $("preview");
const renderMsg = $("render-msg");
const sourceBox = $("source");

async function refreshMeasurements() {
  const r = await fetch("/api/measurements");
  const j = await r.json();
  measList.innerHTML = "";
  for (const m of j.measurements) {
    const li = document.createElement("li");
    li.innerHTML = `<span class="name">${m.name}</span><span class="value">${m.value_m.toFixed(4)} m</span>`;
    measList.appendChild(li);
  }
  if (j.armed) {
    armedMsg.textContent = `ARMED: next press → ${j.armed}`;
    status.textContent = `armed: ${j.armed}`;
    status.className = "pill armed";
  } else {
    armedMsg.textContent = "";
    status.textContent = "live";
    status.className = "pill live";
  }
}

async function refreshSource() {
  const r = await fetch("/api/scad");
  const j = await r.json();
  if (document.activeElement !== sourceBox) sourceBox.value = j.source;
}

function refreshPreview() {
  renderMsg.textContent = "rendering…";
  const url = `/api/render.png?size=640&t=${Date.now()}`;
  const img = new Image();
  img.onload = () => { preview.src = url; renderMsg.textContent = ""; };
  img.onerror = () => { renderMsg.textContent = "render failed (see hub logs)"; };
  img.src = url;
}

$("arm-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const label = $("label").value.trim();
  if (!label) return;
  await fetch("/api/arm", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({label}),
  });
  await refreshMeasurements();
});

$("disarm-btn").addEventListener("click", async () => {
  await fetch("/api/arm", {method: "DELETE"});
  await refreshMeasurements();
});

$("save-source").addEventListener("click", async () => {
  await fetch("/api/scad", {
    method: "PUT",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({source: sourceBox.value}),
  });
});

function connectSSE() {
  const es = new EventSource("/events");
  es.addEventListener("hello", () => { status.textContent = "live"; status.className = "pill live"; });
  es.addEventListener("reload", () => { refreshMeasurements(); refreshSource(); refreshPreview(); });
  es.addEventListener("arm", () => { refreshMeasurements(); });
  es.onerror = () => {
    status.textContent = "disconnected";
    status.className = "pill";
    setTimeout(connectSSE, 2000);
    es.close();
  };
}

refreshMeasurements();
refreshSource();
refreshPreview();
connectSSE();
