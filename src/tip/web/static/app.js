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

async function loadToday() {
  try {
    const response = await api("/api/today");
    const data = await response.json();
    if (!response.ok) {
      $("today").replaceChildren(el("p", { class: "muted" }, data.detail || "Couldn't load today's numbers."));
      return;
    }
    renderToday(data);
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

function autoGrow() {
  const input = $("input");
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 140) + "px";
}

document.addEventListener("DOMContentLoaded", () => {
  loadToday();
  setInterval(loadToday, 5 * 60 * 1000);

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
