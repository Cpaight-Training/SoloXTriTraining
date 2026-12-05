"use strict";

// Everything shown on this page is built with DOM nodes and textContent,
// never innerHTML, so text from the server or the model can't inject markup.

const $ = (id) => document.getElementById(id);
let conversationId = null;
let busy = false;

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key === "style") node.style.cssText = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function fmtDate(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function num(value, digits = 0) {
  return value === null || value === undefined ? "–" : Number(value).toFixed(digits);
}

async function api(path, options = {}) {
  const response = await fetch(path, { credentials: "same-origin", ...options });
  if (response.status === 401) {
    window.location.href = "/login";
    throw new Error("signed out");
  }
  return response;
}

// ---------- today ----------

const ADVICE = {
  green: "Train as planned",
  amber: "Easy only, no intensity",
  red: "Easy only, or rest",
  unknown: "No recovery data yet",
};

function renderToday(data) {
  const card = $("today");
  card.replaceChildren();
  const r = data.readiness || {};
  const signal = r.signal || "unknown";
  const night = data.last_night || {};
  const nightIsToday = night.date && night.date === r.date;

  const streak = r.signal_streak_days > 1 ? ` · day ${r.signal_streak_days}` : "";
  card.append(
    el("div", { class: "signal" },
      el("span", { class: `pill ${signal}` }, signal + streak),
      el("span", { class: "advice" }, ADVICE[signal] || "")),
  );
  if (r.reasons) card.append(el("p", { class: "reason" }, r.reasons));

  const hrvNote = night.hrv_last_night !== null && night.hrv_last_night !== undefined
    ? (nightIsToday ? "last night" : fmtDate(night.date)) +
      (r.hrv_baseline_low ? ` · band ${r.hrv_baseline_low}–${r.hrv_baseline_high}` : "")
    : "not synced";
  card.append(
    el("div", { class: "stats" },
      el("div", { class: "stat" },
        el("div", { class: "label" }, "Resting HR"),
        el("div", { class: "value" }, num(r.resting_hr)),
        el("div", { class: "note" }, r.rhr_baseline ? `baseline ${num(r.rhr_baseline, 0)}` : "")),
      el("div", { class: "stat" },
        el("div", { class: "label" }, "HRV"),
        el("div", { class: "value" }, num(night.hrv_last_night)),
        el("div", { class: "note" }, hrvNote)),
      el("div", { class: "stat" },
        el("div", { class: "label" }, "Sleep"),
        el("div", { class: "value" }, night.sleep_hours ? `${num(night.sleep_hours, 1)}h` : "–"),
        el("div", { class: "note" }, night.sleep_hours ? (nightIsToday ? "last night" : fmtDate(night.date)) : "not synced"))),
  );

  const week = data.week || {};
  if (week.disciplines && week.disciplines.length) {
    card.append(el("p", { class: "section-title" },
      `Week ${week.week} · ${week.week_type} · ${week.phase}`));
    const bars = el("div", { class: "bars" });
    for (const d of week.disciplines) {
      const pct = d.planned ? Math.min(100, (d.actual / d.planned) * 100) : 0;
      bars.append(el("div", { class: "bar-row" },
        el("span", {}, d.discipline[0].toUpperCase() + d.discipline.slice(1)),
        el("div", { class: "bar", role: "img", "aria-label": `${d.discipline}: ${num(d.actual, 1)} of ${num(d.planned, 1)} hours` },
          el("span", { style: `width:${pct.toFixed(0)}%` })),
        el("span", { class: "bar-num" }, `${num(d.actual, 1)} / ${num(d.planned, 1)} h`)));
    }
    card.append(bars);
  }

  if (data.fitness && data.fitness.length) {
    card.append(el("p", { class: "section-title" }, "Fitness · fatigue · form"));
    const table = el("table", { class: "fit" },
      el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", {}, "Fitness"), el("th", {}, "Fatigue"), el("th", {}, "Form"))));
    const body = el("tbody");
    const names = { triathlon: "Swim/bike/run", swim: "Swim", bike: "Bike", run: "Run", all: "Everything" };
    for (const f of data.fitness) {
      const form = f.tsb === null || f.tsb === undefined ? "–" : (f.tsb > 0 ? "+" : "") + num(f.tsb, 1);
      body.append(el("tr", {}, el("td", {}, names[f.scope] || f.scope), el("td", {}, num(f.ctl, 1)), el("td", {}, num(f.atl, 1)), el("td", {}, form)));
    }
    table.append(body);
    card.append(table);
  }

  const race = data.race;
  if (race) {
    $("race-countdown").textContent = `${race.days_to_go} days to ${race.name.replace(/ Solo Point Five$/, "")}`;
    if (race.ctl_race_day !== null && race.ctl_race_day !== undefined) {
      card.append(el("p", { class: "reason" },
        `On plan, swim/bike/run fitness goes from ${num(race.ctl_today, 1)} now to ${num(race.ctl_race_day, 1)} on race day, with form ${race.tsb_race_day > 0 ? "+" : ""}${num(race.tsb_race_day, 1)}.`));
    }
  }

  const sync = data.sync || {};
  const syncText = sync.running ? "Syncing from Garmin now…"
    : sync.last ? `Data as of ${fmtDate(r.date)} · last synced ${new Date(sync.last).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}`
    : `Data as of ${fmtDate(r.date)}`;
  card.append(el("p", { class: "sync" }, syncText + (r.is_complete === false ? " · today still in progress" : "")));
}

// ---------- weight and fuel ----------

function kcal(value) {
  return value === null || value === undefined ? "–" : Math.round(value).toLocaleString();
}

function stat(label, value, note) {
  return el("div", { class: "stat" },
    el("div", { class: "label" }, label),
    el("div", { class: "value" }, value),
    el("div", { class: "note" }, note || ""));
}

function renderBody(data) {
  const card = $("body-card");
  const w = data.weight;
  const f = data.fuel;
  card.replaceChildren();
  if (!w && !f) { card.hidden = true; return; }
  card.hidden = false;

  if (f && f.target_kcal !== null && f.target_kcal !== undefined) {
    const basis = f.basis === "done so far" ? "with today's training so far"
      : `a ${f.basis}`;
    const cutLater = f.before_cut && w && w.cut_start;
    const gap = f.deficit_kcal > 0 ? `${kcal(f.deficit_kcal)} below your burn`
      : f.deficit_kcal < 0 ? `${kcal(-f.deficit_kcal)} above your burn, to fuel training`
      : cutLater ? `Maintenance until the cut starts ${fmtDate(w.cut_start)}`
      : "About what you burn";
    card.append(
      el("p", { class: "section-title first" }, "Today's fuel"),
      el("div", { class: "fuel" },
        el("span", { class: "big" }, kcal(f.target_kcal)),
        el("span", { class: "unit" }, "kcal")),
      el("p", { class: "reason" },
        `${gap}. Burn about ${kcal(f.burn_kcal)}, based on ${basis} (${num(f.expected_training_h, 1)} h of training).`),
    );
    if (f.protein_g !== null && f.protein_g !== undefined) {
      card.append(el("div", { class: "stats" },
        stat("Protein", `${num(f.protein_g)} g`),
        stat("Carbs", `${num(f.carbs_g)} g`),
        stat("Fat", `${num(f.fat_g)} g`)));
    }
    if (f.session_carbs_g_per_h) {
      card.append(el("p", { class: "reason" },
        `In sessions over 75 minutes, take about ${f.session_carbs_g_per_h} g of carbs an hour (part of today's carbs, not extra).`));
    }
  }

  if (w) {
    card.append(el("p", { class: "section-title" }, "Weight"));
    if (w.last_weight_lb === null || w.last_weight_lb === undefined) {
      card.append(el("p", { class: "reason" }, "No weigh-ins yet. Log one in Garmin Connect and it shows up here within the hour."));
      return;
    }
    const weighedToday = w.days_since_weigh_in === 0;
    card.append(el("div", { class: "stats" },
      stat("Weight", num(w.last_weight_lb, 1), weighedToday ? "today" : fmtDate(w.last_weigh_in)),
      stat("Trend", num(w.trend_lb, 1), "smoothed"),
      w.target_weight_lb
        ? stat("Goal", num(w.target_weight_lb, 0), `by ${fmtDate(w.target_date)}`)
        : stat("Goal", "–", "none set")));
    if (w.target_weight_lb && w.lb_to_go > 0 && w.required_lb_per_week) {
      const from = w.days_until_cut > 0 ? ` from ${fmtDate(w.cut_start)}` : "";
      let line = `${num(w.lb_to_go, 1)} lb to go: ${num(w.required_lb_per_week, 2)} lb a week${from} until the taper starts ${fmtDate(w.deficit_end)}.`;
      if (w.targets_lb_per_week !== null && w.targets_lb_per_week !== undefined) {
        line += ` This week's targets give about ${num(w.targets_lb_per_week, 1)} lb a week, which reaches about ${num(w.targets_projected_lb, 0)} by then.`;
      }
      card.append(el("p", { class: "reason" }, line));
    } else if (w.pace_note) {
      card.append(el("p", { class: "reason" }, w.pace_note[0].toUpperCase() + w.pace_note.slice(1) + "."));
    }
    if (w.days_since_weigh_in >= 4) {
      card.append(el("p", { class: "nudge" },
        `Last weigh-in was ${w.days_since_weigh_in} days ago. Weigh in tomorrow morning, before breakfast.`));
    }
  }
}

async function loadToday() {
  try {
    const response = await api("/api/today");
    const data = await response.json();
    if (!response.ok) {
      $("today").replaceChildren(el("p", { class: "muted" }, data.detail || "Couldn't load today's numbers."));
      return;
    }
    renderToday(data);
    renderBody(data);
    // A sync started on opening the app: show the new numbers when it ends.
    clearTimeout(loadToday.timer);
    if (data.sync && data.sync.running) loadToday.timer = setTimeout(loadToday, 5000);
  } catch (err) {
    if (err.message !== "signed out") {
      $("today").replaceChildren(el("p", { class: "muted" }, "Couldn't reach the server."));
    }
  }
}

// ---------- the coach's answers: a small, safe Markdown subset ----------

function inline(text) {
  // **bold** and `code`; everything else stays plain text.
  const out = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    if (match.index > last) out.push(document.createTextNode(text.slice(last, match.index)));
    const token = match[0];
    out.push(token.startsWith("**") ? el("strong", {}, token.slice(2, -2)) : el("code", {}, token.slice(1, -1)));
    last = match.index + token.length;
  }
  if (last < text.length) out.push(document.createTextNode(text.slice(last)));
  return out;
}

function cells(line) {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

function renderMarkdown(text) {
  const root = document.createDocumentFragment();
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }

    if (line.trim().startsWith("|")) {
      const rows = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) rows.push(lines[i++]);
      const body = rows.filter((r) => !/^\s*\|?\s*:?-{2,}/.test(r));
      const table = el("table");
      body.forEach((row, n) => {
        const tr = el("tr");
        for (const c of cells(row)) tr.append(el(n === 0 ? "th" : "td", {}, ...inline(c)));
        table.append(tr);
      });
      root.append(el("div", { class: "table-wrap" }, table));
      continue;
    }

    const bullet = /^\s*[-*•]\s+(.*)$/;
    const numbered = /^\s*\d+[.)]\s+(.*)$/;
    if (bullet.test(line) || numbered.test(line)) {
      const ordered = numbered.test(line);
      const list = el(ordered ? "ol" : "ul");
      const re = ordered ? numbered : bullet;
      while (i < lines.length && re.test(lines[i])) {
        list.append(el("li", {}, ...inline(lines[i].match(re)[1])));
        i++;
      }
      root.append(list);
      continue;
    }

    const heading = line.match(/^#{1,6}\s+(.*)$/);
    if (heading) { root.append(el("h3", {}, ...inline(heading[1]))); i++; continue; }

    const para = [];
    while (i < lines.length && lines[i].trim() && !lines[i].trim().startsWith("|")
           && !bullet.test(lines[i]) && !numbered.test(lines[i]) && !/^#{1,6}\s/.test(lines[i])) {
      para.push(lines[i++].trim());
    }
    root.append(el("p", {}, ...inline(para.join(" "))));
  }
  return root;
}

// ---------- chat ----------

function scrollDown() {
  window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" });
}

function addMessage(kind, content) {
  const node = el("div", { class: `msg ${kind}` });
  if (content instanceof Node) node.append(content); else node.textContent = content;
  $("thread").append(node);
  scrollDown();
  return node;
}

function setBusy(value) {
  busy = value;
  $("send").disabled = value;
  $("input").disabled = value;
}

async function ask(question) {
  if (busy || !question.trim()) return;
  $("chips").hidden = true;
  addMessage("you", question);
  setBusy(true);
  const status = addMessage("coach", el("div", { class: "status" },
    el("span", { class: "dots" }, el("i"), el("i"), el("i")), el("span", {}, "Thinking")));
  const statusText = status.querySelector(".status span:last-child");

  try {
    const response = await api("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: question, conversation_id: conversationId }),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      status.remove();
      addMessage("error", data.detail || `Error ${response.status}`);
      return;
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf("\n\n")) >= 0) {
        const chunk = buffer.slice(0, cut);
        buffer = buffer.slice(cut + 2);
        const line = chunk.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        const event = JSON.parse(line.slice(6));
        if (event.type === "start") conversationId = event.conversation_id;
        else if (event.type === "status") statusText.textContent = event.text;
        else if (event.type === "answer") {
          status.replaceChildren(renderMarkdown(event.text),
            el("div", { class: "meta" }, `${event.lookups} lookup${event.lookups === 1 ? "" : "s"} · ${event.seconds}s · $${event.cost_usd.toFixed(3)}`));
          for (const entry of event.logged_lifts || []) status.append(liftLogged(entry));
          for (const note of event.proposed_notes || []) status.append(noteProposal(note));
          scrollDown();
        } else if (event.type === "error") {
          status.className = "msg error";
          status.replaceChildren(event.text);
        }
      }
    }
  } catch (err) {
    if (err.message !== "signed out") {
      status.className = "msg error";
      status.replaceChildren("Lost the connection. Try again.");
    }
  } finally {
    setBusy(false);
    $("input").focus();
  }
}

// ---------- lifts ----------

// Lifts are saved as soon as the coach logs them; this card shows exactly
// what was recorded, with Undo in case it misread something.
function liftLogged(entry) {
  const undo = el("button", { type: "button", class: "ghost small" }, "Undo");
  const card = el("div", { class: "note-proposal" },
    el("p", { class: "note-label" }, `Logged for ${entry.date}`),
    el("p", { class: "note-text" }, entry.summary),
    el("div", { class: "goal-actions" }, undo));
  undo.addEventListener("click", async () => {
    undo.disabled = true;
    try {
      const response = await postJson("/api/lifts/undo", { id: entry.id });
      const data = await response.json().catch(() => ({}));
      card.replaceChildren(el("p", { class: "note-label" },
        response.ok ? `Removed: ${entry.summary}` : (data.detail || "Couldn't undo that.")));
    } catch (err) {
      undo.disabled = false;
      if (err.message !== "signed out") card.append(el("p", { class: "note-label" }, "Couldn't reach the server."));
    }
  });
  return card;
}

// ---------- coach notes ----------

// The coach can only suggest a note; it is saved when the athlete taps Save.
function noteProposal(note) {
  const save = el("button", { type: "button", class: "primary" }, "Save");
  const dismiss = el("button", { type: "button", class: "ghost" }, "No thanks");
  const card = el("div", { class: "note-proposal" },
    el("p", { class: "note-label" }, "Save this to your coach notes?"),
    el("p", { class: "note-text" }, note),
    el("div", { class: "goal-actions" }, save, dismiss));
  dismiss.addEventListener("click", () => card.replaceWith());
  save.addEventListener("click", async () => {
    save.disabled = dismiss.disabled = true;
    try {
      const response = await postJson("/api/notes", { note });
      const data = await response.json().catch(() => ({}));
      card.replaceChildren(el("p", { class: "note-label" },
        response.ok ? "Saved to your coach notes. The coach uses it from your next chat." : (data.detail || "Couldn't save the note.")));
    } catch (err) {
      if (err.message !== "signed out") card.replaceChildren(el("p", { class: "note-label" }, "Couldn't reach the server."));
    }
  });
  return card;
}

function showNotes(list) {
  const box = $("notes-list");
  box.replaceChildren();
  if (!list.length) box.append(el("li", { class: "muted" }, "No notes yet."));
  for (const note of list) {
    const drop = el("button", { type: "button", class: "ghost small", "aria-label": "Remove this note" }, "Remove");
    drop.addEventListener("click", async () => {
      if (!window.confirm("Remove this note? The coach will stop using it.")) return;
      const response = await postJson("/api/notes/remove", { note });
      if (response.ok) showNotes((await response.json()).notes);
    });
    box.append(el("li", {}, el("span", {}, note), drop));
  }
}

async function loadNotes() {
  const response = await api("/api/notes");
  if (response.ok) showNotes((await response.json()).notes);
}

// ---------- goals and reminders ----------

const DAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
let pushKey = null;

function postJson(path, body) {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function buildDayBoxes() {
  const box = $("goal-days");
  if (box.childElementCount) return;
  DAY_LABELS.forEach((name, i) => {
    box.append(el("label", { class: "day" },
      el("input", { type: "checkbox", value: String(i) }), name));
  });
}

async function loadGoals() {
  buildDayBoxes();
  const response = await api("/api/profile");
  if (!response.ok) { $("goals-status").textContent = "Couldn't load your goals."; return; }
  const data = await response.json();
  const p = data.profile;
  pushKey = data.push_public_key;
  $("goal-weight").value = p.target_weight_lb ?? "";
  $("goal-date").value = p.target_date ?? "";
  $("goal-cut-start").value = p.cut_start ?? "";
  $("goal-time").value = p.reminder_time;
  $("goal-reminders").checked = p.reminders;
  $("goal-briefing-time").value = p.briefing_time;
  $("goal-briefing").checked = p.briefing;
  for (const box of $("goal-days").querySelectorAll("input")) {
    box.checked = p.weigh_in_days.includes(Number(box.value));
  }
  await showPushState();
}

async function saveGoals(event) {
  event.preventDefault();
  const status = $("goals-status");
  const body = {
    target_weight_lb: $("goal-weight").value === "" ? null : Number($("goal-weight").value),
    target_date: $("goal-date").value || null,
    cut_start: $("goal-cut-start").value || null,
    weigh_in_days: [...$("goal-days").querySelectorAll("input:checked")].map((b) => Number(b.value)),
    reminder_time: $("goal-time").value,
    reminders: $("goal-reminders").checked,
    briefing_time: $("goal-briefing-time").value,
    briefing: $("goal-briefing").checked,
  };
  status.textContent = "Saving and recalculating…";
  $("goals-save").disabled = true;
  try {
    const response = await postJson("/api/profile", body);
    const data = await response.json().catch(() => ({}));
    status.textContent = response.ok ? "Saved." : (data.detail || "Couldn't save.");
    if (response.ok) loadToday();
  } catch (err) {
    if (err.message !== "signed out") status.textContent = "Couldn't reach the server.";
  } finally {
    $("goals-save").disabled = false;
  }
}

// ----- notifications -----

function pushSupported() {
  return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
}

function keyBytes(base64url) {
  const pad = "=".repeat((4 - (base64url.length % 4)) % 4);
  const raw = atob((base64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

async function currentSubscription() {
  if (!pushSupported()) return null;
  const reg = await navigator.serviceWorker.getRegistration("/");
  return reg ? reg.pushManager.getSubscription() : null;
}

async function showPushState() {
  const status = $("push-status");
  const enable = $("push-enable");
  const test = $("push-test");
  test.hidden = true;
  enable.hidden = false;
  if (!pushSupported()) {
    const ios = /iPhone|iPad|iPod/.test(navigator.userAgent);
    status.textContent = ios
      ? "On iPhone, open Tri-Trainer from its home-screen icon to turn on notifications."
      : "This browser can't receive notifications.";
    enable.hidden = true;
    return;
  }
  const sub = await currentSubscription();
  if (sub) {
    status.textContent = "On. Weigh-in reminders come to this phone.";
    enable.textContent = "Turn off";
    test.hidden = false;
  } else if (Notification.permission === "denied") {
    status.textContent = "Blocked. Allow notifications for Tri-Trainer in your phone's settings, then come back.";
    enable.hidden = true;
  } else {
    status.textContent = "Off. Turn on to get weigh-in reminders.";
    enable.textContent = "Turn on";
  }
}

async function togglePush() {
  const status = $("push-status");
  try {
    const existing = await currentSubscription();
    if (existing) {
      await postJson("/api/push/unsubscribe", { endpoint: existing.endpoint });
      await existing.unsubscribe();
    } else {
      // Must run straight from the tap: phones only ask for permission then.
      const permission = await Notification.requestPermission();
      if (permission !== "granted") { await showPushState(); return; }
      const reg = await navigator.serviceWorker.register("/sw.js");
      await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(pushKey) });
      const response = await postJson("/api/push/subscribe", sub.toJSON());
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        await sub.unsubscribe();
        status.textContent = data.detail || "Couldn't turn notifications on.";
        return;
      }
    }
    await showPushState();
  } catch (err) {
    if (err.message !== "signed out") status.textContent = `Couldn't change notifications: ${err.message}`;
  }
}

async function testPush() {
  const status = $("push-status");
  status.textContent = "Sending…";
  const response = await postJson("/api/push/test", {});
  const data = await response.json().catch(() => ({}));
  status.textContent = data.ok ? "Sent. It should arrive in a few seconds." : "Nothing was delivered. Try turning notifications off and on.";
}

function autoGrow() {
  const input = $("input");
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 140) + "px";
}

document.addEventListener("DOMContentLoaded", () => {
  loadToday();
  setInterval(loadToday, 5 * 60 * 1000);
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

  $("goals-toggle").addEventListener("click", () => {
    const panel = $("goals");
    panel.hidden = !panel.hidden;
    $("goals-toggle").setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) {
      $("goals-status").textContent = "";
      loadGoals().catch(() => {});
      loadNotes().catch(() => {});
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  });
  $("goals").addEventListener("submit", saveGoals);
  // An installed app is resumed, not reloaded: refresh when it comes back.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && !busy) loadToday();
  });
  $("push-enable").addEventListener("click", togglePush);
  $("push-test").addEventListener("click", testPush);

  $("composer").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = $("input").value;
    $("input").value = "";
    autoGrow();
    ask(text);
  });
  $("input").addEventListener("input", autoGrow);
  $("input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      $("composer").requestSubmit();
    }
  });
  for (const chip of document.querySelectorAll(".chip")) {
    chip.addEventListener("click", () => ask(chip.textContent));
  }
  $("new-chat").addEventListener("click", async () => {
    if (busy) return;
    const old = conversationId;
    conversationId = null;
    $("thread").replaceChildren();
    $("chips").hidden = false;
    await api("/api/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ conversation_id: old }),
    }).catch(() => {});
  });
});
