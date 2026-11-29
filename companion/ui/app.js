const el = (id) => document.getElementById(id);
const fields = [
  "stack_url",
  "otlp_url",
  "otlp_user",
  "otlp_token",
];
let state,
  busy = false;
function link(url, text) {
  const a = document.createElement("a");
  a.href = url;
  a.textContent = text;
  a.target = "_blank";
  a.rel = "noopener";
  return a;
}
function traceURL(stack, s) {
  const uid = "grafanacloud-traces",
    url = new URL("/explore", stack);
  const range = {
    from: new Date((s.ts - 60) * 1000).toISOString(),
    to: new Date(Date.parse(s.ended) + 60000).toISOString(),
  };
  const pane = {
    datasource: uid,
    queries: [
      {
        refId: "A",
        queryType: "traceql",
        query: s.trace_id,
        datasource: { type: "tempo", uid },
      },
    ],
    range,
  };
  url.searchParams.set("schemaVersion", "1");
  url.searchParams.set("panes", JSON.stringify({ trace: pane }));
  return url;
}
function dashboardURL(stack, s) {
  const url = new URL("/d/wow-character-gear", stack);
  if (s) {
    for (const field of ["character", "region", "realm"])
      url.searchParams.set("var-" + field, s[field]);
    url.searchParams.set("var-session", s.session_id);
    url.searchParams.set("from", s.ts * 1000 - 30000);
    url.searchParams.set(
      "to",
      Math.max(Date.parse(s.ended), s.checkpoint_ms || 0) + 60000,
    );
  }
  return url;
}
const SIGNALS = [
  ["logs", "Logs"],
  ["metrics", "Metrics"],
  ["traces", "Traces"],
];
function deliveryState(item) {
  const attempts = SIGNALS.map(([signal]) => item[signal + "_attempt"]);
  if (item.local_only) return "Local simulation";
  if (item.partial.some((p) => !p.reviewed)) return "Needs attention";
  if ((item.logs || item.logs_read) && item.metrics && item.traces)
    return "Read & acknowledged";
  if (attempts.some((a) => a.error && a.permanent)) return "Needs attention";
  if (attempts.some((a) => a.error)) return "Retrying";
  return "Delivery pending";
}
function signalLabel(item, signal) {
  const attempt = item[signal + "_attempt"];
  const unsure = attempt.uncertain;
  if (unsure && !unsure.resolved_at)
    return (
      "Delivery uncertain · batch " +
      unsure.batch +
      " may have reached the collector before the exporter stopped. The identical batch is resent."
    );
  if (unsure && item[signal])
    return (
      "Acknowledged by Alloy after an uncertain send · " +
      (unsure.outcome === "identical"
        ? "the resent batch was identical"
        : "the resent batch differed, check Grafana for duplicates")
    );
  if (signal === "logs" && !item.logs && item.logs_read)
    return "Read before OTLP migration";
  if (signal === "summary" && attempt.skipped)
    return "Not accepted · " + attempt.error + " The session itself is unaffected.";
  if (item[signal])
    return (
      "Acknowledged by Alloy" +
      (attempt.ack ? " · " + date(attempt.ack * 1000) : "")
    );
  if (!attempt.error)
    return attempt.at ? "Pending · Attempted " + date(attempt.at * 1000) : "Pending";
  const next = attempt.next_at
    ? " Next try " + date(attempt.next_at * 1000) + "."
    : "";
  return (
    (attempt.permanent ? "Needs attention · " : "Retrying · ") +
    attempt.error +
    " (" +
    attempt.failures +
    (attempt.failures === 1 ? " attempt)." : " attempts).") +
    next
  );
}
function copyText(text, button) {
  const done = () => {
    button.textContent = "Copied";
    setTimeout(() => (button.textContent = "Copy clear command"), 2500);
  };
  if (navigator.clipboard?.writeText)
    navigator.clipboard.writeText(text).then(done, () => window.prompt("Copy this command:", text));
  else window.prompt("Copy this command:", text);
}
function renderBuffer(b) {
  const box = el("buffer-report");
  if (!b) {
    box.textContent = "Waiting for a character save.";
    return;
  }
  const meter = document.createElement("meter");
  meter.min = 0;
  meter.max = 100;
  meter.low = 50;
  meter.high = 80;
  meter.optimum = 0;
  meter.value = b.percent;
  meter.textContent = b.percent + "%";
  const usage = node(
    "p",
    b.percent +
      "% full · " +
      b.rows +
      " of 4,096 rows · " +
      Math.round(b.bytes / 1024) +
      " of 977 kB · read " +
      date(b.read_at * 1000),
  );
  const headline = node("p", b.headline, b.safe ? "verdict ready" : "verdict");
  const verdict = node("p", b.verdict);
  const parts = [meter, usage, headline, verdict];
  if (b.safe && b.code) {
    const command = "/chronicle clear " + b.code;
    const line = node("p", "", "clear-command");
    const button = node("button", "Copy clear command", "quiet");
    button.type = "button";
    button.onclick = () => copyText(command, button);
    line.append(node("code", command), button);
    parts.push(
      line,
      node(
        "p",
        "Paste it in game. It clears only this exact save and keeps recording. After another save it no longer matches.",
        "hint",
      ),
    );
  }
  const signature = JSON.stringify(b);
  if (box.dataset.signature !== signature) {
    box.replaceChildren(...parts);
    box.dataset.signature = signature;
  }
}
function gapRow(gap) {
  const row = node("div", "", "gap " + gap.cause);
  const span = Math.round((gap.to - gap.from) / 60);
  const length = span >= 120 ? Math.round(span / 60) + " h" : span + " min";
  row.append(node("strong", "Not recorded · " + length), node("span", " " + gap.evidence));
  if (gap.recoverable) {
    const button = node("button", "Preview recovery", "quiet");
    button.type = "button";
    button.onclick = () => openRecovery(".rejected-saves/" + gap.recoverable);
    row.append(button);
  }
  return row;
}
function node(tag, text, className) {
  const n = document.createElement(tag);
  n.textContent = text;
  if (className) n.className = className;
  return n;
}
const date = (value) =>
  new Date(value).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
const source = (value) =>
  ({ real: "Real character", simulated: "Simulated" })[value] ||
  "Earlier export";
const duration = (value) => Math.floor(value / 60) + "m " + (value % 60) + "s";
function drawRoute(stats, show) {
  const view = el("route-view"),
    pts = stats?.map_points;
  view.hidden = !show || !pts?.length;
  if (view.hidden) return;
  view.querySelector("figcaption").textContent =
    stats.map_zone +
    " · " +
    pts
      .at(-1)
      .map((v) => (v / 100).toFixed(2))
      .join(", ") +
    " · last position";
  const ctx = view.querySelector("canvas").getContext("2d");
  const xs = pts.map((p) => p[0]),
    ys = pts.map((p) => p[1]),
    minX = Math.min(...xs),
    minY = Math.min(...ys);
  const dx = Math.max(...xs) - minX,
    dy = Math.max(...ys) - minY,
    scale = Math.min(410 / Math.max(1, dx), 128 / Math.max(1, dy));
  const path = pts.map(([x, y]) => [
    (500 - dx * scale) / 2 + (x - minX) * scale,
    (170 - dy * scale) / 2 + (y - minY) * scale,
  ]);
  ctx.clearRect(0, 0, 500, 170);
  ctx.lineWidth = 1;
  ctx.strokeStyle = "#bfad8480";
  ctx.beginPath();
  for (let x = 10; x < 500; x += 30) {
    ctx.moveTo(x, 0);
    ctx.lineTo(x, 170);
  }
  for (let y = 10; y < 170; y += 30) {
    ctx.moveTo(0, y);
    ctx.lineTo(500, y);
  }
  ctx.stroke();
  ctx.beginPath();
  ctx.font = "italic 15px Georgia";
  ctx.fillStyle = "#584c34";
  ctx.fillText("N", 15, 18);
  ctx.beginPath();
  ctx.moveTo(21, 22);
  ctx.lineTo(16, 39);
  ctx.lineTo(21, 34);
  ctx.lineTo(26, 39);
  ctx.closePath();
  ctx.fill();
  ctx.beginPath();
  ctx.lineWidth = 4;
  ctx.strokeStyle = "#65542f";
  ctx.moveTo(...path[0]);
  for (const point of path) ctx.lineTo(...point);
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(...path[0], 6, 0, 2 * Math.PI);
  ctx.fillStyle = "#f2e9d4";
  ctx.fill();
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(...path[path.length - 1], 7, 0, 2 * Math.PI);
  ctx.fillStyle = "#305a46";
  ctx.fill();
}
let selected = localStorage.getItem("chronicle-character") || "";
let portraitSession,
  portraitNext = 0,
  portraitRequest = 0,
  refreshRequest = 0;
function renderCharacter(s, last) {
  const picker = el("character-select");
  const choices = JSON.stringify(s.characters);
  if (picker.dataset.choices !== choices) {
    picker.replaceChildren(
      ...s.characters.map((c) => {
        const opt = node(
          "option",
          (c.full_name || c.character) +
            " · " +
            c.realm +
            " (" +
            c.region.toUpperCase() +
            ")",
        );
        opt.value = c.character_key;
        return opt;
      }),
    );
    picker.dataset.choices = choices;
  }
  picker.value = last?.character_key || "";
  renderBuffer(s.buffer);
  if (!last) {
    el("character-sheet").textContent = "No recorded character yet.";
    return;
  }
  const v = last.stats;
  const title = node("h3", last.full_name || last.character),
    identity = node(
      "p",
      [
        v.zone,
        v.level != null ? "Level " + v.level : null,
        v.race,
        v.class,
        v.faction,
      ]
        .filter(Boolean)
        .join("  /  "),
      "identity",
    );
  const values = node("dl", "", "stat-grid");
  const fraction = (current, maximum) =>
    maximum == null ? current : (current ?? "—") + " / " + maximum;
  const pairs = [
    ["Experience", fraction(v.xp, v.xp_max)],
    ["Health", fraction(v.health, v.health_max)],
    [v.power_type || "Power", fraction(v.power, v.power_max)],
    ["Armour", v.armor_final],
    ["Coin (copper)", v.money_copper],
    ["XP gained", v.xp_gain],
    ["Combat", v.combat_seconds != null ? v.combat_seconds + "s" : null],
    ["Recorded damage dealt", v.damage_dealt],
    ["Recorded damage taken", v.damage_taken],
    ["Gear swaps", v.gear_swaps],
    ["Quest turn-ins", v.quest_turn_ins],
  ];
  for (const [label, value] of pairs)
    if (value != null) {
      const field = node("div", "");
      field.append(node("dt", label), node("dd", value));
      values.append(field);
    }
  const notes = node("div", "", "observations");
  for (const [key, label] of [
    ["last_hostile_target", "Last hostile target in combat"],
    ["last_quest", "Last quest observed"],
    ["last_swap", "Last equipment change"],
  ]) {
    const value = s.sessions.find((r) => r.stats[key])?.stats[key];
    if (value) notes.append(node("p", label + " · " + value));
  }
  el("character-sheet").replaceChildren(title, identity, values, notes);
  if (v.pet) {
    const pet = v.pet;
    const section = node("section", "");
    section.append(node("h3", pet.pet_name ? "Active pet · " + pet.pet_name : "Active pet"));
    if (pet.state === "absent") {
      section.append(node("p", "No active pet at the last observation."));
    } else {
      const details = node("dl", "", "stat-grid");
      for (const [label, value] of [
        ["Family", pet.pet_family],
        ["Level", pet.pet_level],
        ["Health", fraction(pet.pet_health, pet.pet_health_max)],
        [pet.pet_power_type || "Power", fraction(pet.pet_power, pet.pet_power_max)],
        ["Armour", pet.pet_armor],
      ]) {
        if (value == null) continue;
        const field = node("div", "");
        field.append(node("dt", label), node("dd", value));
        details.append(field);
      }
      section.append(details);
    }
    el("character-sheet").append(section);
  }
  const portraitKey = [last.key, last.full_name, s.portrait_configured].join(
    "/",
  );
  if (portraitSession !== portraitKey) {
    portraitSession = portraitKey;
    portraitNext = 0;
    portraitRequest++;
    el("portrait").hidden = true;
    el("character-image").removeAttribute("src");
    el("portrait-note").hidden = last.origin !== "real";
    el("portrait-note").textContent = s.portrait_configured
      ? last.full_name
        ? "Checking Battle.net portrait…"
        : "Waiting for the character’s full name in a WoW save."
      : "Automatic Battle.net portraits are available once application credentials are set in Settings.";
  }
  if (
    s.portrait_configured &&
    last.origin === "real" &&
    last.full_name &&
    Date.now() >= portraitNext
  ) {
    portraitNext = Date.now() + 5 * 60 * 1000;
    loadPortrait(last);
  }
}
async function loadPortrait(last) {
  const request = ++portraitRequest;
  try {
    const r = await fetch("/portrait", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session: last.key,
        character: last.character_key,
      }),
    });
    const result = await r.json();
    if (request !== portraitRequest) return;
    el("portrait-note").textContent =
      result.error || result.message || "Official Battle.net portrait.";
    el("portrait").hidden = !result.url;
    if (result.url) {
      portraitNext = Date.now() + 3600000;
      el("character-image").alt =
        (last.full_name || last.character) + " · Battle.net render";
      el("character-image").src = result.url;
    }
  } catch {
    if (request === portraitRequest)
      el("portrait-note").textContent = "Could not reach the companion.";
  }
}
el("character-image").onerror = () => {
  el("portrait").hidden = true;
  el("portrait-note").textContent = "Blizzard’s image could not be loaded.";
};
el("character-select").onchange = () => {
  selected = el("character-select").value;
  localStorage.setItem("chronicle-character", selected);
  refresh().catch((e) => {
    el("notice").textContent = e.message;
  });
};
el("battle-form").onsubmit = async (e) => {
  e.preventDefault();
  await act(
    "/portrait-settings",
    { client_id: el("battle-id").value, secret: el("battle-secret").value },
    "Battle.net credentials saved.",
    true,
  );
  el("battle-secret").value = "";
};
function render(s) {
  state = s;
  const real = s.config.mode === "real",
    stack = s.cloud.stack_url;
  el("real").setAttribute("aria-pressed", real);
  el("simulated").setAttribute("aria-pressed", !real);
  el("source-title").textContent = real
    ? "Character saves"
    : "Session simulator";
  el("source-status").textContent = real
    ? s.client_present
      ? "Watching for saves"
      : "Waiting for WoW directory"
    : "Ready to generate";
  el("source-copy").textContent = real
    ? "Start recording once in WoW. Reloads export your session and resume recording."
    : "Run the addon with sample equipment or a leveling journey. The recording goes to your configured Grafana stack.";
  el("sim-controls").hidden = real;
  el("dashboard").hidden = !stack;
  el("progression").hidden = !stack;
  const last = s.sessions[0];
  renderCharacter(s, last);
  if (stack) {
    for (const [id, path] of [
      ["dashboard", "/d/wow-character-gear"],
      ["progression", "/d/wow-chronicle-progression"],
    ]) {
      const url = new URL(path, stack);
      if (last) {
        for (const field of ["character", "realm", "region"])
          url.searchParams.set("var-" + field, last[field]);
      }
      el(id).href = url;
    }
  }
  el("collector").textContent = s.collector;
  el("cloud-problem").textContent = s.cloud_problem || "";
  el("cloud-problem").hidden = !s.cloud_problem;
  const d = s.delivery,
    delivered = Object.entries(d.last_delivery)
      .filter(([, at]) => at)
      .map(([signal, at]) => signal + " " + date(at * 1000));
  el("delivery-summary").textContent =
    (d.pending ? d.pending + (d.pending === 1 ? " session waiting" : " sessions waiting") + " · oldest exported " + duration(d.oldest_pending_seconds) + " ago" : "Nothing waiting") +
    (delivered.length ? " · Last delivered: " + delivered.join(", ") : "");
  el("reader-error").textContent = real ? s.error : "";
  const read = s.latest;

  drawRoute(last?.stats, true);
  el("entry-date").textContent = last
    ? new Date(last.ended).toLocaleDateString(undefined, {
        day: "numeric",
        month: "long",
        year: "numeric",
      })
    : "Field observations";
  if (read) {
    const timing = node(
      "p",
      read.character +
        " · " +
        source(read.origin) +
        " · Gameplay ended " +
        date(read.ended) +
        " · Read " +
        date(read.read_at * 1000),
      "timing",
    );
    const counts = node("div", "", "totals");
    for (const [value, label] of [
      [read.new_sessions, "New sessions"],
      [read.new_rows, "New events"],
      [read.known, "Already known"],
    ]) {
      const block = node("div", "");
      block.append(node("b", value), node("span", label));
      counts.append(block);
    }
    const parts = [counts, timing];
    const r = s.receipt;
    if (r) {
      const stages = node("p", "", "stages");
      for (const stage of ["Read", "Archived", "Delivered"]) {
        const reached =
          ["Read", "Archived", "Delivered"].indexOf(stage) <=
          ["Read", "Archived", "Delivered"].indexOf(r.stage);
        stages.append(node("span", stage, reached ? "stage done" : "stage"));
      }
      const time = new Date(r.ended).toLocaleTimeString(undefined, {
        hour: "2-digit",
        minute: "2-digit",
      });
      parts.unshift(
        node(
          "p",
          r.character + " · " + time + " · " + r.rows + (r.rows === 1 ? " row saved" : " rows saved"),
          "receipt-line",
        ),
        stages,
      );
    }
    el("read-report").replaceChildren(...parts);
  } else
    el("read-report").textContent = real
      ? "Waiting for a character save."
      : "Generate a recording to see its receipt.";
  const list = el("sessions");
  const open = new Set(
    [...list.querySelectorAll("details[open]")].map((row) => row.dataset.key),
  );
  const focusKey = document.activeElement.closest("details")?.dataset.key;
  const rows = s.sessions.map((item) => {
    const stats = item.stats,
      row = node("details", "", "entry");
    row.dataset.key = item.key;
    row.open = open.has(item.key);
    const summary = node("summary", "");
    const title = node("span", "");
    title.append(
      node("strong", item.character),
      node(
        "small",
        item.realm +
          " · " +
          item.region.toUpperCase() +
          " · " +
          source(item.origin),
      ),
    );
    const place = node("span", "");
    place.append(
      node("strong", stats.zone || "Unknown zone"),
      node("small", date(item.ts * 1000)),
    );
    const counts = node("span", "");
    counts.append(
      node("strong", item.rows + " events"),
      node("small", duration(item.duration_seconds)),
    );
    const state = deliveryState(item),
      delivered = state === "Read & acknowledged";
    summary.append(
      title,
      place,
      counts,
      node(
        "span",
        state,
        delivered
          ? "receipt ready"
          : state === "Needs attention"
            ? "receipt attention"
            : "receipt",
      ),
    );
    row.append(summary);
    const detail = node("div", "", "entry-body");
    const statsList = node(
      "p",
      [
        "Level " + (stats.level ?? "—"),
        (stats.combat_entries ?? "—") +
          " fights (" +
          (stats.combat_seconds ?? "—") +
          "s)",
        stats.quest_accepts + " quests accepted",
        stats.quest_turn_ins + " turned in",
        stats.gear_swaps + " gear swaps",
        "Armour " +
          (stats.armor_start ?? "—") +
          " → " +
          (stats.armor_final ?? "—"),
      ].join(" · "),
    );
    detail.append(statsList);
    if (item.local_only) {
      const send = node("button", "Send to Grafana Cloud", "quiet");
      send.type = "button";
      send.onclick = () => {
        if (window.confirm("Send this simulated session to your Grafana Cloud stack? It will appear beside real characters."))
          act("/send-simulation", { session: item.key }, "Queued the simulation for delivery.");
      };
      detail.append(
        node("p", "Local simulation · not sent to Grafana Cloud unless you choose to."),
        send,
      );
    } else {
      for (const [signal, name] of SIGNALS)
        detail.append(node("p", name + " · " + signalLabel(item, signal)));
      detail.append(node("p", "Session summary · " + signalLabel(item, "summary")));
    }
    for (const part of item.partial) {
      detail.append(
        node(
          "p",
          "Partly accepted · " +
            (part.total - part.rejected) +
            " of " +
            part.total +
            " records in a " +
            part.signal +
            " batch · " +
            part.reason +
            (part.reviewed ? " · Reviewed" : ""),
          part.reviewed ? "" : "attention",
        ),
      );
    }
    if (item.partial.some((p) => !p.reviewed)) {
      const review = node("button", "Mark reviewed", "quiet");
      review.type = "button";
      review.onclick = () =>
        act("/review-partial", { session: item.key }, "Marked as reviewed. The full record stays in local exports.");
      detail.append(review);
    }
    if (stack) {
      detail.append(link(dashboardURL(stack, item), "View session ↗"));
      if (item.traces)
        detail.append(link(traceURL(stack, item), "Open trace ↗"));
    }
    row.append(detail);
    return row;
  });
  const withGaps = [];
  for (const row of rows) {
    for (const gap of s.gaps.filter((g) => g.after === row.dataset.key)) withGaps.push(gapRow(gap));
    withGaps.push(row);
  }
  // Retain disclosure state, focus and open links while polling an unchanged history.
  const signature = JSON.stringify([stack, s.sessions, s.gaps]);
  if (list.dataset.signature !== signature) {
    const active = document.activeElement;
    const activeIndex = active.closest("details")
      ? [...active.closest("details").querySelectorAll("summary,a")].indexOf(
          active,
        )
      : -1;
    list.replaceChildren(...withGaps);
    list.dataset.signature = signature;
    if (focusKey && activeIndex >= 0)
      rows
        .find((r) => r.dataset.key === focusKey)
        ?.querySelectorAll("summary,a")
        [activeIndex]?.focus();
  }
  el("session-count").textContent = rows.length + " shown";
  el("retry").hidden = !s.sessions.some((item) =>
    SIGNALS.some(([signal]) => !item[signal] && item[signal + "_attempt"].error),
  );
  el("empty").hidden = !!rows.length;
}
async function refresh() {
  const request = ++refreshRequest;
  const r = await fetch("/status?character=" + encodeURIComponent(selected));
  if (!r.ok) throw Error("Companion unavailable");
  const data = await r.json();
  if (request === refreshRequest) render(data);
}
async function act(route, data = {}, message = "Saved.", inDialog = false) {
  if (busy) return;
  busy = true;
  const notice = el(inDialog ? "settings-notice" : "notice");
  notice.textContent =
    route === "/cloud" || route.includes("collector")
      ? "Starting collector…"
      : route === "/test-cloud"
        ? "Testing the Cloud connection…"
        : "Working…";
  try {
    const r = await fetch(route, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    const result = await r.json();
    if (!r.ok) throw Error(result.error || "Request failed");
    await refresh();
    notice.textContent =
      typeof message === "function" ? message(result) : message;
  } catch (e) {
    notice.textContent = e.message;
  } finally {
    busy = false;
  }
}
for (const mode of ["real", "simulated"])
  el(mode).onclick = () => {
    selected = "";
    localStorage.removeItem("chronicle-character");
    return act(
      "/settings",
      { mode },
      mode === "real"
        ? "Watching for real character saves."
        : "Simulation mode selected.",
    );
  };
el("generate").onclick = () =>
  act(
    "/simulate",
    { example: el("example").value },
    "Recording exported. Delivery updates appear below.",
  );
el("open-settings").onclick = () => {
  if (!state) return;
  el("client").value = state.config.client;
  el("interval").value = state.config.interval;
  for (const k of fields) {
    el(k).value = state.cloud[k] || "";
    if (k.endsWith("_token"))
      el(k).placeholder = state.cloud[k + "_set"]
        ? "Saved · leave blank to keep"
        : "";
  }
  el("battle-state").textContent = state.portrait_configured
    ? "Credentials are configured on this machine."
    : "Optional. Enter a Battle.net developer application to enable portraits.";
  el("settings-notice").textContent = "";
  el("settings").showModal();
};
el("close").onclick = () => el("settings").close();
el("config-form").onsubmit = (e) => {
  e.preventDefault();
  act(
    "/settings",
    { client: el("client").value, interval: Number(el("interval").value) },
    "Capture settings saved.",
    true,
  );
};
el("cloud-form").onsubmit = async (e) => {
  e.preventDefault();
  await act(
    "/cloud",
    Object.fromEntries(fields.map((k) => [k, el(k).value])),
    "Cloud settings saved. Collector started.",
    true,
  );
  el("otlp_token").value = "";
};
el("start").onclick = () =>
  act(
    "/start-collector",
    {},
    "Collector started. Waiting deliveries are retried now.",
    true,
  );
el("test-cloud").onclick = () =>
  act(
    "/test-cloud",
    Object.fromEntries(fields.filter((k) => k !== "stack_url").map((k) => [k, el(k).value])),
    (r) =>
      (r.ok ? "Connection works. " : "Connection problem. ") +
      r.steps.map((x) => (x.ok ? "✓ " : "✗ ") + x.step + ": " + x.detail).join(" "),
    true,
  );
el("retry").onclick = () =>
  act("/retry", {}, "Retrying waiting deliveries on the next pass.");
async function poll() {
  try {
    await refresh();
  } catch (e) {
    el("source-status").textContent = "Companion offline";
  } finally {
    setTimeout(poll, 3500);
  }
}
poll();

async function post(route, data) {
  const r = await fetch(route, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const result = await r.json();
  if (!r.ok) throw Error(result.error || "Request failed");
  return result;
}
async function loadArchives(choose) {
  const picker = el("archive");
  const { archives } = await post("/archives", {});
  picker.replaceChildren(
    ...archives.map((a) => {
      const option = node(
        "option",
        a.source +
          " · " +
          (a.character ? a.character + " (" + a.realm + ") · " : "") +
          date(a.archived_at * 1000) +
          " · " +
          Math.round(a.bytes / 1024) +
          " kB",
      );
      option.value = a.id;
      return option;
    }),
  );
  if (choose) picker.value = choose;
  el("recover").hidden = true;
  el("recovery-result").textContent = archives.length
    ? "Choose a save and preview what it would add."
    : "No archived saves yet.";
}
async function openRecovery(archive) {
  el("open-settings").click();
  await loadArchives(archive);
  el("recovery").scrollIntoView();
  if (archive) el("preview").click();
}
el("load-archives").onclick = () => loadArchives().catch((e) => (el("recovery-result").textContent = e.message));
el("preview").onclick = async () => {
  try {
    const p = await post("/recovery-preview", { archive: el("archive").value });
    el("recovery-result").textContent =
      (p.characters.join(", ") || "No character") +
      ": " +
      [
        p.new + " new",
        p.delivered + " already delivered",
        p.pending + " exported, delivery pending",
        p.conflicts + (p.conflicts === 1 ? " conflict" : " conflicts"),
        p.damaged + " damaged",
      ].join(", ") +
      ".";
    el("recover").textContent = "Recover " + p.new + (p.new === 1 ? " new session" : " new sessions");
    el("recover").hidden = !p.new;
  } catch (e) {
    el("recovery-result").textContent = e.message;
    el("recover").hidden = true;
  }
};
el("recover").onclick = async () => {
  try {
    const r = await post("/recover", { archive: el("archive").value });
    el("recovery-result").textContent =
      "Recovered " + r.recovered + " sessions." + (r.conflicts ? " " + r.conflicts + " conflicting sessions stay local." : "");
    el("recover").hidden = true;
    await refresh();
  } catch (e) {
    el("recovery-result").textContent = e.message;
  }
};
