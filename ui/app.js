const $ = (id) => document.getElementById(id);
let currentId = null;
let source = null;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = JSON.stringify((await res.json()).detail || detail); } catch {}
    throw new Error(detail);
  }
  if (res.status === 204) return null;
  return res.json();
}

async function refreshStatus() {
  try {
    const s = await api("/api/status");
    $("st-leader").textContent = s.leader || "none";
    const roles = {};
    for (const a of s.agents || []) roles[a.role] = (roles[a.role] || 0) + 1;
    $("st-agents").textContent = s.agent_count
      ? `${s.agent_count} (${Object.entries(roles).map(([k, v]) => `${k}×${v}`).join(", ")})`
      : "0";
    $("st-llm").textContent = `${s.llm.daily_count} / ${s.llm.daily_cap}`;
  } catch (err) {
    $("st-leader").textContent = "unreachable";
  }
}

async function refreshList(selectId) {
  const stories = await api("/api/stories");
  const nav = $("story-list");
  nav.innerHTML = "";
  for (const s of stories) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = s.title;
    b.className = s.id === (selectId || currentId) ? "active" : "";
    b.addEventListener("click", () => openStory(s.id));
    nav.appendChild(b);
  }
}

function showComposer(show) {
  $("composer").classList.toggle("hidden", !show);
  $("workspace").classList.toggle("hidden", show);
  $("next-turn").disabled = show;
}

function renderStory(snap) {
  const m = snap.meta;
  $("story-title").textContent = m.title;
  $("story-meta").textContent = `${m.turn_count} turns · version ${m.version} · ${m.status}${m.last_error ? " · " + m.last_error : ""}`;
  const form = $("constraints-form");
  for (const key of ["goals", "style", "tone", "banned", "notes"]) {
    form.elements[key].value = (m.constraints && m.constraints[key]) || "";
  }
  const list = $("entries");
  list.innerHTML = "";
  for (const e of snap.entries || []) {
    const li = document.createElement("li");
    li.innerHTML = `
      <header>
        <span>Turn ${e.seq} · ${e.role} · ${e.author_pod}</span>
        <span>score ${Number(e.score).toFixed(1)}</span>
      </header>
      <p class="content"></p>
      <p class="analysis"></p>`;
    li.querySelector(".content").textContent = e.content;
    li.querySelector(".analysis").textContent = e.analysis ? "Analysis: " + e.analysis : "";
    list.appendChild(li);
  }
}

function listen(id) {
  if (source) source.close();
  source = new EventSource(`/api/stories/${id}/events`);
  source.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "snapshot") renderStory(msg.payload);
    else if (msg.type === "committed" || msg.type === "constraints" || msg.type === "error" || msg.type === "turn_started") {
      $("live-note").textContent = msg.type.replace("_", " ");
      api(`/api/stories/${id}`).then(renderStory);
    } else if (msg.type === "proposals") {
      $("live-note").textContent = `Proposals in from ${msg.payload.roles.join(", ")}`;
    }
  };
  source.onerror = () => { $("live-note").textContent = "Reconnecting to the ledger…"; };
}

async function openStory(id) {
  currentId = id;
  showComposer(false);
  const snap = await api(`/api/stories/${id}`);
  renderStory(snap);
  listen(id);
  await refreshList(id);
}

$("new-story-btn").addEventListener("click", () => {
  currentId = null;
  $("story-title").textContent = "Start a story";
  $("story-meta").textContent = "The ledger is empty until you give it a premise.";
  $("next-turn").disabled = true;
  showComposer(true);
  refreshList(null);
});

$("create-btn").addEventListener("click", async () => {
  const premise = $("c-premise").value.trim();
  if (!premise) { $("c-premise").focus(); return; }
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
  await openStory(created.id);
});

$("constraints-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if (!currentId) return;
  const fd = new FormData(ev.target);
  await api(`/api/stories/${currentId}/constraints`, {
    method: "PATCH",
    body: JSON.stringify(Object.fromEntries(fd.entries())),
  });
  $("live-note").textContent = "Constraints updated — the next turn will use them.";
});

$("next-turn").addEventListener("click", async () => {
  if (!currentId) return;
  $("next-turn").disabled = true;
  $("live-note").textContent = $("use-llm").checked ? "Asking Gemini and the agents…" : "Agents writing in mock mode…";
  try {
    await api(`/api/stories/${currentId}/turns`, {
      method: "POST",
      body: JSON.stringify({ turns: 1, use_llm: $("use-llm").checked }),
    });
  } catch (err) {
    $("live-note").textContent = String(err);
  } finally {
    $("next-turn").disabled = false;
  }
});

showComposer(true);
refreshStatus();
refreshList();
setInterval(refreshStatus, 8000);
