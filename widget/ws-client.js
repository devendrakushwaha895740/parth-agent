import { createSnapshot } from "./snapshot.js";
import { runAction } from "./actions.js";

const SESSION_KEY = "parth.session.id";
const TASK_KEY = "parth.task.inProgress";
const PENDING_KEY = "parth.pendingTool";
const EXPECTED_NAV_KEY = "parth.expectedNav";
const TASK_TEXT_KEY = "parth.task.text";
const HISTORY_KEY = "parth.chat.history";

function storageGet(key) {
  try { return sessionStorage.getItem(key); } catch { return null; }
}

function storageSet(key, value) {
  try { sessionStorage.setItem(key, value); } catch { /* Continue without session persistence. */ }
}

function storageRemove(key) {
  try { sessionStorage.removeItem(key); } catch { /* Continue without session persistence. */ }
}

function getSessionId() {
  let id = storageGet(SESSION_KEY);
  if (!id) {
    id = globalThis.crypto?.randomUUID?.() || `parth-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    storageSet(SESSION_KEY, id);
  }
  return id;
}

export class ParthSocket {
  constructor(config, ui) {
    const existing = window.__parthWsClient;
    if (existing) {
      existing.rebind(config, ui);
      return existing;
    }
    this.config = config;
    this.ui = ui;
    this.sessionId = getSessionId();
    this.socket = null;
    this.ready = false;
    this.pageClosing = false;
    this.retryAttempts = 0;
    this.maxReconnectAttempts = 5;
    this.exhausted = false;
    this.timer = null;
    this.allowedOrigins = [];
    this.messageQueue = [];
    this.pendingConfirmation = null;
    this.taskText = "";
    this.current = null;
    this.reconnectElementCleanups = [];
    this.openAfterCloseSocket = null;
    this.onPageHide = () => this.closeForPageExit();
    this.onBeforeUnload = () => this.closeForPageExit();
    this.onPageShow = event => {
      if (!event.persisted) return;
      this.pageClosing = false;
      this.connect();
    };
    window.__parthWsClient = this;
    window.addEventListener("pagehide", this.onPageHide);
    window.addEventListener("beforeunload", this.onBeforeUnload);
    window.addEventListener("pageshow", this.onPageShow);
  }

  rebind(config, ui) {
    this.clearReconnectPrompt();
    this.config = config;
    this.ui = ui;
    if (this.ready) this.ui.setConnection(true);
    if (this.exhausted) this.showReconnectPrompt();
  }

  connect() {
    this.pageClosing = false;
    if (this.timer) {
      this.log("connect skipped", { reason: "reconnect already scheduled" });
      return;
    }
    this.openSocket();
  }

  openSocket() {
    if (this.pageClosing) return;
    const existing = window.__parthWs;
    if (existing) {
      if (existing.readyState === WebSocket.CONNECTING || existing.readyState === WebSocket.OPEN) {
        if (existing === this.socket) {
          this.log("connect skipped", { reason: existing.readyState === WebSocket.OPEN ? "socket already open" : "socket connecting" });
          return;
        }
        this.log("connect deferred", { reason: "closing older socket first", readyState: existing.readyState });
        this.closeOlderSocket(existing);
        return;
      }
      if (existing.readyState === WebSocket.CLOSING) {
        this.log("connect deferred", { reason: "socket is closing" });
        this.waitForSocketClose(existing);
        return;
      }
      if (window.__parthWs === existing) window.__parthWs = null;
    }

    const url = new URL(this.config.websocketUrl || "/ws", this.config.serviceUrl || this.config.scriptOrigin);
    if (url.protocol === "http:") url.protocol = "ws:";
    else if (url.protocol === "https:") url.protocol = "wss:";
    let socket;
    try {
      socket = new WebSocket(url.href);
    } catch (error) {
      this.log("connect failed", { message: error?.message || String(error) });
      this.ui.setConnection(false);
      this.scheduleReconnect();
      return;
    }
    this.socket = socket;
    window.__parthWs = socket;
    this.log("connect", { url: url.href, attempt: this.retryAttempts });
    socket.addEventListener("open", () => {
      if (this.socket !== socket) return;
      this.sendRaw({
        type: "hello",
        tenant_id: this.config.tenant,
        user: { name: this.config.userName, role: this.config.userRole },
        app_id: this.config.app,
        locale: this.config.locale || "en",
        ...(this.config.token ? { token: this.config.token } : {})
      });
    });
    socket.addEventListener("message", event => {
      if (this.socket !== socket) return;
      let payload;
      try { payload = JSON.parse(event.data); } catch { return; }
      this.handle(payload);
    });
    socket.addEventListener("close", event => {
      this.log("close", { code: event.code, reason: event.reason || "", wasClean: event.wasClean });
      if (window.__parthWs === socket) window.__parthWs = null;
      if (this.openAfterCloseSocket === socket) {
        this.openAfterCloseSocket = null;
        this.ready = false;
        if (this.socket === socket) this.ui.setConnection(false);
        this.log("reconnect decision", { reconnect: !this.pageClosing, reason: "socket closed; deferred connection may proceed" });
        if (!this.pageClosing) this.openSocket();
        return;
      }
      if (this.socket !== socket) return;
      this.ready = false;
      this.ui.setConnection(false);
      const expected = this.pageClosing || event.code === 1000 || event.code === 1001 || event.code === 1008;
      if (!expected) this.scheduleReconnect();
      else {
        this.log("reconnect decision", { reconnect: false, reason: this.pageClosing ? "page unloading" : "intentional or normal close" });
        if (!this.pageClosing && event.code !== 1008) this.showReconnectPrompt();
      }
    });
    socket.addEventListener("error", () => {
      if (this.socket === socket) this.ui.setConnection(false);
    });
  }

  closeOlderSocket(socket) {
    this.openAfterCloseSocket = socket;
    socket.addEventListener("close", event => {
      this.log("close", { code: event.code, reason: event.reason || "older socket closed before replacement", wasClean: event.wasClean });
      if (window.__parthWs === socket) window.__parthWs = null;
      if (this.openAfterCloseSocket === socket) {
        this.openAfterCloseSocket = null;
        this.log("reconnect decision", { reconnect: !this.pageClosing, reason: "older socket closed before replacement" });
        if (!this.pageClosing) this.openSocket();
      }
    }, { once: true });
    try {
      socket.close(1000, "Replaced by Parth singleton");
    } catch (error) {
      this.log("close failed", { message: error?.message || String(error) });
      this.openAfterCloseSocket = null;
      this.log("reconnect decision", { reconnect: false, reason: "could not close older socket" });
      this.showReconnectPrompt();
    }
  }

  waitForSocketClose(socket) {
    if (this.openAfterCloseSocket === socket) return;
    this.openAfterCloseSocket = socket;
    if (socket === this.socket) return;
    socket.addEventListener("close", event => {
      this.log("close", { code: event.code, reason: event.reason || "", wasClean: event.wasClean });
      if (window.__parthWs === socket) window.__parthWs = null;
      if (this.openAfterCloseSocket === socket) {
        this.openAfterCloseSocket = null;
        this.log("reconnect decision", { reconnect: !this.pageClosing, reason: "closing socket became available" });
        if (!this.pageClosing) this.openSocket();
      }
    }, { once: true });
  }

  handle(message) {
    switch (message.type) {
      case "hello_ack":
        this.allowedOrigins = Array.isArray(message.allowed_origins) ? message.allowed_origins : [];
        this.ready = this.isOriginAllowed(location.origin);
        this.ui.setConnection(this.ready);
        if (!this.ready) {
          this.ui.addStep("This page origin is not allowed by the Parth service.");
          this.socket?.close(1008, "Portal origin is not allowed");
          return;
        }
        this.retryAttempts = 0;
        this.exhausted = false;
        this.clearReconnectPrompt();
        this.restoreAfterNavigation();
        this.flushQueue();
        break;
      case "assistant_text":
        this.ui.addMessage("assistant", message.text || "");
        if (message.final) {
          storageRemove(TASK_KEY);
          storageRemove(TASK_TEXT_KEY);
          this.ui.setState("idle");
        }
        break;
      case "step_log":
        this.ui.addStep(message.text || "");
        break;
      case "notice":
        this.ui.addStep(message.text || "", true);
        break;
      case "state":
        this.ui.setState(message.state);
        if (message.state === "idle" && storageGet(TASK_KEY) !== "true") this.ui.setActing(false);
        break;
      case "confirm_request":
        this.pendingConfirmation = message.action_id;
        this.ui.confirm(message.summary || "Do you want me to continue?", approved => {
          if (this.pendingConfirmation !== message.action_id) return;
          this.pendingConfirmation = null;
          this.send({ type: "confirm", action_id: message.action_id, approved });
        });
        break;
      case "openrouter_key_request":
        this.ui.askSecret(message.prompt || "Enter a replacement OpenRouter API key.", apiKey => {
          if (!this.sendRaw({
            type: "openrouter_key",
            request_id: message.request_id,
            api_key: apiKey || ""
          })) {
            this.ui.addStep("The connection was lost before the key could be sent. Please reconnect and retry.");
          }
        });
        break;
      case "tool_request":
        void this.handleTool(message);
        break;
      case "error":
        this.ui.addMessage("assistant", message.message || "The service reported an error.");
        break;
      default:
        this.ui.addStep(`Unsupported service event: ${String(message.type || "unknown")}`);
    }
  }

  restoreAfterNavigation() {
    if (storageGet(TASK_KEY) !== "true") return;
    const expectedAt = Number(storageGet(EXPECTED_NAV_KEY) || 0);
    const pending = this.readPending();
    const expected = expectedAt > 0 && Date.now() - expectedAt < 15000;
    this.send({
      type: "resume",
      session_id: this.sessionId,
      interrupted: !expected
    });
    if (!expected) {
      storageRemove(PENDING_KEY);
      storageRemove(EXPECTED_NAV_KEY);
      storageRemove(TASK_KEY);
      storageRemove(TASK_TEXT_KEY);
      return;
    }
    if (pending?.call_id) {
      this.send({
        type: "tool_result",
        call_id: pending.call_id,
        result: "page loaded",
        is_error: false
      });
      storageRemove(PENDING_KEY);
    }
    storageRemove(EXPECTED_NAV_KEY);
    const context = createSnapshot();
    const original = storageGet(TASK_TEXT_KEY) || "";
    this.taskText = original;
    this.send({
      type: "user_message",
      session_id: this.sessionId,
      text: `Continue the previous task after the page navigation. Original request: ${original}`,
      context
    });
  }

  async handleTool(message) {
    if (!this.ready || !this.isOriginAllowed(location.origin)) {
      this.send({
        type: "tool_result",
        call_id: message.call_id,
        is_error: true,
        result: { ref: message.args?.ref ?? null, type: message.name, current_value: null, reason: "This page origin is not allowed." }
      });
      return;
    }
    this.ui.setActing(true);
    const args = message.args || {};
    const pageUrl = location.href;
    if (["click", "navigate"].includes(message.name)) {
      storageSet(EXPECTED_NAV_KEY, String(Date.now()));
      this.savePending(message);
    }
    try {
      if (message.name === "ask_user") {
        this.savePending(message);
        this.ui.askUser(args.question || "Please provide the requested information.", answer => {
          this.send({
            type: "tool_result",
            call_id: message.call_id,
            result: answer,
            is_error: false
          });
          storageRemove(PENDING_KEY);
          storageRemove(EXPECTED_NAV_KEY);
        });
        return;
      }
      const result = await runAction(message.name, args, {
        allowedOrigins: this.allowedOrigins,
        fastMode: () => this.ui.fastMode(),
        highlight: element => this.ui.highlight(element),
        ripple: element => this.ui.ripple(element)
      });
      this.send({
        type: "tool_result",
        call_id: message.call_id,
        result: result.result,
        is_error: result.is_error
      });
      if (message.name === "click" && location.href === pageUrl) {
        storageRemove(EXPECTED_NAV_KEY);
        storageRemove(PENDING_KEY);
      } else if (message.name !== "navigate") {
        storageRemove(EXPECTED_NAV_KEY);
        storageRemove(PENDING_KEY);
      }
      if (message.name === "read_page" && !result.is_error) this.ui.onSnapshot(result.result);
    } finally {
      this.ui.setActing(false);
    }
  }

  sendUser(text, context = {}) {
    this.taskText = text;
    storageSet(TASK_KEY, "true");
    storageSet(TASK_TEXT_KEY, text);
    this.ui.addMessage("user", text);
    this.ui.setState("thinking");
    this.send({
      type: "user_message",
      session_id: this.sessionId,
      text,
      context: { ...context, ...createSnapshot(), app_id: this.config.app }
    });
  }

  sendControl(message) {
    this.send(message);
  }

  send(message) {
    if (this.ready && this.socket?.readyState === WebSocket.OPEN) {
      this.sendRaw(message);
    } else {
      this.messageQueue.push(message);
    }
  }

  sendRaw(message) {
    if (this.socket?.readyState !== WebSocket.OPEN) return false;
    this.socket.send(JSON.stringify(message));
    return true;
  }

  isOriginAllowed(origin) {
    return this.allowedOrigins.includes("*") || this.allowedOrigins.includes(origin);
  }

  flushQueue() {
    while (this.messageQueue.length) this.sendRaw(this.messageQueue.shift());
  }

  savePending(message) {
    storageSet(PENDING_KEY, JSON.stringify({
      call_id: message.call_id,
      name: message.name,
      args: message.args || {}
    }));
  }

  readPending() {
    try { return JSON.parse(storageGet(PENDING_KEY) || "null"); } catch { return null; }
  }

  scheduleReconnect() {
    if (this.timer || this.pageClosing || this.exhausted) {
      const reason = this.pageClosing ? "page unloading"
        : this.exhausted ? "maximum attempts reached"
          : "reconnect already scheduled";
      this.log("reconnect decision", { reconnect: false, reason });
      if (this.exhausted) this.showReconnectPrompt();
      return;
    }
    if (this.retryAttempts >= this.maxReconnectAttempts) {
      this.log("reconnect decision", { reconnect: false, reason: "maximum attempts reached" });
      this.showReconnectPrompt();
      return;
    }
    const attempt = this.retryAttempts + 1;
    const wait = Math.min(30000, 1000 * 2 ** this.retryAttempts);
    this.retryAttempts = attempt;
    this.log("reconnect decision", { reconnect: true, attempt, wait_ms: wait, reason: "unexpected close" });
    this.timer = setTimeout(() => {
      this.timer = null;
      if (this.pageClosing) return;
      this.openSocket();
    }, wait);
  }

  disconnect() {
    // App teardown is a remount boundary; page lifecycle handlers own socket closure.
  }

  closeForPageExit() {
    if (this.pageClosing) return;
    this.pageClosing = true;
    clearTimeout(this.timer);
    this.timer = null;
    const socket = this.socket || window.__parthWs;
    if (!socket || (socket.readyState !== WebSocket.CONNECTING && socket.readyState !== WebSocket.OPEN)) return;
    try {
      socket.close(1000, "Page unloading");
    } catch (error) {
      this.log("close failed", { message: error?.message || String(error) });
    }
  }

  showReconnectPrompt() {
    if (this.exhausted && this.reconnectElementCleanups.length) return;
    this.exhausted = true;
    const text = "Disconnected. Click to reconnect";
    this.ui.setConnection(false);
    this.ui.addStep(text);
    const root = document.querySelector("[data-parth-root]")?.shadowRoot;
    const badge = root?.querySelector(".parth-connection");
    const orb = root?.querySelector(".parth-orb");
    if (badge) {
      badge.textContent = text;
      badge.setAttribute("role", "button");
      badge.setAttribute("tabindex", "0");
      badge.setAttribute("aria-label", text);
      badge.title = text;
      const reconnect = () => this.manualReconnect();
      const onKeyDown = event => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        reconnect();
      };
      badge.addEventListener("click", reconnect);
      badge.addEventListener("keydown", onKeyDown);
      this.reconnectElementCleanups.push(() => {
        badge.removeEventListener("click", reconnect);
        badge.removeEventListener("keydown", onKeyDown);
        badge.removeAttribute("role");
        badge.removeAttribute("tabindex");
        badge.removeAttribute("aria-label");
        badge.removeAttribute("title");
      });
    }
    if (orb) {
      orb.title = text;
      const reconnect = () => this.manualReconnect();
      orb.addEventListener("click", reconnect);
      this.reconnectElementCleanups.push(() => {
        orb.removeEventListener("click", reconnect);
        orb.removeAttribute("title");
      });
    }
  }

  clearReconnectPrompt() {
    for (const cleanup of this.reconnectElementCleanups.splice(0)) cleanup();
    if (this.ui) this.ui.setConnection(this.ready);
  }

  manualReconnect() {
    if (this.pageClosing) return;
    this.clearReconnectPrompt();
    this.exhausted = false;
    this.retryAttempts = 0;
    this.ui.setConnection(false);
    this.log("reconnect decision", { reconnect: true, reason: "user requested reconnect" });
    this.connect();
  }

  log(message, details = {}) {
    console.debug(`[Parth ws ${new Date().toISOString()}] ${message}`, details);
  }

  getHistory() {
    try {
      const items = JSON.parse(storageGet(HISTORY_KEY) || "[]");
      return Array.isArray(items) ? items.slice(-100) : [];
    } catch { return []; }
  }
}
