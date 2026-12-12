import { createSnapshot, resolveRef, isInsideParth } from "./snapshot.js";

const ACTION_LIMIT_MS = 8000;

function originAllowed(origin, allowedOrigins) {
  return allowedOrigins.includes("*") || allowedOrigins.includes(origin);
}

function short(value, max = 120) {
  return String(value ?? "").replace(/\s+/g, " ").trim().slice(0, max);
}

function currentValue(element) {
  if (!element) return null;
  if (isSecret(element)) return "[redacted]";
  return short("value" in element ? element.value : element.innerText || element.textContent, 100);
}

function isSecret(element) {
  const associatedLabels = Array.from(element.labels || []).map(label => label.textContent || "").join(" ");
  return /password|one.?time|otp|verification|card|cvv|cvc|security code/i.test([
    element.type, element.name, element.id, element.autocomplete,
    element.getAttribute("aria-label"), element.getAttribute("placeholder"), associatedLabels
  ].join(" "));
}

function actionError(name, ref, element, reason) {
  return {
    ref: ref ?? null,
    type: name,
    current_value: currentValue(element),
    reason: short(reason, 240)
  };
}

function fireInputEvents(element) {
  const EventType = element.ownerDocument.defaultView.Event;
  element.dispatchEvent(new EventType("input", { bubbles: true, composed: true }));
  element.dispatchEvent(new EventType("change", { bubbles: true, composed: true }));
  element.dispatchEvent(new EventType("blur", { bubbles: true, composed: true }));
}

function nativeSetValue(element, value) {
  const view = element.ownerDocument.defaultView;
  const prototype = element.tagName === "TEXTAREA"
    ? view.HTMLTextAreaElement.prototype
    : element.tagName === "INPUT"
      ? view.HTMLInputElement.prototype
      : element.tagName === "SELECT"
        ? view.HTMLSelectElement.prototype
        : null;
  const setter = prototype && Object.getOwnPropertyDescriptor(prototype, "value")?.set;
  if (setter) setter.call(element, value);
  else element.value = value;
  fireInputEvents(element);
}

function waitForQuiet(maxMs = 3000) {
  return new Promise(resolve => {
    let timer;
    let maxTimer;
    const done = () => {
      observer.disconnect();
      clearTimeout(timer);
      clearTimeout(maxTimer);
      resolve();
    };
    const observer = new MutationObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(done, 300);
    });
    observer.observe(document.documentElement, { subtree: true, childList: true, attributes: true, characterData: true });
    timer = setTimeout(done, 300);
    maxTimer = setTimeout(done, maxMs);
  });
}

function showTarget(element, ui, fast) {
  if (!element) return;
  element.scrollIntoView({ behavior: fast ? "auto" : "smooth", block: "center", inline: "center" });
  if (!fast && ui?.highlight) ui.highlight(element);
}

async function typeText(element, text, fast) {
  const input = String(text ?? "");
  if (element.tagName === "INPUT" && ["date", "month", "week", "time", "datetime-local"].includes(element.type)) {
    nativeSetValue(element, input);
    if (element.value !== input) throw new Error("Provide a valid ISO date or time value");
    return;
  }
  if (element.isContentEditable) {
    element.focus();
    element.textContent = "";
    const total = Math.min(1500, input.length * 22);
    const delay = fast || !input.length ? 0 : Math.min(18, total / input.length);
    for (const character of input) {
      element.append(document.createTextNode(character));
      const InputEventType = element.ownerDocument.defaultView.InputEvent;
      element.dispatchEvent(new InputEventType("input", { bubbles: true, composed: true, data: character, inputType: "insertText" }));
      if (delay) await new Promise(resolve => setTimeout(resolve, delay));
    }
    const EventType = element.ownerDocument.defaultView.Event;
    element.dispatchEvent(new EventType("change", { bubbles: true, composed: true }));
    element.dispatchEvent(new EventType("blur", { bubbles: true, composed: true }));
    return;
  }
  if (!["INPUT", "TEXTAREA"].includes(element.tagName)) {
    throw new Error("Target is not an editable text control");
  }
  element.focus();
  const total = Math.min(1500, input.length * 22);
  const delay = fast || !input.length ? 0 : Math.min(18, total / input.length);
  let current = "";
  for (const character of input) {
    current += character;
    nativeSetValue(element, current);
    if (delay) await new Promise(resolve => setTimeout(resolve, delay));
  }
  nativeSetValue(element, input);
}

async function settle() {
  await waitForQuiet(3000);
}

async function execute(name, args, ui = {}) {
  const ref = args?.ref;
  let element = ref ? resolveRef(ref) : null;
  try {
    if (ref && (!element || isInsideParth(element))) {
      throw new Error("Temporary element reference is missing or expired; read the page again");
    }
    if (element && (element.disabled || element.getAttribute("aria-disabled") === "true")) {
      throw new Error("Element is disabled");
    }
    if (name === "click" && element?.tagName === "A" && element.href && Array.isArray(ui.allowedOrigins)) {
      if (!originAllowed(new URL(element.href, location.href).origin, ui.allowedOrigins)) {
        throw new Error("Link target origin is not allowed by the service");
      }
    }
    const fast = Boolean(ui.fastMode?.());
    if (element) showTarget(element, ui, fast);
    let result;
    switch (name) {
      case "read_page":
        return { result: createSnapshot(), is_error: false };
      case "click": {
        if (!element) throw new Error("A valid ref is required");
        if (!fast && ui.ripple) ui.ripple(element);
        element.click();
        result = `clicked ${ref}`;
        break;
      }
      case "type": {
        if (!element) throw new Error("A valid ref is required");
        if (isSecret(element)) throw new Error("Sensitive fields cannot be filled by the assistant");
        await typeText(element, args.text, fast);
        result = `typed '${short(args.text, 80)}' into ${ref}, value now '${currentValue(element)}'`;
        break;
      }
      case "select": {
        if (element?.tagName !== "SELECT") throw new Error("Target is not a select element");
        const wanted = String(args.option ?? "").trim().toLocaleLowerCase();
        const option = Array.from(element.options).find(item =>
          item.value.trim().toLocaleLowerCase() === wanted || item.text.trim().toLocaleLowerCase() === wanted
        );
        if (!option) throw new Error("No option matches the requested value or label");
        element.value = option.value;
        fireInputEvents(element);
        result = `selected '${short(option.text)}' in ${ref}`;
        break;
      }
      case "press_key": {
        const target = element || document.activeElement;
        if (!target || isInsideParth(target)) throw new Error("No page element is focused");
        const key = String(args.key || "");
        const KeyboardEventType = target.ownerDocument.defaultView.KeyboardEvent;
        target.dispatchEvent(new KeyboardEventType("keydown", { key, bubbles: true, cancelable: true }));
        target.dispatchEvent(new KeyboardEventType("keypress", { key, bubbles: true, cancelable: true }));
        target.dispatchEvent(new KeyboardEventType("keyup", { key, bubbles: true, cancelable: true }));
        result = `pressed ${short(key, 30)}`;
        break;
      }
      case "scroll": {
        window.scrollBy({ top: String(args.direction).toLowerCase() === "up" ? -Math.round(innerHeight * 0.7) : Math.round(innerHeight * 0.7), behavior: fast ? "auto" : "smooth" });
        result = `scrolled ${args.direction}`;
        break;
      }
      case "navigate": {
        if (args.url_or_back === "back") {
          if (Array.isArray(ui.allowedOrigins) && !ui.allowedOrigins.includes("*")) {
            const previous = document.referrer;
            if (!previous || !originAllowed(new URL(previous).origin, ui.allowedOrigins)) {
              throw new Error("Cannot verify that the previous page origin is allowed");
            }
          }
          sessionStorage.setItem("parth.expectedNav", String(Date.now()));
          history.back();
          result = "navigated back";
        } else {
          const target = new URL(String(args.url_or_back), location.href);
          if (!["http:", "https:"].includes(target.protocol)) throw new Error("Only http(s) navigation is allowed");
          if (
            Array.isArray(ui.allowedOrigins)
            && !ui.allowedOrigins.includes("*")
            && !originAllowed(target.origin, ui.allowedOrigins)
          ) {
            throw new Error("Navigation target origin is not allowed by the service");
          }
          sessionStorage.setItem("parth.expectedNav", String(Date.now()));
          location.assign(target.href);
          result = `navigating to ${short(target.href, 160)}`;
        }
        break;
      }
      case "wait_for": {
        const timeout = Math.min(4500, Math.max(100, Number(args.timeout || 5) * 1000));
        const condition = String(args.condition || "");
        const started = Date.now();
        while (Date.now() - started < timeout) {
          if (document.querySelector(condition)) {
            result = `found '${short(condition, 80)}'`;
            break;
          }
          await new Promise(resolve => setTimeout(resolve, 100));
        }
        if (!result) throw new Error(`Timed out waiting for selector '${short(condition, 80)}'`);
        break;
      }
      case "ask_user":
        result = { question: short(args.question, 300), waiting_for_user: true };
        break;
      default:
        throw new Error(`Unsupported UI action: ${name}`);
    }
    if (name !== "navigate") await settle();
    return { result, is_error: false };
  } catch (error) {
    return { result: actionError(name, ref, element, error?.message || "Action failed"), is_error: true };
  }
}

export function runAction(name, args, ui) {
  if (Array.isArray(ui?.allowedOrigins) && !originAllowed(location.origin, ui.allowedOrigins)) {
    return Promise.resolve({
      result: actionError(name, args?.ref, resolveRef(args?.ref), "Current page origin is not allowed by the service"),
      is_error: true
    });
  }
  return new Promise(resolve => {
    const timer = setTimeout(() => resolve({
      result: actionError(name, args?.ref, resolveRef(args?.ref), "Action exceeded the 8 second limit"),
      is_error: true
    }), ACTION_LIMIT_MS);
    execute(name, args || {}, ui).then(resolve).catch(error => resolve({
      result: actionError(name, args?.ref, resolveRef(args?.ref), error?.message || "Action failed"),
      is_error: true
    })).finally(() => clearTimeout(timer));
  });
}

