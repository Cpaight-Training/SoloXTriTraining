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
  loadPlanToday();
  loadRecap();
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
  $("goal-recap-time").value = p.recap_time;
  $("goal-recap").checked = p.recap;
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
    recap_time: $("goal-recap-time").value,
    recap: $("goal-recap").checked,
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

// ---------- shared: dates and sessions ----------

const DISCIPLINE_NAMES = { swim: "Swim", bike: "Bike", run: "Run", strength: "Lift", basketball: "Basketball" };
const DISCIPLINE_ORDER = ["swim", "bike", "run", "strength", "basketball"];

function isoDay(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function parseDay(iso) {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d);
}

function addDays(d, n) {
  const out = new Date(d);
  out.setDate(out.getDate() + n);
  return out;
}

function longDate(iso) {
  return parseDay(iso).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

function duration(hours) {
  const mins = Math.round(hours * 60);
  if (mins < 60) return `${mins} min`;
  const h = Math.floor(mins / 60), m = mins % 60;
  return m ? `${h} h ${m} min` : `${h} h`;
}

function sessionLabel(p) {
  return `${DISCIPLINE_NAMES[p.discipline] || p.discipline} · ${p.session}`;
}

// The sessions for one calendar day, planned and done, as a list. A planned
// session gets a tick once Garmin (or the lift log) shows that discipline,
// and opens to the workout itself: the steps with watts, heart rate, metres.
function sessionList(day) {
  const doneKinds = new Set(day.done.map((a) => a.discipline));
  if (day.lifts.length) doneKinds.add("strength");
  const list = el("ul", { class: "sessions" });
  for (const p of day.planned) {
    const done = doneKinds.has(p.discipline);
    const label = p.discipline === "strength" && day.lift_day ? `Lift · ${day.lift_day}` : sessionLabel(p);
    const w = p.workout || {};
    const row = [
      el("i", { class: `dot ${p.discipline}${done ? "" : " planned"}` }),
      el("span", { class: "what" }, label, w.summary ? el("small", {}, w.summary) : null),
      el("span", { class: "len" }, duration(p.hours)),
      done ? el("span", { class: "tick", "aria-label": "done" }, "✓") : null,
    ];
    if (!w.steps || !w.steps.length) { list.append(el("li", {}, ...row)); continue; }
    const steps = el(p.discipline === "strength" ? "ul" : "ol", { class: "steps" },
      ...w.steps.map((step) => el("li", {}, step)));
    const notes = (w.notes || []).map((n) => el("p", { class: "step-note" }, n));
    list.append(el("li", { class: "has-workout" },
      el("details", {}, el("summary", {}, ...row), steps, ...notes)));
  }
  for (const a of day.done) {
    const bits = [`${a.minutes} min`];
    if (a.distance_km) bits.push(a.discipline === "swim" ? `${Math.round(a.distance_km * 1000)} m` : `${a.distance_km.toFixed(1)} km`);
    list.append(el("li", {},
      el("i", { class: `dot ${a.discipline}` }),
      el("span", { class: "what" }, a.name || DISCIPLINE_NAMES[a.discipline] || a.discipline,
        el("small", {}, `Done · ${bits.join(" · ")}`)),
      a.load !== null && a.load !== undefined ? el("span", { class: "len" }, `load ${Math.round(a.load)}`) : null));
  }
  if (!day.planned.length && !day.done.length && !day.is_race) {
    list.append(el("li", { class: "muted" }, "Rest day"));
  }
  return list;
}

// ---------- tabs ----------

const VIEWS = ["today", "calendar", "workout", "coach"];
let currentView = "today";

function showView(name, { push = true } = {}) {
  if (!VIEWS.includes(name)) name = "today";
  currentView = name;
  for (const v of VIEWS) $(`view-${v}`).hidden = v !== name;
  for (const b of document.querySelectorAll(".tabbar button")) {
    if (b.dataset.tab === name) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  }
  $("composer").hidden = name !== "coach";
  $("new-chat").hidden = name !== "coach";
  $("goals-toggle").hidden = name !== "today";
  document.body.classList.toggle("coach-view", name === "coach");
  if (push && location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
  window.scrollTo({ top: 0 });
  if (name === "today") loadToday();
  if (name === "calendar") loadCalendar();
  if (name === "workout") loadWorkout();
  if (name === "coach") $("input").focus({ preventScroll: true });
}

// ---------- today's plan (top of the Today tab) ----------

async function loadPlanToday() {
  const card = $("plan-today");
  const today = isoDay(new Date());
  const tomorrow = isoDay(addDays(new Date(), 1));
  try {
    const response = await api(`/api/calendar?start=${today}&end=${tomorrow}`);
    if (!response.ok) { card.hidden = true; return; }
    const [day, next] = (await response.json()).days;
    card.replaceChildren(el("h2", {}, day.is_race ? "Race day" : "Today's plan"), sessionList(day));
    if (day.lift_day && !day.lifts.length) {
      const start = el("button", { type: "button", class: "primary" }, `Start ${day.lift_day}`);
      start.addEventListener("click", () => openWorkout(today, day.lift_day));
      card.append(el("div", { class: "goal-actions" }, start));
    }
    if (next) {
      card.append(el("h3", { class: "tomorrow" }, `Tomorrow · ${longDate(next.date)}`), sessionList(next));
    }
    card.hidden = false;
  } catch {
    card.hidden = true;
  }
}

// ---------- the week review (Sunday evening to Wednesday) ----------

const CHANGE_MARKS = { up: "▲", same: "=", down: "▼" };

function recapDetail(r) {
  const box = el("div", { class: "recap-detail" });
  const rows = DISCIPLINE_ORDER.filter((k) => r.hours[k]).map((k) =>
    el("tr", {}, el("td", {}, DISCIPLINE_NAMES[k]), el("td", {}, `${r.hours[k][1]} h`), el("td", { class: "muted" }, `of ${r.hours[k][0]} h`)));
  if (rows.length) box.append(el("h3", {}, "Hours"), el("table", { class: "recap-hours" }, ...rows));
  if (r.missed.length) box.append(el("h3", {}, "Missed"), el("ul", {}, ...r.missed.map((m) => el("li", {}, m))));
  if (r.lifts.length) {
    // Only what moved or stalled; the rest is a count.
    const notable = r.lifts.filter((x) => x.stalled || x.change === "up" || x.change === "down");
    const rest = r.lifts.length - notable.length;
    const items = notable.map((x) =>
      el("li", {}, el("span", { class: `chg ${x.change || ""}` }, CHANGE_MARKS[x.change] || "·"), ` ${x.name} ${x.top}`,
        x.stalled ? el("small", {}, " · no progress in 3 sessions: time to change the rep range") : null));
    const firstWeek = r.lifts.every((x) => x.change === null);
    const note = firstWeek ? `${r.lifts.length} exercises logged. Progress shows from next week.`
      : rest ? `${rest} other${rest > 1 ? "s" : ""} held steady.` : null;
    box.append(el("h3", {}, "Lifts"));
    if (items.length) box.append(el("ul", { class: "recap-lifts" }, ...items));
    if (note) box.append(el("p", { class: "muted" }, note));
  }
  const ready = ["green", "amber", "red"].filter((k) => r.readiness[k]).map((k) => `${r.readiness[k]} ${k}`);
  const body = [];
  if (ready.length) body.push(`Readiness: ${ready.join(", ")} days.`);
  if (r.weight) {
    const ch = r.weight.change_lb;
    body.push(`Weight trend ${r.weight.trend_lb} lb${ch === null || ch === undefined ? "" : ` (${ch > 0 ? "+" : ""}${ch} this week)`}.`);
  }
  if (body.length) box.append(el("p", {}, body.join(" ")));
  const n = r.next || {};
  if (n.week) {
    const kind = [n.phase, n.week_type !== "build" ? n.week_type : null].filter(Boolean).join(", ");
    box.append(el("h3", {}, `Next week · week ${n.week}`),
      el("p", {}, `${kind}. ${n.sessions} sessions, ${n.hours} h.${n.note ? ` ${n.note}.` : ""}`));
    if (n.key.length) box.append(el("ul", {}, ...n.key.map((k) => el("li", {}, k))));
  }
  return box;
}

async function loadRecap() {
  const card = $("recap-card");
  try {
    const response = await api("/api/recap");
    const r = response.ok ? (await response.json()).recap : null;
    if (!r) { card.hidden = true; return; }
    const title = r.week ? `Week ${r.week} review` : "Week review";
    card.replaceChildren(el("h2", {}, title), el("p", { class: "recap-lead" }, r.push));
    if (r.coach) card.append(el("p", { class: "recap-coach" }, r.coach));
    card.append(el("details", {}, el("summary", {}, "Full review"), recapDetail(r)));
    card.hidden = false;
  } catch {
    card.hidden = true;
  }
}

// ---------- calendar ----------

let calMonth = (() => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), 1); })();
let calSelected = isoDay(new Date());
let calDays = {};

function dayDots(day, todayIso) {
  const done = new Set(day.done.map((a) => a.discipline));
  if (day.lifts.length) done.add("strength");
  const planned = new Set(day.planned.map((p) => p.discipline));
  const row = el("span", { class: "dots-row" });
  for (const kind of DISCIPLINE_ORDER) {
    if (done.has(kind)) row.append(el("i", { class: `dot ${kind}` }));
    else if (planned.has(kind)) row.append(el("i", { class: `dot planned ${kind}${day.date < todayIso ? " missed" : ""}` }));
  }
  return row;
}

function renderCalendar(data) {
  const grid = $("cal-grid");
  grid.replaceChildren(...["M", "T", "W", "T", "F", "S", "S"].map((d) => el("div", { class: "dow" }, d)));
  calDays = {};
  for (const day of data.days) {
    calDays[day.date] = day;
    const d = parseDay(day.date);
    const classes = ["cal-cell"];
    if (d.getMonth() !== calMonth.getMonth()) classes.push("out");
    if (day.week_type === "deload") classes.push("deload");
    if (day.date === data.today) classes.push("today");
    if (day.date === calSelected) classes.push("selected");
    const cell = el("button", { type: "button", class: classes.join(" "), "aria-label": longDate(day.date) },
      el("span", {}, String(d.getDate())),
      day.is_race ? el("span", { class: "race" }, "RACE") : dayDots(day, data.today));
    cell.addEventListener("click", () => {
      calSelected = day.date;
      for (const c of grid.querySelectorAll(".cal-cell.selected")) c.classList.remove("selected");
      cell.classList.add("selected");
      renderCalDay(day, data.today);
    });
    grid.append(cell);
  }
  $("cal-title").textContent = calMonth.toLocaleDateString(undefined, { month: "long", year: "numeric" });
  renderCalDay(calDays[calSelected] || data.days.find((x) => x.date === data.today) || data.days[0], data.today);
}

function renderCalDay(day, todayIso) {
  const box = $("cal-day");
  if (!day) { box.replaceChildren(); return; }
  const week = day.week ? [`Plan week ${day.week}`, day.phase, day.week_type !== "build" ? day.week_type : null, day.week_note]
    .filter(Boolean).join(" · ") : "";
  box.replaceChildren(el("h2", {}, day.is_race ? `${longDate(day.date)} · Race day` : longDate(day.date)),
    el("p", { class: "week-line" }, week || " "), sessionList(day));
  for (const entry of day.lifts) {
    box.append(el("p", { class: "lift-log" }, el("strong", {}, entry.day ? `${entry.day}: ` : "Lifts: "), entry.summary));
  }
  if (day.lift_day && !day.lifts.length) {
    const label = day.date > todayIso ? `Preview ${day.lift_day}` : `Open ${day.lift_day}`;
    const open = el("button", { type: "button", class: day.date > todayIso ? "ghost" : "primary" }, label);
    open.addEventListener("click", () => openWorkout(day.date, day.lift_day));
    box.append(el("div", { class: "goal-actions" }, open));
  }
}

async function loadCalendar() {
  // Whole weeks, Monday first, covering the month.
  const first = addDays(calMonth, -((calMonth.getDay() + 6) % 7));
  const lastOfMonth = new Date(calMonth.getFullYear(), calMonth.getMonth() + 1, 0);
  const last = addDays(lastOfMonth, (7 - lastOfMonth.getDay()) % 7);
  try {
    const response = await api(`/api/calendar?start=${isoDay(first)}&end=${isoDay(last)}`);
    const data = await response.json();
    if (!response.ok) { $("cal-day").replaceChildren(el("p", { class: "muted" }, data.detail || "Couldn't load the calendar.")); return; }
    renderCalendar(data);
  } catch (err) {
    if (err.message !== "signed out") $("cal-day").replaceChildren(el("p", { class: "muted" }, "Couldn't reach the server."));
  }
}

function moveMonth(step) {
  calMonth = new Date(calMonth.getFullYear(), calMonth.getMonth() + step, 1);
  const today = new Date();
  calSelected = calMonth.getMonth() === today.getMonth() && calMonth.getFullYear() === today.getFullYear()
    ? isoDay(today) : isoDay(calMonth);
  loadCalendar();
}

// ---------- workout ----------

// One split day, filled in set by set. Every change is saved as a draft on
// the server, so locking the phone between sets loses nothing; Finish logs
// it and shows next session's targets.
let wk = null;            // the server's workout payload
let wkState = null;       // {name: {done, sets: [{weight_lb, reps}]}}
let wkWant = { date: null, day: null };
let wkSaveTimer = null;

function openWorkout(dateIso, day) {
  wkWant = { date: dateIso, day };
  showView("workout");
}

function targetSets(ex) {
  const n = ex.next;
  if (!n) return [{ tag: "Set 1", weight: "", reps: "" }];
  const rows = [{ tag: "Top", weight: n.top_set.weight_lb, reps: n.top_set.reps }];
  if (n.backoff_set) rows.push({ tag: "Back-off", weight: n.backoff_set.weight_lb, reps: n.backoff_set.reps });
  return rows;
}

function initialState(data) {
  const state = {};
  const draft = data.draft ? Object.fromEntries(data.draft.exercises.map((e) => [e.name, e])) : {};
  for (const ex of data.exercises) {
    if (ex.untracked) { state[ex.name] = { done: Boolean(draft[ex.name] && draft[ex.name].done), sets: [] }; continue; }
    if (draft[ex.name] && draft[ex.name].sets.length) {
      state[ex.name] = { done: false, sets: draft[ex.name].sets.map((s) => ({ weight_lb: s.weight_lb ?? "", reps: s.reps ?? "" })) };
    } else {
      // Start with the target weights filled in; only the reps are left to type.
      state[ex.name] = { done: false, sets: targetSets(ex).map((t) => ({ weight_lb: t.weight, reps: "" })) };
    }
  }
  return state;
}

function hasTyped() {
  return wkState && Object.values(wkState).some((e) => e.done || e.sets.some((s) => s.reps !== "" && s.reps !== null));
}

function draftBody() {
  return {
    date: wk.date,
    day: wk.day,
    exercises: Object.entries(wkState).map(([name, e]) => ({ name, done: e.done, sets: e.sets })),
  };
}

function scheduleSave() {
  if (!wk || !wk.can_log) return;
  clearTimeout(wkSaveTimer);
  const status = $("wk-status");
  if (status) status.textContent = "Saving…";
  wkSaveTimer = setTimeout(async () => {
    try {
      const response = await postJson("/api/workout/draft", draftBody());
      if (status) status.textContent = response.ok ? "Saved" : "Not saved";
    } catch {
      if (status) status.textContent = "Offline";
    }
  }, 700);
}

function setRow(ex, state, i, rows) {
  const s = state.sets[i];
  const t = targetSets(ex)[i];
  const tag = t ? t.tag : `Set ${i + 1}`;
  const weight = el("input", { type: "text", inputmode: "decimal", placeholder: t && t.weight !== "" ? String(t.weight) : "lb",
    "aria-label": `${ex.name} ${tag} weight in pounds`, value: s.weight_lb === "" || s.weight_lb === null ? "" : String(s.weight_lb) });
  const reps = el("input", { type: "text", inputmode: "numeric", placeholder: t && t.reps ? String(t.reps) : "reps",
    "aria-label": `${ex.name} ${tag} reps`, value: s.reps === "" || s.reps === null ? "" : String(s.reps) });
  if (!wk.can_log) { weight.disabled = true; reps.disabled = true; }
  const row = el("div", { class: "set-row" }, el("span", { class: "tag" }, tag), weight, el("span", { class: "x" }, "lb ×"), reps);
  const mark = () => row.classList.toggle("complete", weight.value !== "" && reps.value !== "");
  mark();
  weight.addEventListener("input", () => { s.weight_lb = weight.value.trim(); mark(); scheduleSave(); });
  reps.addEventListener("input", () => { s.reps = reps.value.trim(); mark(); scheduleSave(); });
  if (i >= targetSets(ex).length && wk.can_log) {
    const remove = el("button", { type: "button", class: "remove", "aria-label": `Remove ${tag}` }, "×");
    remove.addEventListener("click", () => { state.sets.splice(i, 1); renderSetRows(ex, state, rows); scheduleSave(); });
    row.append(remove);
  } else {
    row.append(el("span"));
  }
  return row;
}

function renderSetRows(ex, state, rows) {
  rows.replaceChildren(...state.sets.map((_, i) => setRow(ex, state, i, rows)));
}

function exerciseCard(ex) {
  const state = wkState[ex.name];
  if (ex.untracked) {
    const box = el("input", { type: "checkbox", "aria-label": `${ex.name} done` });
    box.checked = state.done;
    box.disabled = !wk.can_log;
    box.addEventListener("change", () => { state.done = box.checked; scheduleSave(); });
    return el("div", { class: "card ex untracked" },
      el("div", { class: "grow" }, el("h3", {}, ex.name), ex.note ? el("p", { class: "why" }, ex.note) : null),
      box);
  }
  const card = el("div", { class: "card ex" }, el("h3", {}, ex.name));
  const last = (ex.last_sessions || []).slice(-1)[0];
  if (last) card.append(el("p", { class: "last" }, `Last: ${last.sets.replace(/x/g, " × ")} (${fmtDate(last.date)})`));
  if (ex.next) {
    const n = ex.next;
    let target = `Top ${n.top_set.weight_lb} × ${n.top_set.reps}`;
    if (n.backoff_set) target += ` · Back-off ${n.backoff_set.weight_lb} × ${n.backoff_set.reps}`;
    card.append(el("p", { class: "target" }, target), el("p", { class: "why" }, `${n.why}; ${n.top_set.effort}`));
  } else {
    card.append(el("p", { class: "why" }, "First time logging this one: pick a weight you can do 4–6 times. It sets the start."));
  }
  if (ex.note) card.append(el("p", { class: "why" }, ex.note));
  const rows = el("div", { class: "set-rows" });
  renderSetRows(ex, state, rows);
  card.append(rows);
  if (wk.can_log) {
    const add = el("button", { type: "button", class: "ghost small add-set" }, "+ Add set");
    add.addEventListener("click", () => {
      const prev = state.sets[state.sets.length - 1];
      state.sets.push({ weight_lb: prev ? prev.weight_lb : "", reps: "" });
      renderSetRows(ex, state, rows);
      scheduleSave();
    });
    card.append(add);
  }
  return card;
}

function renderWorkout() {
  const box = $("workout");
  const todayIso = wk.today;
  const when = wk.date === todayIso ? `Today · ${longDate(wk.date)}` : longDate(wk.date);
  const head = el("div", { class: "card wk-head" }, el("h2", {}, wk.day), el("p", { class: "when" },
    when + (wk.scheduled_day && wk.scheduled_day !== wk.day ? ` · scheduled: ${wk.scheduled_day}` : "")));
  const seg = el("div", { class: "seg", role: "group", "aria-label": "Split day" });
  for (const name of wk.split_days) {
    const b = el("button", { type: "button", "aria-pressed": String(name === wk.day) }, name);
    b.addEventListener("click", () => {
      if (name === wk.day) return;
      if (hasTyped() && !window.confirm(`Switch to ${name}? What you typed for ${wk.day} will be lost.`)) return;
      wkWant = { date: wk.date, day: name };
      loadWorkout();
    });
    seg.append(b);
  }
  head.append(seg);
  if (wk.deload_week) head.append(el("p", { class: "banner deload" }, "Deload week: one lighter top set, stop 3–4 reps short of failure, no back-off."));
  if (!wk.can_log) head.append(el("p", { class: "banner info" }, `Preview. You can log this on ${longDate(wk.date)}.`));
  for (const entry of wk.logged) {
    const undo = el("button", { type: "button", class: "ghost small" }, "Undo");
    const line = el("p", { class: "banner info" }, `Already logged${entry.day ? ` (${entry.day})` : ""}: ${entry.summary} `, undo);
    undo.addEventListener("click", async () => {
      if (!window.confirm("Remove this logged session?")) return;
      const response = await postJson("/api/lifts/undo", { id: entry.id });
      if (response.ok) loadWorkout();
    });
    head.append(line);
  }

  const parts = [head, ...wk.exercises.map(exerciseCard)];
  if (wk.can_log) {
    const finish = el("button", { type: "button", class: "primary" }, "Finish workout");
    const status = el("span", { class: "hint", id: "wk-status", role: "status" }, wk.draft ? "Draft restored" : "");
    finish.addEventListener("click", () => finishWorkout(finish));
    parts.push(el("div", { class: "card wk-foot" }, status, finish));
  }
  box.replaceChildren(el("div", { class: "wk" }, ...parts));
}

async function finishWorkout(button) {
  const done = Object.values(wkState).some((e) => e.sets.some((s) => s.weight_lb !== "" && s.reps !== "" && s.reps !== null));
  if (!done) { window.alert("Enter the reps for at least one set first."); return; }
  if (!window.confirm(`Log ${wk.day} for ${longDate(wk.date)}? Sets without reps are left out.`)) return;
  button.disabled = true;
  clearTimeout(wkSaveTimer);
  try {
    const response = await postJson("/api/workout/finish", draftBody());
    const data = await response.json().catch(() => ({}));
    if (!response.ok) { window.alert(data.detail || "Couldn't log the workout."); button.disabled = false; return; }
    renderFinished(data);
  } catch (err) {
    button.disabled = false;
    if (err.message !== "signed out") window.alert("Couldn't reach the server. Your sets are still saved here; try again.");
  }
}

function renderFinished(data) {
  const e = data.entry;
  const undo = el("button", { type: "button", class: "ghost small" }, "Undo");
  const back = el("button", { type: "button", class: "primary" }, "Done");
  const next = el("ul", { class: "next" });
  for (const ex of data.next.exercises) {
    if (ex.untracked || !ex.next) continue;
    let line = `${ex.next.top_set.weight_lb} × ${ex.next.top_set.reps}`;
    if (ex.next.backoff_set) line += `, then ${ex.next.backoff_set.weight_lb} × ${ex.next.backoff_set.reps}`;
    next.append(el("li", {}, `${ex.name}: `, el("b", {}, line)));
  }
  const when = data.next_date ? `Next ${e.day}: ${longDate(data.next_date)}` : `Next ${e.day}`;
  const card = el("div", { class: "card wk-done" },
    el("h2", {}, `Logged ${e.day} · ${longDate(e.date)}`),
    el("p", { class: "reason" }, e.summary),
    el("p", { class: "section-title" }, when),
    next,
    el("div", { class: "goal-actions" }, back, undo));
  back.addEventListener("click", () => showView("today"));
  undo.addEventListener("click", async () => {
    undo.disabled = true;
    const response = await postJson("/api/lifts/undo", { id: e.id });
    if (response.ok) { wkWant = { date: e.date, day: e.day }; loadWorkout(); } else undo.disabled = false;
  });
  $("workout").replaceChildren(card);
  window.scrollTo({ top: 0 });
}

async function loadWorkout() {
  const params = new URLSearchParams();
  if (wkWant.date) params.set("date", wkWant.date);
  if (wkWant.day) params.set("day", wkWant.day);
  try {
    const response = await api(`/api/workout?${params}`);
    const data = await response.json();
    if (!response.ok) { $("workout").replaceChildren(el("div", { class: "card" }, el("p", { class: "muted" }, data.detail || "Couldn't load the workout."))); return; }
    wk = data;
    wkState = initialState(data);
    wkWant = { date: data.date, day: data.day };
    renderWorkout();
  } catch (err) {
    if (err.message !== "signed out") $("workout").replaceChildren(el("div", { class: "card" }, el("p", { class: "muted" }, "Couldn't reach the server.")));
  }
}

function autoGrow() {
  const input = $("input");
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 140) + "px";
}

document.addEventListener("DOMContentLoaded", () => {
  for (const b of document.querySelectorAll(".tabbar button")) {
    b.addEventListener("click", () => {
      // The Workout tab opens today's session; the calendar picks other days.
      if (b.dataset.tab === "workout") wkWant = { date: null, day: null };
      showView(b.dataset.tab);
    });
  }
  $("cal-prev").addEventListener("click", () => moveMonth(-1));
  $("cal-next").addEventListener("click", () => moveMonth(1));
  showView(location.hash.slice(1) || "today", { push: false });
  if (currentView !== "today") loadToday();  // the header's race countdown
  setInterval(() => { if (currentView === "today") loadToday(); }, 5 * 60 * 1000);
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
    if (document.visibilityState !== "visible" || busy) return;
    if (currentView === "today") loadToday();
    if (currentView === "calendar") loadCalendar();
    // The workout screen keeps what's on it: reloading could drop a set
    // typed in the last second before the draft saved.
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
