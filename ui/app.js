const $ = (id) => document.getElementById(id);
let currentId = null;
let source = null;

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
    return "Please write a short premise before creating the story.";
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

async function refreshStatus() {
  try {
    const s = await api("/api/status");
    if (s.leader) {
      $("st-leader").textContent = `${shortPod(s.leader)} is leading the orchestrator.`;
    } else {
      $("st-leader").textContent = "No orchestrator leader just now.";
    }
    const agents = s.agents || [];
    if (!agents.length) {
      $("st-agents").textContent = "No agents are online yet.";
    } else {
      $("st-agents").textContent = `${agents.length} agent${agents.length === 1 ? " is" : "s are"} online: ${roleList(agents)}.`;
    }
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
  for (const s of stories) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = s.title || "Untitled story";
    b.className = s.id === (selectId || currentId) ? "active" : "";
    b.addEventListener("click", () => openStory(s.id));
    nav.appendChild(b);
  }
}

function showComposer(show) {
  $("composer").classList.toggle("hidden", !show);
  $("workspace").classList.toggle("hidden", show);
  $("story-actions").classList.toggle("hidden", show);
  $("next-turn").disabled = show;
}

function statusLine(meta) {
  const turns = meta.turn_count || 0;
  const turnText = turns === 1 ? "The story is just beginning" : `${turns} turns so far`;
  let state = "The story is waiting for the next turn.";
  if (meta.status === "generating") state = "The agents are working on a turn.";
  else if (meta.status === "error") state = meta.last_error ? `Something went wrong: ${meta.last_error}` : "The last turn ran into a problem.";
  else if (turns === 0) state = "No turns have been written yet.";
  return `${turnText}. ${state}`;
}

function renderStory(snap) {
  const m = snap.meta;
  $("story-title").textContent = m.title || "Untitled story";
  $("story-meta").textContent = statusLine(m);
  const form = $("constraints-form");
  for (const key of ["goals", "style", "tone", "banned", "notes"]) {
    form.elements[key].value = (m.constraints && m.constraints[key]) || "";
  }
  const list = $("entries");
  list.innerHTML = "";
  const entries = snap.entries || [];
  $("entries-empty").classList.toggle("hidden", entries.length > 0);
  for (const e of entries) {
    const li = document.createElement("li");
    li.innerHTML = `
      <header>
        <span><span class="role">${e.role}</span> wrote turn ${e.seq}</span>
        <span>score ${Number(e.score).toFixed(1)}</span>
      </header>
      <p class="content"></p>
      <p class="analysis"></p>`;
    li.querySelector(".content").textContent = e.content;
    li.querySelector(".analysis").textContent = e.analysis ? "Why they wrote this: " + e.analysis : "";
    list.appendChild(li);
  }
}

function listen(id) {
  if (source) source.close();
  source = new EventSource(`/api/stories/${id}/events`);
  source.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "snapshot") {
      renderStory(msg.payload);
    } else if (msg.type === "committed") {
      $("live-note").textContent = "A new turn just went in.";
      api(`/api/stories/${id}`).then(renderStory);
    } else if (msg.type === "constraints") {
      $("live-note").textContent = "The brief was updated. The next turn will use it.";
      api(`/api/stories/${id}`).then(renderStory);
    } else if (msg.type === "error") {
      $("live-note").textContent = "That turn didn't finish. You can try again.";
      api(`/api/stories/${id}`).then(renderStory);
    } else if (msg.type === "turn_started") {
      $("live-note").textContent = "The agents are talking it over...";
      api(`/api/stories/${id}`).then(renderStory);
    } else if (msg.type === "proposals") {
      const roles = (msg.payload && msg.payload.roles) || [];
      $("live-note").textContent = roles.length
        ? `Ideas are in from ${roles.join(", ")}. They're scoring each other's work now.`
        : "The agents have sent their ideas. They're scoring each other's work now.";
    }
  };
  source.onerror = () => {
    $("live-note").textContent = "Lost the live connection. Trying again...";
  };
}

async function openStory(id) {
  currentId = id;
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
  if (source) { source.close(); source = null; }
  $("story-title").textContent = "Start a new story";
  $("story-meta").textContent = "Give the agents a premise and they will take it from there.";
  $("next-turn").disabled = true;
  $("live-note").textContent = "";
  showError("");
  showComposer(true);
  refreshList(null);
});

$("create-btn").addEventListener("click", async () => {
  const premise = $("c-premise").value.trim();
  if (!premise) {
    $("c-premise").focus();
    showError("Please write a short premise before creating the story.");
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
    $("live-note").textContent = "Saved. The next turn will use these notes.";
    showError("");
  } catch (err) {
    showError(friendlyError(err));
  }
});

$("next-turn").addEventListener("click", async () => {
  if (!currentId) return;
  $("next-turn").disabled = true;
  $("live-note").textContent = $("use-llm").checked
    ? "The agents are talking it over, and Gemini is helping with the wording..."
    : "The agents are talking it over...";
  try {
    await api(`/api/stories/${currentId}/turns`, {
      method: "POST",
      body: JSON.stringify({ turns: 1, use_llm: $("use-llm").checked }),
    });
    showError("");
  } catch (err) {
    $("live-note").textContent = "";
    showError(friendlyError(err));
  } finally {
    $("next-turn").disabled = false;
  }
});

showComposer(true);
refreshStatus();
refreshList();
setInterval(refreshStatus, 8000);
