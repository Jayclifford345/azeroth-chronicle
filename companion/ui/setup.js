"use strict";
const $ = id => document.getElementById(id);
const sections = ["client", "record", "destination", "cloud", "delivery", "finish"];
const chapters = {client: 1, record: 2, destination: 3, cloud: 3, delivery: 3, finish: 4};
let current, override, state, busy = false, polling = false, generation = 0, dockerReady = false;

async function request(path, data) {
  const options = data === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)
  };
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || "The companion could not complete this check.");
  return body;
}

function setError(message) { $("error").textContent = message; }
function setText(id, value) { if ($(id).textContent !== value) $(id).textContent = value; }
function cloudData() { return Object.fromEntries(new FormData($("cloud-form"))); }

async function checkDocker() {
  dockerReady = false;
  $("send").disabled = true;
  setText("docker-state", "Checking Docker Desktop…");
  try {
    await request("/setup/check-docker", {});
    dockerReady = true;
    setText("docker-state", "Docker and Compose are ready.");
  } catch (err) { setText("docker-state", err.message); }
  $("send").disabled = busy || !dockerReady;
}

function render(s) {
  state = s;
  if (!s.installed || !s.receipt) {
    if (override !== "client") override = null;
  }
  const step = override || s.step;
  const changed = current !== step;
  current = step;
  sections.forEach(id => { $(id).hidden = id !== step; });
  const chapter = chapters[step];
  setText("progress", "Setup · " + chapter + " of 4");
  [...$("steps").children].forEach((li, i) => {
    if (i + 1 === chapter) li.setAttribute("aria-current", "step");
    else li.removeAttribute("aria-current");
    li.classList.toggle("done", i + 1 < chapter);
  });
  if (changed) {
    $(step).querySelector("h2").focus({preventScroll: true});
    setText("notice", "");
    if (step === "client") $("path").value = s.client;
    if (step === "cloud") {
      for (const name of ["stack_url", "otlp_url", "otlp_user"]) {
        $("cloud-form").elements[name].value = s.cloud[name] || "";
      }
      $("cloud-form").elements.otlp_token.placeholder = s.cloud.otlp_token_set ? "Use saved token" : "";
      $("cloud-form").elements.otlp_token.required = !s.cloud.otlp_token_set;
      setText("test-result", "");
      checkDocker();
    }
  }
  $("existing-cloud").hidden = !s.cloud.otlp_token_set;
  const same = $("path").value === s.client;
  setText("install-button", same && s.installed ? "Use this installation" : "Install addon");
  setText("client-note", same ? (s.installed ? "Installed addon matches this release." : s.problem) : "");
  setText("waiting", s.problem || "Waiting for WoW to write your first save…");
  if (s.receipt) {
    const r = s.receipt;
    const line = r.character + " · " + new Date(r.ended).toLocaleString() + " · " + r.rows + " rows archived";
    document.querySelectorAll(".saved").forEach(p => { if (p.textContent !== line) p.textContent = line; });
  }
  setText("queue", s.queued + " real session" + (s.queued === 1 ? "" : "s") + " queued. Starting delivery sends the queued recordings to your stack, including character identifiers, positions, equipment and quest history.");
  if (step === "delivery") {
    $("receipts").replaceChildren(...Object.entries(s.signals).map(([name, ok]) => {
      const li = document.createElement("li");
      li.textContent = name + " · " + (ok ? "Acknowledged" : "Waiting for receipt");
      return li;
    }));
    setText("delivery-problem", s.problem);
  }
  if (step === "finish") {
    const cloud = s.choice === "cloud";
    setText("outcome", cloud ? "Logs, metrics and traces for this recording have delivery receipts." :
      "Your recording is available in the local companion.");
    $("stack").hidden = !cloud;
    if (cloud) $("stack").href = s.cloud.stack_url;
    $("startup").hidden = s.startup || !["darwin", "win32"].includes(s.platform);
    setText("login-state", s.startup ? "Registered to start at your next login." : "");
  }
}

async function refresh() {
  if (busy || polling) return;
  polling = true;
  const version = generation;
  try {
    const result = await request("/setup/status");
    if (generation === version && !busy) { setText("notice", ""); render(result); }
  } catch (err) { if (!busy) setText("notice", "Could not reach the companion. Retrying…"); }
  finally { polling = false; }
}

async function act(work) {
  if (busy) return;
  busy = true;
  generation++;
  setError("");
  const disabled = [...document.querySelectorAll("button")].filter(b => !b.disabled);
  disabled.forEach(b => b.disabled = true);
  try { await work(); } catch (err) { setError(err.message); }
  finally {
    busy = false;
    disabled.forEach(b => b.disabled = false);
    $("send").disabled = !dockerReady;
    setText("notice", "");
    await refresh();
  }
}

function go(step) { override = step; setError(""); render(state); }
function destination(choice) {
  act(async () => { await request("/setup/destination", {choice}); override = null; });
}
$("path").oninput = () => { setError(""); setText("install-button", "Install addon"); setText("client-note", ""); };
$("browse").onclick = () => act(async () => {
  const result = await request("/setup/browse", {});
  if (result.path) { $("path").value = result.path; $("path").dispatchEvent(new Event("input")); }
});
$("install").onsubmit = e => {
  e.preventDefault();
  act(async () => {
    await request("/setup/install", {client: $("path").value.trim()});
    override = null;
  });
};
$("local").onclick = () => destination("local");
$("cloud-choice").onclick = () => destination("cloud");
document.querySelectorAll(".back").forEach(b => b.onclick = () => go("client"));
document.querySelectorAll(".change").forEach(b => b.onclick = () => go("destination"));
$("retry-send").onclick = () => go("cloud");
$("docker").onclick = checkDocker;
$("test").onclick = () => {
  if (!$("cloud-form").reportValidity()) return;
  act(async () => {
    setText("notice", "Testing the three Cloud signals…");
    const r = await request("/test-cloud", cloudData());
    setText("test-result", r.steps.map(v => v.step + " — " + v.detail).join(" · "));
  });
};
$("cloud-form").onsubmit = e => {
  e.preventDefault();
  act(async () => {
    setText("notice", "Checking credentials and starting the collector…");
    await request("/setup/send", cloudData());
    $("cloud-form").elements.otlp_token.value = "";
    override = null;
  });
};
$("startup").onclick = () => act(() => request("/setup/startup", {}));
request("/setup/folders", {}).then(r => r.paths.forEach(path => {
  const option = document.createElement("option"); option.value = path; $("paths").append(option);
})).catch(() => {});
refresh();
setInterval(refresh, 3500);
