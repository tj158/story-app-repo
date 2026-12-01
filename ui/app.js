const $ = (id) => document.getElementById(id);
let currentId = null;
let source = null;
let lastRenderedSeq = 0;
let workingRoles = new Set();
let knownRoles = new Set(["plot", "character", "dialogue", "critic"]);

const ROLE_NAMES = {
  plot: "Plot",
  character: "Character",
  dialogue: "Dialogue",
  critic: "Critic",
};

function showError(message) {
  const el = $("page-error");
  if (!message) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = message;
  el.classList.remove("hidden");
}

function friendlyError(err) {
  const raw = String(err && err.message ? err.message : err || "");
  if (/failed to fetch|networkerror|load failed/i.test(raw)) {
    return "Couldn't reach the app. Check your connection and try again.";
  }
  if (/not found/i.test(raw)) {
    return "We couldn't find that story. It may have been removed.";
  }
  if (/premise is required/i.test(raw)) {
    return "Please write a short story idea before creating the story.";
  }
  if (/no orchestrator leader/i.test(raw)) {
    return "The orchestrator hasn't elected a leader yet. Wait a moment and try again.";
  }
  return raw || "Something went wrong. Please try again.";
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch {}
    if (typeof detail !== "string") detail = JSON.stringify(detail);
    throw new Error(detail);
  }
  if (res.status === 204) return null;
  return res.json();
}

function roleList(agents) {
  const seen = [];
  for (const a of agents || []) {
    if (a.role && !seen.includes(a.role)) seen.push(a.role);
  }
  if (!seen.length) return "";
  if (seen.length === 1) return seen[0];
  if (seen.length === 2) return `${seen[0]} and ${seen[1]}`;
  return `${seen.slice(0, -1).join(", ")} and ${seen[seen.length - 1]}`;
}

function shortPod(name) {
  if (!name) return "";
  return String(name).split("-").slice(0, 2).join("-");
}

function friendlyRole(role) {
  return ROLE_NAMES[role] || (role ? role[0].toUpperCase() + role.slice(1) : "A collaborator");
}

function padChapter(n) {
  const num = Math.max(0, Number(n) || 0);
  return String(num).padStart(2, "0");
}

function firstSentence(text) {
  const raw = String(text || "").trim();
  if (!raw) return "";
  const match = raw.match(/[.!?]["']?(?:\s|$)/);
  if (!match) return raw;
  return raw.slice(0, match.index + match[0].trim().length).trim();
}

function restAfterSentence(text, sentence) {
  const raw = String(text || "").trim();
  if (!sentence || !raw.startsWith(sentence)) {
    const idx = raw.indexOf(sentence);
    if (idx !== 0) return raw;
  }
  return raw.slice(sentence.length).trim();
}

function deriveTitle(meta) {
  const title = (meta && meta.title ? String(meta.title) : "").trim();
  if (title && !/^untitled story$/i.test(title)) return title;
  const premise = (meta && meta.premise ? String(meta.premise) : "").trim();
  if (!premise) return "Untitled story";
  const words = firstSentence(premise).replace(/[.!?]$/, "").split(/\s+/).slice(0, 6);
  return words.join(" ");
}

function deriveSubtitle(meta) {
  const premise = (meta && meta.premise ? String(meta.premise).trim() : "");
  if (premise) return premise;
  const brief = meta && meta.constraints && (meta.constraints.goals || meta.constraints.notes);
  return brief ? String(brief).trim() : "";
}

function deriveBeat(content, seq) {
  const sentence = firstSentence(content).replace(/[.!?]$/, "").replace(/^["“]+|["”]+$/g, "");
  if (!sentence) return `Chapter ${padChapter(seq)}`;
  const words = sentence.split(/\s+/);
  if (words.length <= 10) return sentence;
  let n = 8;
  while (n < words.length && /^(and|or|the|a|an|of|to|with)$/i.test(words[n - 1])) n += 1;
  return words.slice(0, n).join(" ");
}

function setWorking(on, roles) {
  const el = $("live-note");
  el.classList.toggle("is-working", Boolean(on));
  if (roles) {
    workingRoles = new Set(roles);
  } else if (on) {
    workingRoles = new Set(["plot", "character", "dialogue", "critic"]);
  } else {
    workingRoles = new Set();
  }
  paintCollaborators();
}

function paintCollaborators() {
  const list = $("collaborators");
  if (!list) return;
  for (const li of list.querySelectorAll("[data-role]")) {
    const role = li.getAttribute("data-role");
    li.classList.toggle("is-online", knownRoles.has(role));
    li.classList.toggle("is-working", workingRoles.has(role));
  }
}

async function refreshStatus() {
  try {
    const s = await api("/api/status");
    if (s.leader) {
      $("st-leader").textContent = `${shortPod(s.leader)} is leading the orchestrator.`;
    } else {
      $("st-leader").textContent = "No orchestrator leader just now.";
    }
    const agents = s.agents || [];
    knownRoles = new Set(agents.map((a) => a.role).filter(Boolean));
    if (!agents.length) {
      $("st-agents").textContent = "No agents are online yet.";
    } else {
      $("st-agents").textContent = `${agents.length} agent${agents.length === 1 ? " is" : "s are"} online: ${roleList(agents)}.`;
    }
    paintCollaborators();
    const used = Number(s.llm.daily_successes ?? s.llm.daily_count ?? 0);
    const cap = Number(s.llm.daily_cap ?? 0);
    const left = Math.max(cap - used, 0);
    if (s.llm.mock_forced) {
      $("st-llm").textContent = "Gemini is switched off; agents will use stand-in text.";
    } else if (cap) {
      $("st-llm").textContent = `${left} of ${cap} Gemini calls left today.`;
    } else {
      $("st-llm").textContent = "Gemini limit isn't available.";
    }
  } catch (err) {
    $("st-leader").textContent = "Couldn't reach the cluster status endpoint.";
    $("st-agents").textContent = "Agent list is unavailable right now.";
    $("st-llm").textContent = "Couldn't read the Gemini limit.";
  }
}

function recentStories(stories, selectId) {
  const openId = selectId || currentId;
  const sorted = stories.slice().sort((a, b) => {
    const ta = Date.parse(a.updated_at || a.created_at || 0) || 0;
    const tb = Date.parse(b.updated_at || b.created_at || 0) || 0;
    return tb - ta;
  });
  const shown = sorted.slice(0, 10);
  if (openId && !shown.some((s) => s.id === openId)) {
    const current = sorted.find((s) => s.id === openId);
    if (current) {
      if (shown.length === 10) shown[9] = current;
      else shown.push(current);
    }
  }
  return shown;
}

async function refreshList(selectId) {
  let stories = [];
  try {
    stories = await api("/api/stories");
    showError("");
  } catch (err) {
    showError(friendlyError(err));
    return;
  }
  const nav = $("story-list");
  nav.innerHTML = "";
  $("story-list-empty").classList.toggle("hidden", stories.length > 0);
  for (const s of recentStories(stories, selectId)) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = deriveTitle(s) || "Untitled story";
    b.className = s.id === (selectId || currentId) ? "active" : "";
    b.addEventListener("click", () => openStory(s.id));
    nav.appendChild(b);
  }
}


const DEFAULT_STORY = {
  title: "The Missing Survey Report",
  premise: "Six university students are working together on a group project involving a land survey. Two surveyors were assigned to complete the survey, but the work is running late. One surveyor has submitted their information, while the other needs to update their survey details. As the deadline approaches, the group must coordinate, resolve the missing information and complete the project on time.",
  goals: "",
  style: "Natural and realistic",
  tone: "Suspenseful, collaborative and occasionally humorous",
  banned: "Unrealistic events, excessive drama and overly complicated language.",
};

function fillComposerDefaults() {
  $("c-title").value = DEFAULT_STORY.title;
  $("c-premise").value = DEFAULT_STORY.premise;
  $("c-goals").value = DEFAULT_STORY.goals;
  $("c-style").value = DEFAULT_STORY.style;
  $("c-tone").value = DEFAULT_STORY.tone;
  $("c-banned").value = DEFAULT_STORY.banned;
}

function showComposer(show) {
  $("composer").classList.toggle("hidden", !show);
  $("workspace").classList.toggle("hidden", show);
  $("story-actions").classList.toggle("hidden", show);
  $("composer-heading").classList.toggle("hidden", !show);
  $("next-turn").disabled = show;
}

function statusLine(meta) {
  const turns = meta.turn_count || 0;
  if (meta.status === "generating") return "In progress";
  if (meta.status === "error") {
    return meta.last_error
      ? `Something went wrong: ${meta.last_error}`
      : "The last turn ran into a problem.";
  }
  if (turns === 0) return "Ready to begin";
  if (turns === 1) return "The story is just beginning.";
  return "In progress";
}

function voteNotes(entry) {
  const votes = entry.votes || [];
  if (!votes.length && !entry.analysis) return "";
  const lines = [];
  if (entry.analysis) {
    lines.push(`${friendlyRole(entry.role)} wrote this turn. ${entry.analysis}`);
  } else {
    lines.push(`${friendlyRole(entry.role)} wrote this turn.`);
  }
  for (const vote of votes) {
    const who = friendlyRole(vote.evaluator_role);
    const why = (vote.rationale || "").trim();
    if (why) lines.push(`${who}: ${why}`);
    else lines.push(`${who} reviewed this turn.`);
  }
  return lines.join("\n");
}

function debugScoreText(entries) {
  if (!entries.length) return "";
  return entries.map((e) => {
    const votes = (e.votes || [])
      .map((v) => `${v.evaluator_role} ${Number(v.score).toFixed(1)}`)
      .join(", ");
    const base = `Turn ${e.seq} (${e.role}) scored ${Number(e.score).toFixed(1)}`;
    return votes ? `${base} — ${votes}` : base;
  }).join("\n");
}

function renderStory(snap, opts = {}) {
  const m = snap.meta;
  const turns = m.turn_count || (snap.entries || []).length || 0;
  $("story-title").textContent = deriveTitle(m);
  $("story-meta").textContent = statusLine(m);
  const subtitle = deriveSubtitle(m);
  const sub = $("story-subtitle");
  sub.textContent = subtitle;
  sub.classList.toggle("hidden", !subtitle);
  const chapter = turns > 0 ? turns : 1;
  $("story-kicker").textContent = turns > 0
    ? `Your story · Chapter ${padChapter(chapter)}`
    : "Your story";
  if (m.status !== "generating") setWorking(false);

  const form = $("constraints-form");
  for (const key of ["goals", "style", "tone", "banned", "notes"]) {
    form.elements[key].value = (m.constraints && m.constraints[key]) || "";
  }

  const list = $("entries");
  list.innerHTML = "";
  const entries = snap.entries || [];
  $("entries-empty").classList.toggle("hidden", entries.length > 0);
  const animateFrom = opts.animateNew ? lastRenderedSeq : Infinity;
  for (const e of entries) {
    const li = document.createElement("li");
    if (e.seq > animateFrom) li.className = "just-arrived";
    const body = (e.content || "").trim();
    const opening = firstSentence(body);
    const remainder = restAfterSentence(body, opening);
    li.innerHTML = `
      <p class="chapter-label">Chapter ${padChapter(e.seq)}</p>
      <h3 class="chapter-title"></h3>
      <p class="epigraph"></p>
      <p class="content"></p>
      <p class="credit"></p>
      <details class="how-written">
        <summary>How this turn was written</summary>
        <p class="notes"></p>
      </details>`;
    li.querySelector(".chapter-title").textContent = deriveBeat(body, e.seq);
    const epi = li.querySelector(".epigraph");
    const content = li.querySelector(".content");
    if (remainder) {
      epi.textContent = opening;
      content.textContent = remainder;
    } else {
      epi.remove();
      content.textContent = body;
    }
    li.querySelector(".credit").textContent = `A contribution from ${friendlyRole(e.role)}`;
    li.querySelector(".notes").textContent = voteNotes(e);
    list.appendChild(li);
  }
  lastRenderedSeq = entries.reduce((max, e) => Math.max(max, Number(e.seq) || 0), 0);
  const scores = $("debug-scores");
  if (scores) scores.textContent = debugScoreText(entries);
}

function listen(id) {
  if (source) source.close();
  source = new EventSource(`/api/stories/${id}/events`);
  source.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "snapshot") {
      renderStory(msg.payload);
    } else if (msg.type === "committed") {
      $("live-note").textContent = "A new chapter just went in.";
      setWorking(false);
      api(`/api/stories/${id}`).then((snap) => renderStory(snap, { animateNew: true }));
    } else if (msg.type === "constraints") {
      $("live-note").textContent = "The next turn will follow this direction.";
      setWorking(false);
      api(`/api/stories/${id}`).then(renderStory);
    } else if (msg.type === "error") {
      $("live-note").textContent = "That turn didn't finish. You can try again.";
      setWorking(false);
      api(`/api/stories/${id}`).then(renderStory);
    } else if (msg.type === "turn_started") {
      $("live-note").textContent = "The collaborators are talking it over";
      setWorking(true);
      api(`/api/stories/${id}`).then(renderStory);
    } else if (msg.type === "proposals") {
      const roles = (msg.payload && msg.payload.roles) || [];
      $("live-note").textContent = roles.length
        ? `Ideas are in from ${roles.map(friendlyRole).join(", ")}. They're scoring each other's work now`
        : "The collaborators have sent their ideas. They're scoring each other's work now";
      setWorking(true, roles.length ? roles : undefined);
    }
  };
  source.onerror = () => {
    $("live-note").textContent = "Lost the live connection. Trying again";
    setWorking(true);
  };
}

async function openStory(id) {
  currentId = id;
  lastRenderedSeq = 0;
  setWorking(false);
  showComposer(false);
  try {
    const snap = await api(`/api/stories/${id}`);
    renderStory(snap);
    showError("");
  } catch (err) {
    showError(friendlyError(err));
    return;
  }
  listen(id);
  await refreshList(id);
}

$("new-story-btn").addEventListener("click", () => {
  currentId = null;
  lastRenderedSeq = 0;
  if (source) { source.close(); source = null; }
  $("composer-title").textContent = "A new story";
  $("composer-lead").textContent = "Give the collaborators a story idea and they will take it from there.";
  $("next-turn").disabled = true;
  $("live-note").textContent = "";
  setWorking(false);
  showError("");
  fillComposerDefaults();
  showComposer(true);
  refreshList(null);
});

$("create-btn").addEventListener("click", async () => {
  const premise = $("c-premise").value.trim();
  if (!premise) {
    $("c-premise").focus();
    showError("Please write a short story idea before creating the story.");
    return;
  }
  try {
    const created = await api("/api/stories", {
      method: "POST",
      body: JSON.stringify({
        title: $("c-title").value.trim() || "Untitled story",
        premise,
        constraints: {
          goals: $("c-goals").value, style: $("c-style").value,
          tone: $("c-tone").value, banned: $("c-banned").value, notes: "",
        },
      }),
    });
    showError("");
    fillComposerDefaults();
    await openStory(created.id);
  } catch (err) {
    showError(friendlyError(err));
  }
});

$("constraints-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if (!currentId) return;
  const fd = new FormData(ev.target);
  try {
    await api(`/api/stories/${currentId}/constraints`, {
      method: "PATCH",
      body: JSON.stringify(Object.fromEntries(fd.entries())),
    });
    $("live-note").textContent = "The next turn will follow this direction.";
    showError("");
  } catch (err) {
    showError(friendlyError(err));
  }
});

$("next-turn").addEventListener("click", async () => {
  if (!currentId) return;
  $("next-turn").disabled = true;
  $("live-note").textContent = $("use-llm").checked
    ? "The collaborators are talking it over, and Gemini is helping with the wording"
    : "The collaborators are talking it over";
  setWorking(true);
  try {
    await api(`/api/stories/${currentId}/turns`, {
      method: "POST",
      body: JSON.stringify({ turns: 1, use_llm: $("use-llm").checked }),
    });
    showError("");
  } catch (err) {
    $("live-note").textContent = "";
    setWorking(false);
    showError(friendlyError(err));
  } finally {
    $("next-turn").disabled = false;
  }
});

showComposer(true);
refreshStatus();
refreshList();
setInterval(refreshStatus, 8000);
