const moduleBase = new URL(".", import.meta.url);
const [{ ParthSocket }, { createVoice }, { createSnapshot }] = await Promise.all([
  import(new URL("./ws-client.js", moduleBase).href),
  import(new URL("./voice.js", moduleBase).href),
  import(new URL("./snapshot.js", moduleBase).href)
]);
const HISTORY_KEY = "parth.chat.history";
const PANEL_KEY = "parth.panel.open";
const FAST_KEY = "parth.fastMode";

function readHistory() {
  try {
    const history = JSON.parse(sessionStorage.getItem(HISTORY_KEY) || "[]");
    return Array.isArray(history) ? history.slice(-100) : [];
  } catch {
    return [];
  }
}

function writeHistory(history) {
  try { sessionStorage.setItem(HISTORY_KEY, JSON.stringify(history.slice(-100))); } catch { /* Widget remains usable without storage. */ }
}

export function createParth(config) {
  const oldRoot = document.querySelector("[data-parth-root]");
  if (oldRoot) {
    if (typeof window.Parth?.dispose === "function") window.Parth.dispose();
    else oldRoot.__parthDispose?.();
    oldRoot.remove();
  }
  const host = document.createElement("div");
  host.setAttribute("data-parth-root", "");
  document.documentElement.appendChild(host);
  const shadow = host.attachShadow({ mode: "open" });
  const stylesheet = document.createElement("link");
  stylesheet.rel = "stylesheet";
  stylesheet.href = `${config.widgetBase}/styles.css`;
  shadow.append(stylesheet);
  const shell = document.createElement("div");
  shell.className = "parth-shell";
  shell.innerHTML = `
    <button class="parth-orb is-idle" type="button" aria-label="Open Parth" aria-haspopup="dialog" aria-expanded="false"><span aria-hidden="true">✦</span></button>
    <section class="parth-panel" role="dialog" aria-label="Parth assistant" aria-hidden="true">
      <header class="parth-header">
        <div class="parth-brand"><span aria-hidden="true">✦</span><strong>Parth</strong><span class="parth-connection">Connecting</span></div>
        <div class="parth-header-actions">
          <label class="parth-fast-label" title="Skip cursor and typing animations"><input class="parth-fast" type="checkbox">Fast</label>
          <button type="button" class="parth-close" aria-label="Close Parth">×</button>
        </div>
      </header>
      <div class="parth-voicebar">
        <label class="parth-language-label" for="parth-language">Language</label>
        <select class="parth-language" id="parth-language" aria-label="Voice language"></select>
      </div>
      <div class="parth-voice-controls">
        <label class="parth-voice-label" for="parth-voice-choice">Voice</label>
        <select class="parth-voice-choice" id="parth-voice-choice" aria-label="Speech voice"></select>
        <button type="button" class="parth-test-voice">Test voice</button>
        <label class="parth-rate-label" for="parth-voice-rate">Rate <span class="parth-rate-value">1.0x</span></label>
        <input class="parth-voice-rate" id="parth-voice-rate" type="range" min="0.8" max="1.2" step="0.1" value="1.0" aria-label="Speech rate">
      </div>
      <div class="parth-voice-status" role="status" aria-live="polite">Mic ready</div>
      <div class="parth-voice-debug-controls">
        <button type="button" class="parth-voice-debug-toggle" aria-expanded="false">Voice debug</button>
        <div class="parth-voice-debug" role="status" aria-live="polite" hidden>
          <div>State: <span class="parth-voice-debug-state">idle</span></div>
          <div>Last dropped transcript: <span class="parth-voice-debug-dropped">None</span></div>
        </div>
      </div>
      <div class="parth-messages" aria-live="polite"></div>
      <form class="parth-compose">
        <textarea rows="1" aria-label="Message" placeholder="Ask Parth..." maxlength="4000"></textarea>
        <div class="parth-compose-actions">
          <button type="button" class="parth-mic" aria-label="Hold to talk" title="Press and hold to talk">Mic</button>
          <button type="button" class="parth-handsfree" aria-pressed="false">Hands-free</button>
          <button type="button" class="parth-mute" aria-pressed="false">Mute voice</button>
          <button type="submit" class="parth-send">Send</button>
        </div>
      </form>
    </section>
    <div class="parth-overlay" aria-hidden="true"><span class="parth-cursor"></span><span class="parth-ring"></span><span class="parth-ripple"></span></div>`;
  shadow.append(shell);

  const query = selector => shadow.querySelector(selector);
  const elements = {
    host,
    shell,
    orb: query(".parth-orb"),
    panel: query(".parth-panel"),
    messages: query(".parth-messages"),
    form: query(".parth-compose"),
    input: query("textarea"),
    connection: query(".parth-connection"),
    language: query(".parth-language"),
    voiceStatus: query(".parth-voice-status"),
    voiceSelect: query(".parth-voice-choice"),
    testVoice: query(".parth-test-voice"),
    rate: query(".parth-voice-rate"),
    rateValue: query(".parth-rate-value"),
    debugToggle: query(".parth-voice-debug-toggle"),
    debugPanel: query(".parth-voice-debug"),
    debugState: query(".parth-voice-debug-state"),
    debugDropped: query(".parth-voice-debug-dropped"),
    handsFree: query(".parth-handsfree"),
    mic: query(".parth-mic"),
    mute: query(".parth-mute"),
    fast: query(".parth-fast"),
    overlay: query(".parth-overlay"),
    cursor: query(".parth-cursor"),
    ring: query(".parth-ring"),
    rippleNode: query(".parth-ripple"),
    workingState: "idle",
    fastMode: () => query(".parth-fast").checked
  };
  elements.fast.checked = sessionStorage.getItem(FAST_KEY) === "true";
  elements.fast.addEventListener("change", () => sessionStorage.setItem(FAST_KEY, String(elements.fast.checked)));
  let history = readHistory();
  let askReply = null;
  let voice;
  let client;

  function persist(item) {
    history.push(item);
    history = history.slice(-100);
    writeHistory(history);
  }

  function appendMessage(role, text, save = true) {
    if (role === "assistant") {
      elements.messages.querySelectorAll(".parth-slow").forEach(step => step.remove());
      history = history.filter(item => item.kind !== "slow");
      writeHistory(history);
    }
    const bubble = document.createElement("div");
    bubble.className = `parth-message parth-message-${role === "user" ? "user" : "assistant"}`;
    bubble.textContent = String(text || "");
    elements.messages.append(bubble);
    if (save) persist({ kind: "message", role, text: bubble.textContent });
    scrollMessages();
    if (role === "assistant" && voice) voice.speak(text);
  }

  function addStep(text, slow = false) {
    const step = document.createElement("div");
    step.className = `parth-step${slow ? " parth-slow" : ""}`;
    step.textContent = String(text || "");
    elements.messages.append(step);
    persist({ kind: slow ? "slow" : "step", text: step.textContent });
    scrollMessages();
    if (slow && voice) voice.speak(text);
  }

  function scrollMessages() {
    elements.messages.scrollTop = elements.messages.scrollHeight;
  }

  function open() {
    elements.panel.classList.add("is-open");
    elements.panel.setAttribute("aria-hidden", "false");
    elements.orb.setAttribute("aria-expanded", "true");
    sessionStorage.setItem(PANEL_KEY, "true");
    elements.input.focus();
  }

  function close() {
    elements.panel.classList.remove("is-open");
    elements.panel.setAttribute("aria-hidden", "true");
    elements.orb.setAttribute("aria-expanded", "false");
    sessionStorage.setItem(PANEL_KEY, "false");
  }

  let draggedOrb = false;
  elements.orb.addEventListener("click", () => {
    if (!draggedOrb) {
      voice?.interrupt();
      open();
    }
    draggedOrb = false;
  });
  elements.orb.addEventListener("pointerdown", event => {
    if (event.button !== 0) return;
    const start = { x: event.clientX, y: event.clientY, left: elements.orb.offsetLeft, top: elements.orb.offsetTop };
    const move = next => {
      const dx = next.clientX - start.x;
      const dy = next.clientY - start.y;
      if (Math.hypot(dx, dy) > 5) {
        draggedOrb = true;
        elements.orb.style.left = `${Math.max(8, Math.min(innerWidth - 64, start.left + dx))}px`;
        elements.orb.style.top = `${Math.max(8, Math.min(innerHeight - 64, start.top + dy))}px`;
        elements.orb.style.right = "auto";
        elements.orb.style.bottom = "auto";
      }
    };
    const end = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end, { once: true });
  });
  query(".parth-close").addEventListener("click", close);
  elements.form.addEventListener("submit", event => {
    event.preventDefault();
    const text = elements.input.value.trim();
    if (!text) return;
    elements.input.value = "";
    if (askReply) {
      const resolve = askReply;
      askReply = null;
      appendMessage("user", text);
      resolve(text);
      voice?.finishTurn();
    } else {
      voice?.markThinking();
      client.sendUser(text);
    }
  });

  function confirm(summary, callback) {
    open();
    appendMessage("assistant", summary);
    const card = document.createElement("div");
    card.className = "parth-confirm";
    const question = document.createElement("p");
    question.textContent = "Continue with this action?";
    const yes = document.createElement("button");
    yes.type = "button";
    yes.textContent = "Yes";
    const no = document.createElement("button");
    no.type = "button";
    no.textContent = "No";
    const answer = approved => {
      yes.disabled = no.disabled = true;
      card.remove();
      callback(approved);
    };
    yes.addEventListener("click", () => answer(true), { once: true });
    no.addEventListener("click", () => answer(false), { once: true });
    card.append(question, yes, no);
    elements.messages.append(card);
    scrollMessages();
  }

  function askUser(question, callback) {
    open();
    appendMessage("assistant", question);
    elements.input.placeholder = "Enter your response...";
    elements.input.focus();
    askReply = answer => {
      elements.input.placeholder = "Ask Parth...";
      callback(answer);
    };
  }

  function askSecret(question, callback) {
    open();
    const card = document.createElement("form");
    card.className = "parth-secret-prompt";
    const label = document.createElement("label");
    label.textContent = question;
    const input = document.createElement("input");
    input.type = "password";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.maxLength = 4096;
    input.setAttribute("aria-label", "OpenRouter API key");
    const actions = document.createElement("div");
    actions.className = "parth-secret-actions";
    const submit = document.createElement("button");
    submit.type = "submit";
    submit.textContent = "Retry";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.textContent = "Cancel";
    const finish = value => {
      submit.disabled = cancel.disabled = true;
      input.value = "";
      card.remove();
      callback(value);
    };
    card.addEventListener("submit", event => {
      event.preventDefault();
      const key = input.value.trim();
      if (key) finish(key);
    });
    cancel.addEventListener("click", () => finish(""));
    actions.append(submit, cancel);
    card.append(label, input, actions);
    elements.messages.append(card);
    scrollMessages();
    input.focus();
  }

  function onVoiceText(text) {
    if (!text) return;
    if (askReply) {
      elements.input.value = text;
      elements.form.requestSubmit();
      return;
    }
    if (client.pendingConfirmation) {
      const normalized = text.trim().toLocaleLowerCase().replace(/[.!?।,]+$/g, "");
      const yes = /^(haan|han|ha|yes|y|ok|okay)$/i.test(normalized);
      const no = /^(nahi|nahin|na|no|n|cancel)$/i.test(normalized);
      if (yes || no) {
        const actionId = client.pendingConfirmation;
        client.pendingConfirmation = null;
        client.send({ type: "confirm", action_id: actionId, approved: yes });
        return;
      }
    }
    client.sendUser(text);
  }

  function setState(state) {
    elements.workingState = state || "idle";
    elements.orb.className = `parth-orb is-${elements.workingState}`;
  }

  function setActing(active) {
    if (active) {
      elements.orb.classList.add("is-acting");
      setState("acting");
    } else {
      elements.orb.classList.remove("is-acting");
      if (elements.workingState === "acting") setState("idle");
    }
  }

  function setConnection(connected) {
    elements.connection.textContent = connected ? "Connected" : "Reconnecting";
    elements.connection.classList.toggle("is-connected", connected);
  }

  function positionOverlay(element, target) {
    const rect = target.getBoundingClientRect();
    element.style.left = `${rect.left + rect.width / 2}px`;
    element.style.top = `${rect.top + rect.height / 2}px`;
    element.style.width = `${Math.max(rect.width, 22)}px`;
    element.style.height = `${Math.max(rect.height, 22)}px`;
  }

  function animateTarget(element, effect) {
    const rect = element.getBoundingClientRect();
    elements.overlay.classList.add("is-visible");
    elements.cursor.style.left = `${rect.left + rect.width / 2}px`;
    elements.cursor.style.top = `${rect.top + rect.height / 2}px`;
    positionOverlay(elements.ring, element);
    if (effect === "ripple") {
      elements.rippleNode.style.left = `${rect.left + rect.width / 2}px`;
      elements.rippleNode.style.top = `${rect.top + rect.height / 2}px`;
      elements.rippleNode.classList.remove("pulse");
      void elements.rippleNode.offsetWidth;
      elements.rippleNode.classList.add("pulse");
    }
    setTimeout(() => elements.overlay.classList.remove("is-visible"), 900);
  }

  elements.host.__parthUI = {
    setConnection,
    setState,
    setActing,
    addMessage: appendMessage,
    addStep,
    confirm,
    askUser,
    askSecret,
    fastMode: elements.fastMode,
    highlight: target => {
      elements.overlay.classList.add("is-visible");
      const rect = target.getBoundingClientRect();
      elements.cursor.style.left = `${rect.left + rect.width / 2}px`;
      elements.cursor.style.top = `${rect.top + rect.height / 2}px`;
      positionOverlay(elements.ring, target);
      setTimeout(() => elements.overlay.classList.remove("is-visible"), 900);
    },
    ripple: target => animateTarget(target, "ripple"),
    onSnapshot(snapshot) {
      addStep(`Page snapshot read: ${snapshot.elements?.length || 0} interactive elements.`);
    }
  };
  const ui = elements.host.__parthUI;
  voice = createVoice({
    panel: elements.panel,
    language: elements.language,
    handsFree: elements.handsFree,
    mic: elements.mic,
    mute: elements.mute,
    voiceStatus: elements.voiceStatus,
    voiceSelect: elements.voiceSelect,
    testVoice: elements.testVoice,
    rate: elements.rate,
    rateValue: elements.rateValue,
    debugToggle: elements.debugToggle,
    debugPanel: elements.debugPanel,
    debugState: elements.debugState,
    debugDropped: elements.debugDropped
  }, onVoiceText, setState, text => ui.addStep(text));
  client = new ParthSocket(config, ui);
  for (const item of history) {
    if (item.kind === "message") appendMessage(item.role, item.text, false);
    else {
      const step = document.createElement("div");
      step.className = `parth-step${item.kind === "slow" ? " parth-slow" : ""}`;
      step.textContent = item.text || "";
      elements.messages.append(step);
    }
  }
  client.connect();
  if (sessionStorage.getItem(PANEL_KEY) === "true") open();

  let spaceTalkActive = false;
  const pathHasEditable = event => event.composedPath().some(node =>
    node instanceof HTMLElement
    && (node.isContentEditable || /^(INPUT|TEXTAREA|SELECT|BUTTON)$/.test(node.tagName))
  );
  const onKeyDown = event => {
    if (event.key === "Escape") {
      if (voice.interrupt()) {
        event.preventDefault();
        return;
      }
      if (elements.panel.classList.contains("is-open")) {
        event.preventDefault();
        close();
      }
      return;
    }
    if (event.code !== "Space" || event.repeat || !elements.panel.classList.contains("is-open")
      || pathHasEditable(event) || voice.isHandsFree()) return;
    event.preventDefault();
    spaceTalkActive = voice.startListening(true);
  };
  const onKeyUp = event => {
    if (event.code !== "Space" || !spaceTalkActive) return;
    event.preventDefault();
    spaceTalkActive = false;
    voice.stopListening();
  };
  window.addEventListener("keydown", onKeyDown, true);
  window.addEventListener("keyup", onKeyUp, true);

  const dispose = () => {
    voice.detach();
    client.disconnect();
    window.removeEventListener("keydown", onKeyDown, true);
    window.removeEventListener("keyup", onKeyUp, true);
    if (window.Parth === api) delete window.Parth;
    host.remove();
  };
  const api = {
    open,
    close,
    toggle: () => elements.panel.classList.contains("is-open") ? close() : open(),
    setState,
    addMessage: appendMessage,
    addStep,
    send: text => client.sendUser(String(text || "")),
    cancel: () => {
      client.send({ type: "cancel" });
      sessionStorage.removeItem("parth.task.inProgress");
      sessionStorage.removeItem("parth.task.text");
      sessionStorage.removeItem("parth.expectedNav");
      sessionStorage.removeItem("parth.pendingTool");
      setState("idle");
    },
    dispose,
    readPage: createSnapshot,
    startListening: (...args) => voice.startListening(...args),
    stopListening: () => voice.stopListening(),
    speak: text => voice.speak(text),
    setHandsFree: enabled => voice.setHandsFree(enabled),
    setLanguage: code => {
      elements.language.value = code;
      elements.language.dispatchEvent(new Event("change"));
    },
    fastMode: elements.fastMode
  };
  host.__parthDispose = dispose;
  window.Parth = api;
  return api;
}
