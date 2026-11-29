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
function adventureURL(stack, page, s) {
  const url = new URL("/a/grafana-assistant-app/pages/" + page, stack);
  url.searchParams.set("from", s.ts * 1000);
  url.searchParams.set("to", Date.parse(s.ended) + 1000);
  url.searchParams.set("page-character", s.character);
  url.searchParams.set("page-scope", "sitting:" + s.session_id);
  if (s.stats.map_id != null) url.searchParams.set("page-map", s.stats.map_id);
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
const NS = "http://www.w3.org/2000/svg";
// The addon saves locale-independent tokens. Show them as words.
const RACE = { Scourge: "Undead", NightElf: "Night Elf", BloodElf: "Blood Elf", HighmountainTauren: "Highmountain Tauren",
  LightforgedDraenei: "Lightforged Draenei", VoidElf: "Void Elf", DarkIronDwarf: "Dark Iron Dwarf",
  MagharOrc: "Mag’har Orc", KulTiran: "Kul Tiran", ZandalariTroll: "Zandalari Troll" };
const title = (token) =>
  token ? token.toLowerCase().replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()) : "";
function icon(name, extra) {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "icon" + (extra ? " " + extra : ""));
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(NS, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}
function seal(kind, name, label, small) {
  const mark = node("span", "", "seal " + kind + (small ? " small" : ""));
  mark.title = label;
  mark.setAttribute("role", "img");
  mark.setAttribute("aria-label", label);
  mark.append(icon(name));
  return mark;
}
function chip(name, text, kind, title) {
  const c = node("span", "", "chip" + (kind ? " " + kind : ""));
  if (name) c.append(icon(name));
  c.append(text);
  if (title) c.title = title;
  return c;
}
function coins(copper) {
  const wrap = node("span", "", "coins");
  const parts = [
    [Math.floor(copper / 10000), "g", "gold"],
    [Math.floor((copper % 10000) / 100), "s", "silver"],
    [copper % 100, "c", "copper"],
  ];
  const shown = parts.filter(([v], i) => v > 0 || i === 2 || parts.slice(0, i).some(([x]) => x > 0));
  for (const [value, cls, name] of shown) {
    const coin = node("span", String(value));
    const dot = node("i", "", cls);
    dot.title = name;
    coin.append(dot);
    wrap.append(coin);
  }
  wrap.title = copper.toLocaleString() + " copper";
  return wrap;
}
function gauge(name, colour, current, maximum, label) {
  const row = node("div", "", "gauge");
  row.style.setProperty("--gauge", colour);
  row.title = label;
  const track = node("div", "", "track");
  const fill = node("span", "");
  const ratio = maximum ? Math.max(0, Math.min(1, (current ?? 0) / maximum)) : current != null ? 1 : 0;
  fill.style.setProperty("width", (ratio * 100).toFixed(1) + "%");
  track.append(fill);
  const value = node("output", "");
  value.append(current == null ? "—" : String(current));
  if (maximum != null) value.append(node("small", " / " + maximum));
  row.append(icon(name), track, value);
  row.setAttribute("aria-label", label + ": " + (current ?? "unknown") + (maximum != null ? " of " + maximum : ""));
  return row;
}
function medallion(name, value, label, title) {
  const m = node("div", "", "medallion");
  const disc = node("span", "", "disc");
  disc.append(icon(name));
  const b = node("b", "");
  b.append(value);
  m.append(disc, b, node("small", label));
  if (title) m.title = title;
  return m;
}
function copyText(text, button) {
  const done = () => {
    button.lastChild.textContent = "Copied";
    setTimeout(() => (button.lastChild.textContent = "Copy"), 2500);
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
  const signature = JSON.stringify(b);
  if (box.dataset.signature === signature) return;
  box.dataset.signature = signature;
  const capacity = gauge(
    "satchel",
    b.percent >= 80 ? "var(--seal)" : b.percent >= 50 ? "var(--amber)" : "var(--verdigris)",
    Math.max(b.percent, b.percent > 0 ? 1.5 : 0),
    100,
    "In-game recording " + b.percent + "% full. The mark shows the 80% warning.",
  );
  capacity.querySelector(".track").classList.add("notched");
  capacity.querySelector("output").textContent = b.percent + "%";
  const usage = node(
    "p",
    b.rows.toLocaleString() + " / 4,096 rows · " + Math.round(b.bytes / 1024) + " / 977 kB · read " +
      date(b.read_at * 1000),
    "usage",
  );
  const [lead, rest] = b.headline.split(" · ");
  const verdict = node("div", "", "verdict-row");
  const text = node("div", "");
  text.append(node("h4", b.safe ? b.headline : lead));
  if (!b.safe && rest) {
    const list = node("div", "", "blockers");
    for (const reason of rest.split("; ")) list.append(chip("warn", reason, "bad"));
    text.append(list);
  } else text.append(node("p", b.verdict));
  verdict.append(
    b.safe ? seal("good", "check", "Safe to clear") : b.status === "rejected" ? seal("bad", "warn", "Keep this save") : seal("wait", "satchel", "Keep this save"),
    text,
  );
  const parts = [capacity, usage, verdict];
  if (b.safe && b.code) {
    const command = "/chronicle clear " + b.code;
    const slip = node("div", "", "slip");
    const button = node("button", "", "quiet small");
    button.type = "button";
    button.append(icon("copy"), node("span", "Copy"));
    button.onclick = () => copyText(command, button);
    slip.append(node("code", command), button, node("small", "Paste in WoW chat. It only matches this save."));
    parts.push(slip);
  }
  box.replaceChildren(...parts);
}
function gapRow(gap) {
  const row = node("div", "", "gap " + gap.cause);
  const span = Math.round((gap.to - gap.from) / 60);
  const length = span >= 120 ? Math.round(span / 60) + " h" : span + " min";
  row.title = gap.evidence;
  row.append(
    icon(gap.cause === "save_rejected" ? "warn" : "steps"),
    node("strong", "Not recorded · " + length),
    node("span", gap.evidence),
  );
  if (gap.recoverable) {
    const button = node("button", "Preview recovery", "quiet small");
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
const duration = (value) =>
  value >= 3600
    ? Math.floor(value / 3600) + "h " + Math.floor((value % 3600) / 60) + "m"
    : Math.floor(value / 60) + "m " + (value % 60) + "s";
const clock = (value) =>
  new Date(value).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
function drawRoute(stats, show) {
  const view = el("route-view"),
    pts = stats?.map_points;
  view.hidden = !show || !pts?.length;
  if (view.hidden) return;
  view.querySelector("figcaption").textContent =
    stats.map_zone + " · " + pts.at(-1).map((v) => (v / 100).toFixed(1)).join(", ");
  const canvas = view.querySelector("canvas"),
    ctx = canvas.getContext("2d"),
    W = canvas.width,
    H = canvas.height;
  // Deterministic "terrain" from the zone name, so the same zone keeps its look.
  let seed = [...(stats.map_zone || "")].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7);
  const rand = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
  ctx.clearRect(0, 0, W, H);
  const wash = ctx.createRadialGradient(W / 2, H / 2, 20, W / 2, H / 2, W * 0.7);
  wash.addColorStop(0, "#f1deb0");
  wash.addColorStop(1, "#c9a865");
  ctx.fillStyle = wash;
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = "#8d724455";
  ctx.lineWidth = 1;
  for (let i = 0; i < 5; i++) {
    const cx = rand() * W,
      cy = rand() * H,
      r = 18 + rand() * 40;
    for (let k = 0; k < 4; k++) {
      ctx.beginPath();
      ctx.ellipse(cx, cy, r + k * 11, (r + k * 11) * (0.55 + rand() * 0.2), rand(), 0, 2 * Math.PI);
      ctx.stroke();
    }
  }
  ctx.fillStyle = "#6d532b33";
  for (let i = 0; i < 26; i++) {
    const x = rand() * W,
      y = rand() * H;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x - 5, y + 8);
    ctx.lineTo(x + 5, y + 8);
    ctx.fill();
  }
  const xs = pts.map((p) => p[0]),
    ys = pts.map((p) => p[1]),
    minX = Math.min(...xs),
    minY = Math.min(...ys),
    dx = Math.max(...xs) - minX,
    dy = Math.max(...ys) - minY,
    scale = Math.min((W - 140) / Math.max(1, dx), (H - 70) / Math.max(1, dy));
  const path = pts.map(([x, y]) => [
    (W - dx * scale) / 2 + (x - minX) * scale,
    (H - dy * scale) / 2 + (y - minY) * scale,
  ]);
  ctx.save();
  ctx.setLineDash([7, 6]);
  ctx.lineWidth = 3;
  ctx.lineCap = "round";
  ctx.strokeStyle = "#8b2b1e";
  ctx.beginPath();
  ctx.moveTo(...path[0]);
  for (const point of path) ctx.lineTo(...point);
  ctx.stroke();
  ctx.restore();
  ctx.beginPath();
  ctx.arc(...path[0], 6, 0, 2 * Math.PI);
  ctx.fillStyle = "#f6ead0";
  ctx.strokeStyle = "#5e4a2c";
  ctx.lineWidth = 2;
  ctx.fill();
  ctx.stroke();
  const [ex, ey] = path.at(-1);
  ctx.strokeStyle = "#8b2b1e";
  ctx.lineWidth = 4;
  ctx.beginPath();
  ctx.moveTo(ex - 8, ey - 8);
  ctx.lineTo(ex + 8, ey + 8);
  ctx.moveTo(ex + 8, ey - 8);
  ctx.lineTo(ex - 8, ey + 8);
  ctx.stroke();
  // compass rose
  const rx = W - 40,
    ry = 40;
  ctx.fillStyle = "#5e4a2c";
  ctx.strokeStyle = "#5e4a2c";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.arc(rx, ry, 22, 0, 2 * Math.PI);
  ctx.stroke();
  for (let a = 0; a < 4; a++) {
    const t = (a * Math.PI) / 2;
    ctx.beginPath();
    ctx.moveTo(rx + Math.sin(t) * 26, ry - Math.cos(t) * 26);
    ctx.lineTo(rx + Math.sin(t + 0.5) * 6, ry - Math.cos(t + 0.5) * 6);
    ctx.lineTo(rx, ry);
    ctx.lineTo(rx + Math.sin(t - 0.5) * 6, ry - Math.cos(t - 0.5) * 6);
    ctx.closePath();
    ctx.fillStyle = a === 0 ? "#8b2b1e" : "#5e4a2c";
    ctx.fill();
  }
  ctx.font = "italic 13px Georgia";
  ctx.fillStyle = "#5e4a2c";
  ctx.textAlign = "center";
  ctx.fillText("N", rx, ry - 30);
  // burnt edge
  const edge = ctx.createRadialGradient(W / 2, H / 2, H * 0.45, W / 2, H / 2, W * 0.62);
  edge.addColorStop(0, "#0000");
  edge.addColorStop(1, "#6d4a1c66");
  ctx.fillStyle = edge;
  ctx.fillRect(0, 0, W, H);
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
  const POWER = {
    MANA: ["drop", "#2d5fa8"],
    RAGE: ["flame", "#a3291f"],
    ENERGY: ["bolt", "#c9a227"],
    FOCUS: ["bolt", "#c46a1d"],
    RUNIC_POWER: ["drop", "#2a8fb0"],
  };
  const [powerIcon, powerColour] = POWER[v.power_type] || ["drop", "var(--gilt)"];
  const hero = node("div", "", "hero");
  const crest = node("div", "", "crest");
  crest.append(node("small", "Level"), node("b", v.level ?? "?"));
  crest.title = "Character level";
  const identity = node("p", "", "identity");
  for (const [name, text] of [
    ["compass", v.zone],
    ["banner", [RACE[v.race] || title(v.race), title(v.class)].filter(Boolean).join(" ")],
    ["shield", v.faction],
  ])
    if (text) {
      const part = node("span", "");
      part.append(icon(name), text);
      identity.append(part);
    }
  hero.append(crest, node("h3", last.full_name || last.character), identity);
  const bars = node("div", "", "bars");
  if (v.health != null || v.health_max != null)
    bars.append(gauge("heart", "var(--health)", v.health, v.health_max, "Health"));
  if (v.power != null || v.power_max != null)
    bars.append(gauge(powerIcon, powerColour, v.power, v.power_max, (v.power_type || "Power").toLowerCase()));
  if (v.xp != null)
    bars.append(gauge("star", "#7b4fa3", v.xp, v.xp_max, "Experience into this level"));
  const medals = node("div", "", "medallions");
  const add = (name, value, label, title) => {
    if (value != null) medals.append(medallion(name, value, label, title));
  };
  add("shield", v.armor_final, "Armour");
  if (v.money_copper != null) medals.append(medallion("coin", coins(v.money_copper), "Purse"));
  add("star", v.xp_gain != null ? "+" + v.xp_gain.toLocaleString() : null, "XP gained", "Experience gained in the latest session");
  add("swords", v.combat_seconds != null ? duration(v.combat_seconds) : null, "In combat");
  add("sword", v.damage_dealt?.toLocaleString(), "Dealt", "Recorded damage dealt");
  add("skull", v.damage_taken?.toLocaleString(), "Taken", "Recorded damage taken");
  add("helm", v.gear_swaps, "Gear swaps");
  add("scroll", v.quest_turn_ins, "Quests done", "Quests turned in");
  const notes = node("div", "", "margin-notes");
  for (const [key, name, label] of [
    ["last_hostile_target", "swords", "Last foe"],
    ["last_quest", "scroll", "Last quest"],
    ["last_swap", "helm", "Last swap"],
  ]) {
    const value = s.sessions.find((r) => r.stats[key])?.stats[key];
    if (value) {
      const line = node("p", "");
      line.title = label;
      line.append(icon(name), value);
      notes.append(line);
    }
  }
  const sheet = [hero, bars, medals];
  if (notes.childElementCount) sheet.push(notes);
  if (v.pet) {
    const pet = v.pet;
    const card = node("div", "", "pet");
    const disc = node("span", "", "disc");
    disc.append(icon("paw"));
    const medal = node("div", "", "medallion");
    medal.append(disc);
    const title = node("h4", pet.pet_name || "Active pet");
    title.append(node("small", [pet.pet_family, pet.pet_level != null ? "level " + pet.pet_level : null].filter(Boolean).join(" · ")));
    card.append(medal, title);
    if (pet.state === "absent") card.append(node("p", "No pet at the last observation.", "aside"));
    else if (pet.pet_health != null || pet.pet_health_max != null)
      card.append(gauge("heart", "var(--health)", pet.pet_health, pet.pet_health_max, "Pet health"));
    sheet.push(card);
  }
  el("character-sheet").replaceChildren(...sheet);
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
    ? "Type /chronicle start once. Every Save & Reload adds a page."
    : "Try the addon with a sample journey. Simulations stay on this computer.";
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
  el("collector").className =
    "collector" + (s.collector === "Alloy ready" ? " ready" : s.collector === "Alloy offline" ? " offline" : "");
  el("collector").title = "Delivery receipts come from your local Alloy collector.";
  el("cloud-problem").replaceChildren();
  if (s.cloud_problem) el("cloud-problem").append(icon("warn"), node("span", s.cloud_problem));
  el("cloud-problem").hidden = !s.cloud_problem;
  const d = s.delivery;
  const summary = [
    d.pending
      ? chip("hourglass", d.pending + " waiting · oldest " + duration(d.oldest_pending_seconds), "", "Exported sessions not yet delivered")
      : chip("check", "Nothing waiting", "good"),
  ];
  for (const [signal, at] of Object.entries(d.last_delivery))
    if (at)
      summary.push(chip({ logs: "quill", metrics: "bars", traces: "steps" }[signal], signal + " " + clock(at * 1000), "", "Last " + signal + " delivered " + date(at * 1000)));
  el("delivery-summary").replaceChildren(...summary);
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
    const card = node("div", "", "receipt-card");
    const r = s.receipt;
    if (r) {
      const line = node("p", "", "receipt-line");
      line.append(node("b", r.character), " · " + clock(r.ended) + " · " + r.rows + (r.rows === 1 ? " row saved" : " rows saved"));
      line.title = "The same line appears in WoW chat after Save & Reload.";
      const stages = node("div", "", "stages");
      const order = ["Read", "Archived", "Delivered"],
        reached = order.indexOf(r.stage);
      order.forEach((stage, i) => {
        if (i) stages.append(node("span", "", "stage-link" + (i <= reached ? " done" : "")));
        const step = node("span", "", "stage");
        step.append(
          seal(i <= reached ? "good" : "open", ["eye", "chest", "wing"][i], stage + (i <= reached ? " · done" : " · not yet"), true),
          stage,
        );
        stages.append(step);
      });
      card.append(line, stages);
    }
    const meta = node("div", "", "receipt-meta");
    meta.append(
      chip("scroll", "+" + read.new_sessions + (read.new_sessions === 1 ? " session" : " sessions")),
      chip("quill", "+" + read.new_rows + " events"),
      chip("chest", read.known + " known"),
      chip("eye", "read " + clock(read.read_at * 1000), "", source(read.origin) + " · gameplay ended " + date(read.ended)),
    );
    card.append(meta);
    el("read-report").replaceChildren(card);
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
    const when = new Date(item.ts * 1000);
    const day = node("span", "", "day");
    day.append(
      node("b", when.getDate()),
      node("small", when.toLocaleDateString(undefined, { month: "short" })),
      node("time", clock(when)),
    );
    const title = node("span", "", "entry-title");
    title.append(
      node("strong", stats.zone || "Unknown lands"),
      node("span", item.character + " · " + item.realm + " · " + source(item.origin), "who"),
    );
    const tally = node("span", "", "tally");
    for (const [name, value, label] of [
      ["hourglass", duration(item.duration_seconds), "Duration"],
      ["quill", item.rows, "Events recorded"],
      ["swords", stats.combat_entries, "Fights"],
      ["scroll", stats.quest_turn_ins, "Quests turned in"],
      ["helm", stats.gear_swaps, "Gear swaps"],
    ])
      if (value != null && value !== 0) {
        const t = node("span", "");
        t.title = label;
        t.append(icon(name), String(value));
        tally.append(t);
      }
    title.append(tally);
    const state = deliveryState(item);
    const [kind, mark] = {
      "Read & acknowledged": ["good", "wing"],
      "Needs attention": ["bad", "warn"],
      Retrying: ["wait", "retry"],
      "Local simulation": ["local", "quill"],
    }[state] || ["wait", "hourglass"];
    summary.append(day, title, seal(kind, mark, state));
    row.append(summary);
    const detail = node("div", "", "entry-body");
    const signalRow = (name, label, text, quality) => {
      const r = node("div", "", "signal " + quality);
      r.append(icon(name), node("b", label), node("span", text));
      return r;
    };
    if (item.local_only) {
      const send = node("button", "", "small");
      send.type = "button";
      send.append(icon("cloud"), "Send to Grafana Cloud");
      send.onclick = () => {
        if (window.confirm("Send this simulated session to your Grafana Cloud stack? It will appear beside real characters."))
          act("/send-simulation", { session: item.key }, "Queued the simulation for delivery.");
      };
      detail.append(signalRow("quill", "Simulation", "Kept on this computer until you send it.", "wait"), send);
    } else {
      for (const [signal, name, glyph] of [
        ["logs", "Logs", "quill"],
        ["metrics", "Metrics", "bars"],
        ["traces", "Traces", "steps"],
        ["summary", "Summary", "scroll"],
      ]) {
        const attempt = item[signal + "_attempt"];
        const done = item[signal] || (signal === "logs" && item.logs_read);
        const quality = done ? "good" : attempt.error && !attempt.skipped ? (attempt.permanent ? "bad" : "wait") : "wait";
        const full = signalLabel(item, signal);
        const short =
          done && !attempt.uncertain
            ? signal === "logs" && !item.logs
              ? "Read by the earlier collector"
              : "Delivered" + (attempt.ack ? " · " + clock(attempt.ack * 1000) : "")
            : !attempt.error && !attempt.uncertain
              ? "Waiting to send"
              : full;
        const line = signalRow(glyph, name, short, quality);
        line.title = full;
        detail.append(line);
      }
    }
    for (const part of item.partial)
      detail.append(
        signalRow(
          "warn",
          "Partial",
          (part.total - part.rejected) + " of " + part.total + " " + part.signal + " records accepted · " + part.reason + (part.reviewed ? " · reviewed" : ""),
          part.reviewed ? "good" : "bad",
        ),
      );
    const actions = node("div", "", "entry-actions");
    if (item.partial.some((p) => !p.reviewed)) {
      const review = node("button", "", "small");
      review.type = "button";
      review.append(icon("check"), "Mark reviewed");
      review.onclick = () =>
        act("/review-partial", { session: item.key }, "Marked as reviewed. The full record stays in local exports.");
      actions.append(review);
    }
    if (stack) {
      if (s.cloud.adventure_page && item.origin === "real" && !item.partial.length &&
          (item.logs || item.logs_read) && item.metrics && item.traces) {
        const journal = link(adventureURL(stack, s.cloud.adventure_page, item), "Open in Adventure Journal");
        journal.prepend(icon("compass"));
        actions.append(journal);
      }
      const view = link(dashboardURL(stack, item), "View session");
      view.prepend(icon("compass"));
      actions.append(view);
      if (item.traces) {
        const trace = link(traceURL(stack, item), "Open trace");
        trace.prepend(icon("steps"));
        actions.append(trace);
      }
    }
    if (actions.childElementCount) detail.append(actions);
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
  el("session-count").textContent = rows.length + (rows.length === 1 ? " entry" : " entries");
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

el("recovery").onsubmit = (e) => e.preventDefault();
