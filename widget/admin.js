const TOKEN_KEY = "parth.admin.token";
let profiles = [];
let users = [];
const byId = id => document.getElementById(id);

function show(message, isError = false) {
  const node = byId("message");
  node.hidden = false;
  node.textContent = message;
  node.style.background = isError ? "#fdecec" : "#eef3fb";
}

async function request(path, options = {}) {
  const token = sessionStorage.getItem(TOKEN_KEY);
  const response = await fetch(`/admin${path}`, {
    ...options,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...options.headers
    }
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(result.detail || `Request failed (${response.status})`);
    error.status = response.status;
    throw error;
  }
  return result;
}

function fillProfileSelect(select, includeAll = false) {
  select.replaceChildren();
  if (includeAll) select.add(new Option("All profiles", ""));
  for (const profile of profiles) select.add(new Option(`${profile.name} (${profile.id})`, profile.id));
}

function updateScopeQuestion() {
  const selected = byId("scope").value;
  const profile = profiles.find(item => item.id === byId("scope-id").value);
  byId("scope-question").textContent = selected === "tenant"
    ? "Ye poori company ke liye rahega."
    : selected === "user" ? "Ye sirf aapke liye private rahega."
      : `Ye sirf ${profile?.name || "selected job profile"} ke liye rahega ya poori company ke liye?`;
}

async function loadProfiles() {
  profiles = await request("/job-profiles");
  const trainingScope = byId("scope-id");
  fillProfileSelect(trainingScope);
  fillProfileSelect(byId("filter-profile"), true);
  byId("profiles").textContent = profiles.map(item => `${item.name} (${item.id})`).join(", ") || "No profiles yet.";
  updateScopeQuestion();
}

async function loadUsers() {
  users = await request("/users");
  const select = byId("user-select");
  select.replaceChildren(...users.map(user => new Option(`${user.display_name} (${user.user_id})`, user.user_id)));
  renderUserProfiles();
}

function renderUserProfiles() {
  const user = users.find(item => item.user_id === byId("user-select").value);
  const holder = byId("user-profiles");
  holder.replaceChildren();
  if (!user) return;
  holder.append(document.createTextNode(`Role: ${user.portal_role}`));
  for (const profile of profiles) {
    const label = document.createElement("label");
    label.className = "inline";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = profile.id;
    checkbox.checked = user.job_profiles.includes(profile.id);
    label.append(checkbox, document.createTextNode(profile.name));
    holder.append(label);
  }
}

async function loadItems() {
  const params = new URLSearchParams();
  const filters = [
    ["scope_type", byId("filter-profile").value ? "job_profile" : ""],
    ["scope_id", byId("filter-profile").value],
    ["taught_by", byId("filter-owner").value.trim()],
    ["status", byId("filter-status").value],
    ["version", byId("filter-version").value]
  ];
  for (const [key, value] of filters) if (value) params.set(key, value);
  const items = await request(`/training?${params}`);
  const holder = byId("items");
  holder.replaceChildren();
  for (const item of items) {
    const row = document.createElement("div");
    row.className = "item";
    const text = document.createElement("p");
    text.textContent = `${item.name} · ${item.kind} · ${item.scope_type}:${item.scope_id} · v${item.version} · ${item.status} · taught by ${item.owner_user_id}`;
    row.append(text);
    if (item.status === "draft") {
      const approve = document.createElement("button");
      approve.textContent = "Approve";
      approve.onclick = async () => { await request(`/training/${encodeURIComponent(item.item_id)}/approve`, { method: "POST" }); await loadItems(); };
      row.append(approve);
    }
    if (item.version > 1) {
      const rollback = document.createElement("button");
      rollback.textContent = "Create rollback draft";
      rollback.onclick = async () => {
        await request(`/training/${encodeURIComponent(item.item_id)}/rollback`, {
          method: "POST", body: JSON.stringify({ version: item.version - 1 })
        });
        await loadItems();
      };
      row.append(rollback);
    }
    const reassign = document.createElement("button");
    reassign.textContent = "Reassign scope";
    reassign.onclick = async () => {
      const type = prompt("Scope type: tenant, job_profile, or user", item.scope_type);
      if (!type) return;
      const id = prompt("Scope ID", item.scope_id);
      if (!id) return;
      await request(`/training/${encodeURIComponent(item.item_id)}/reassign`, {
        method: "POST", body: JSON.stringify({ scope_type: type, scope_id: id })
      });
      await loadItems();
    };
    row.append(reassign);
    holder.append(row);
  }
}

async function loadRequests() {
  const requests = await request("/access-requests?status=pending");
  const holder = byId("requests");
  holder.replaceChildren();
  for (const item of requests) {
    const row = document.createElement("div");
    row.className = "item";
    const text = document.createElement("p");
    text.textContent = `${item.requester_user_id} requests ${item.item_name} (${item.requested_scope_id})`;
    row.append(text);
    for (const [label, approved] of [["Grant profile access", true], ["Deny", false]]) {
      const button = document.createElement("button");
      button.textContent = label;
      button.onclick = async () => {
        await request(`/access-requests/${item.request_id}/decision`, {
          method: "POST", body: JSON.stringify({ approved })
        });
        await loadRequests();
        await loadUsers();
      };
      row.append(button);
    }
    holder.append(row);
  }
}

byId("login").addEventListener("submit", async event => {
  event.preventDefault();
  sessionStorage.setItem(TOKEN_KEY, byId("token").value.trim());
  try {
    await loadProfiles();
    const me = await request("/me");
    const defaultProfile = me.job_profiles.find(id => profiles.some(profile => profile.id === id));
    if (defaultProfile) {
      byId("scope").value = "job_profile";
      byId("scope-id").value = defaultProfile;
    } else {
      byId("scope").value = "user";
    }
    byId("scope-id").disabled = byId("scope").value !== "job_profile";
    updateScopeQuestion();
    try {
      await loadUsers();
      byId("user-select").closest("section").hidden = false;
    } catch (error) {
      if (error.status !== 403) throw error;
      users = [];
      byId("user-select").closest("section").hidden = true;
    }
    await loadItems();
    await loadRequests();
    byId("token").value = "";
    show("Connected. Your token remains in this tab's session storage.");
  } catch (error) {
    sessionStorage.removeItem(TOKEN_KEY);
    show(error.message, true);
  }
});

byId("forget").addEventListener("click", () => {
  sessionStorage.removeItem(TOKEN_KEY);
  byId("items").replaceChildren();
  byId("requests").replaceChildren();
  show("Token removed from this tab.");
});
byId("user-select").addEventListener("change", renderUserProfiles);
byId("refresh-items").addEventListener("click", () => loadItems().catch(error => show(error.message, true)));
byId("refresh-requests").addEventListener("click", () => loadRequests().catch(error => show(error.message, true)));
byId("filter-profile").addEventListener("change", () => loadItems().catch(error => show(error.message, true)));
byId("filter-status").addEventListener("change", () => loadItems().catch(error => show(error.message, true)));
byId("scope").addEventListener("change", () => {
  const selected = byId("scope").value;
  byId("scope-id").disabled = selected !== "job_profile";
  updateScopeQuestion();
});
byId("scope-id").addEventListener("change", updateScopeQuestion);

byId("profile-form").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    await request("/job-profiles", {
      method: "POST",
      body: JSON.stringify({
        id: byId("profile-id").value.trim(),
        name: byId("profile-name").value.trim(),
        description: byId("profile-description").value.trim()
      })
    });
    await loadProfiles();
    show("Job profile saved.");
  } catch (error) { show(error.message, true); }
});

byId("save-user").addEventListener("click", async () => {
  const user = users.find(item => item.user_id === byId("user-select").value);
  if (!user) return;
  const job_profiles = [...byId("user-profiles").querySelectorAll('input[type="checkbox"]:checked')].map(input => input.value);
  try {
    await request(`/users/${encodeURIComponent(user.user_id)}`, {
      method: "PUT",
      body: JSON.stringify({ ...user, job_profiles })
    });
    await loadUsers();
    show("User job profiles saved.");
  } catch (error) { show(error.message, true); }
});

byId("training-form").addEventListener("submit", async event => {
  event.preventDefault();
  let payload;
  try { payload = JSON.parse(byId("payload").value); }
  catch { show("Steps/content must be valid JSON.", true); return; }
  const scope_type = byId("scope").value;
  const body = {
    kind: byId("kind").value,
    name: byId("name").value.trim(),
    description: byId("description").value.trim(),
    scope_type,
    payload,
    rule_key: byId("rule-key").value.trim() || null,
    hard_rule: byId("hard-rule").checked,
    rule_effect: byId("rule-effect").value,
    dummy_data_confirmed: byId("dummy-data-confirmed").checked
  };
  if (scope_type === "job_profile") body.scope_id = byId("scope-id").value;
  try {
    await request("/training", { method: "POST", body: JSON.stringify(body) });
    await loadItems();
    show(scope_type === "user" ? "Personal item saved and private to you." : "Draft saved; an authorized approver must approve it before use.");
  } catch (error) { show(error.message, true); }
});

if (sessionStorage.getItem(TOKEN_KEY)) {
  byId("token").placeholder = "Token already saved for this tab; click Connect to reload.";
}
