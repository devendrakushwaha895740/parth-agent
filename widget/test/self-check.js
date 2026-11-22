import { createSnapshot } from "../snapshot.js";
import { runAction } from "../actions.js";

const output = document.querySelector("#self-check");
const results = [];

function assert(condition, message) {
  results.push(`${condition ? "PASS" : "FAIL"} ${message}`);
  if (!condition) throw Object.assign(new Error(message), { checkRecorded: true });
}

function find(label, role) {
  const snapshot = createSnapshot();
  return snapshot.elements.find(element => element.label.toLowerCase() === label.toLowerCase() && (!role || element.role === role));
}

async function action(name, args) {
  const response = await runAction(name, args, { fastMode: () => true });
  const detail = typeof response.result === "string"
    ? response.result
    : response.result?.elements
      ? `${response.result.elements.length} elements`
      : response.result?.reason || "completed";
  assert(!response.is_error, `${name}: ${detail}`);
  return response.result;
}

async function run() {
  try {
    let snapshot = createSnapshot();
    assert(snapshot.headings.includes("Parth generic UI test portal"), "snapshot sees headings");
    assert(snapshot.alerts.some(text => text.includes("Demo alert")), "snapshot sees visible alert");
    assert(snapshot.tables[0]?.headers.join(" ").includes("Request"), "snapshot includes table headers");
    assert(find("Employee name", "textbox"), "snapshot finds the text field");
    assert(find("Start date", "textbox"), "snapshot finds the date field");
    assert(find("Department", "combobox"), "snapshot finds the select");
    const secret = snapshot.elements.find(element => element.label === "One-time code");
    assert(secret?.sensitive && secret.value === "", "snapshot redacts one-time-code values");
    const secretAction = await runAction("type", { ref: secret.ref, text: "do-not-fill" }, { fastMode: () => true });
    assert(secretAction.is_error && document.querySelector("#test-otp").value === "local-test-value", "type rejects a sensitive field");

    await action("type", { ref: find("Employee name").ref, text: "Parth Test" });
    assert(document.querySelector("#employee-name").value === "Parth Test", "type updates the native input");
    await action("type", { ref: find("Start date").ref, text: "2026-11-21" });
    assert(document.querySelector("#start-date").value === "2026-11-21", "date uses ISO value");
    await action("select", { ref: find("Department").ref, option: "Engineering" });
    assert(document.querySelector("#department").value === "engineering", "select matches visible option text");
    await action("click", { ref: find("Notify manager").ref });
    assert(document.querySelector("#notify").checked, "click toggles checkbox");
    await action("click", { ref: find("Equipment").ref });
    assert(document.querySelector('input[value="equipment"]').checked, "click selects radio");

    await action("click", { ref: find("Custom team").ref });
    snapshot = createSnapshot();
    const design = snapshot.elements.find(element => element.label === "Design team");
    assert(Boolean(design), "snapshot includes custom dropdown option after opening");
    await action("click", { ref: design.ref });
    assert(document.querySelector("#custom-dropdown").textContent === "Design team", "custom dropdown option works");
    await action("click", { ref: find("Add table row").ref });
    await action("wait_for", { condition: "#result-row", timeout: 2 });
    assert(document.querySelectorAll("#request-table tbody tr").length === 2, "button adds a table row");
    await action("scroll", { direction: "down" });
    await action("press_key", { key: "Tab" });
    assert((await action("read_page", {})).elements.length > 5, "read_page returns compact interactive elements");
    assert((await action("ask_user", { question: "Test question" })).waiting_for_user, "ask_user returns a user prompt");
    const target = new URL(location.href);
    target.hash = "parth-self-check-navigation";
    await action("navigate", { url_or_back: target.href });
    assert(location.hash === "#parth-self-check-navigation", "navigate handles a same-page URL");
    sessionStorage.removeItem("parth.expectedNav");
  } catch (error) {
    if (!error.checkRecorded) results.push(`FAIL ${error.message}`);
  }
  output.textContent = results.join("\n");
  output.dataset.result = results.some(line => line.startsWith("FAIL")) ? "failed" : "passed";
  output.style.color = output.dataset.result === "passed" ? "#176b35" : "#b42318";
}

run();
