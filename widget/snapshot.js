const INTERACTIVE_SELECTOR = [
  "a",
  "button",
  "input",
  "select",
  "textarea",
  '[role="button"]',
  '[role="link"]',
  '[role="checkbox"]',
  '[role="radio"]',
  '[role="tab"]',
  '[role="menuitem"]',
  '[role="option"]',
  '[role="combobox"]',
  "[contenteditable='true']",
  "[onclick]",
  "summary"
].join(",");

const SECRET_PATTERN = /\b(password|passcode|otp|one.?time|verification code|card|cvv|cvc|security code|credit|debit|cc[-_]?number|cc[-_]?csc|cc[-_]?exp)\b/i;
const MAX_ELEMENTS = 60;
const MAX_TEXT = 120;
let refMap = new Map();
let elementRefs = new WeakMap();

function shortText(value, max = MAX_TEXT) {
  return String(value || "").replace(/\s+/g, " ").trim().slice(0, max);
}

function labelText(label) {
  const clone = label.cloneNode(true);
  clone.querySelectorAll("input,select,textarea,button").forEach(control => control.remove());
  return shortText(clone.innerText || clone.textContent);
}

function isParthNode(node) {
  let current = node && (node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement);
  while (current) {
    if (current.hasAttribute && current.hasAttribute("data-parth-root")) return true;
    current = current.parentElement || (current.getRootNode && current.getRootNode().host) || null;
  }
  return false;
}

function isVisible(element) {
  if (!element || element.nodeType !== 1 || isParthNode(element)) return false;
  const style = element.ownerDocument.defaultView.getComputedStyle(element);
  if (style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse") return false;
  if (Number(style.opacity) === 0 || element.closest("[hidden],[aria-hidden='true']")) return false;
  return Array.from(element.getClientRects()).some(rect => rect.width > 0 && rect.height > 0);
}

function inViewport(element) {
  const rect = element.getBoundingClientRect();
  const view = element.ownerDocument.defaultView;
  return rect.bottom > 0 && rect.right > 0 && rect.top < view.innerHeight && rect.left < view.innerWidth;
}

function labelledBy(element) {
  const tree = element.getRootNode();
  const findById = id => tree.getElementById?.(id) || element.ownerDocument.getElementById(id);
  const ids = (element.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean);
  if (ids.length) {
    const text = ids.map(id => findById(id)?.textContent || "").join(" ");
    if (shortText(text)) return shortText(text);
  }
  const id = element.id;
  if (id) {
    const label = tree.querySelector?.(`label[for="${CSS.escape(id)}"]`) || element.ownerDocument.querySelector(`label[for="${CSS.escape(id)}"]`);
    if (label && labelText(label)) return labelText(label);
  }
  const wrappingLabel = element.closest("label");
  if (wrappingLabel && labelText(wrappingLabel)) return labelText(wrappingLabel);
  for (const attr of ["aria-label", "placeholder", "title"]) {
    const value = shortText(element.getAttribute(attr));
    if (value) return value;
  }
  const ownText = shortText(element.innerText || element.value || element.textContent);
  if (ownText) return ownText;
  let sibling = element.previousElementSibling;
  while (sibling) {
    const value = shortText(sibling.innerText || sibling.textContent);
    if (value) return value;
    sibling = sibling.previousElementSibling;
  }
  return shortText(element.parentElement?.innerText || element.parentElement?.textContent);
}

function roleOf(element) {
  const explicit = element.getAttribute("role");
  if (explicit) return explicit;
  const tag = element.tagName.toLowerCase();
  if (tag === "a") return "link";
  if (tag === "button" || tag === "summary") return "button";
  if (tag === "textarea") return "textbox";
  if (tag === "select") return element.multiple ? "listbox" : "combobox";
  if (tag === "input") {
    const type = (element.type || "text").toLowerCase();
    if (["checkbox", "radio", "button", "submit", "reset"].includes(type)) return type;
    return "textbox";
  }
  if (element.isContentEditable) return "textbox";
  return "button";
}

function secretField(element, label) {
  const attrs = [
    element.type,
    element.name,
    element.id,
    element.autocomplete,
    element.getAttribute("aria-label"),
    label
  ].join(" ");
  return SECRET_PATTERN.test(attrs);
}

function collectRoots(root, callback) {
  const visited = new Set();
  function walk(current) {
    if (!current || visited.has(current)) return;
    visited.add(current);
    callback(current);
    for (const element of current.querySelectorAll("*")) {
      if (element.shadowRoot) walk(element.shadowRoot);
      if (element.tagName === "IFRAME") {
        try {
          walk(element.contentDocument);
        } catch {
          // Cross-origin frames are intentionally inaccessible.
        }
      }
    }
  }
  walk(root);
}

function collectText(root, selector, limit) {
  const values = [];
  collectRoots(root, current => {
    for (const element of current.querySelectorAll(selector)) {
      if (values.length >= limit) return;
      if (isVisible(element)) {
        const text = shortText(element.innerText || element.textContent, 180);
        if (text) values.push(text);
      }
    }
  });
  return values.slice(0, limit);
}

function collectTables(root) {
  const tables = [];
  collectRoots(root, current => {
    for (const table of current.querySelectorAll("table")) {
      if (tables.length >= 5) return;
      if (!isVisible(table)) continue;
      const rows = Array.from(table.rows).slice(0, 11).map(row =>
        Array.from(row.cells).slice(0, 8).map(cell => shortText(cell.innerText || cell.textContent, 70))
      );
      if (rows.length) tables.push({ headers: rows[0], rows: rows.slice(1, 11) });
    }
  });
  return tables;
}

export function createSnapshot() {
  const doc = document;
  const root = doc;
  refMap = new Map();
  elementRefs = new WeakMap();
  const elements = [];

  collectRoots(root, current => {
    if (elements.length >= MAX_ELEMENTS) return;
    for (const element of current.querySelectorAll(INTERACTIVE_SELECTOR)) {
      if (elements.length >= MAX_ELEMENTS) break;
      if (!isVisible(element) || element.disabled === true) {
        if (!isVisible(element)) continue;
      }
      const label = labelledBy(element);
      const sensitive = secretField(element, label);
      const ref = `e${elements.length + 1}`;
      const value = sensitive ? "" : shortText(
        element.isContentEditable ? element.innerText : ("value" in element ? element.value : ""),
        160
      );
      const data = {
        ref,
        role: roleOf(element),
        label,
        value,
        checked: "checked" in element ? Boolean(element.checked) : undefined,
        disabled: Boolean(element.disabled || element.getAttribute("aria-disabled") === "true"),
        required: Boolean(element.required || element.getAttribute("aria-required") === "true"),
        state: element.disabled || element.getAttribute("aria-disabled") === "true" ? "disabled" : "enabled",
        in_viewport: inViewport(element),
        sensitive
      };
      if ("type" in element && element.type) data.type = shortText(element.type, 30);
      if (element.tagName === "SELECT") {
        data.options = Array.from(element.options).slice(0, 15).map(option => ({
          value: shortText(option.value, 80),
          label: shortText(option.textContent, 80),
          selected: option.selected
        }));
      }
      elements.push(data);
      refMap.set(ref, element);
      elementRefs.set(element, ref);
    }
  });

  const headings = collectText(root, "h1,h2,h3", 8);
  const alerts = collectText(root, '[role="alert"],.alert,.toast,[role="status"]', 8);
  const tables = collectTables(root);
  return {
    url: location.href,
    title: doc.title,
    headings,
    alerts,
    tables,
    elements
  };
}

export function resolveRef(ref) {
  return refMap.get(String(ref)) || null;
}

export function refForElement(element) {
  return elementRefs.get(element) || null;
}

export function isInsideParth(element) {
  return isParthNode(element);
}
