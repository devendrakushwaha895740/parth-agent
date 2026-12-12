(function () {
  "use strict";
  if (document.querySelector("[data-parth-root]")) return;
  const bootToken = {};
  window.__parthBoot = bootToken;
  const script = document.currentScript;
  const scriptUrl = script?.src || new URL("./parth.js", location.href).href;
  const scriptOrigin = new URL(scriptUrl).origin;
  const data = script?.dataset || {};
  const provided = window.ParthConfig || {};
  const findText = selectors => {
    for (const selector of selectors) {
      const element = document.querySelector(selector);
      const text = element?.value || element?.textContent || element?.getAttribute("content");
      if (text && String(text).trim()) return String(text).trim().slice(0, 120);
    }
    return "";
  };
  const userName = data.userName || provided.userName || provided.user?.name || findText([
    "[data-user-name]", "[data-user]", "#userName", "#currentUserName",
    ".user-name", ".navbar .dropdown-toggle", "meta[name='user-name']"
  ]) || "unknown/unverified";
  const userRole = data.userRole || provided.userRole || provided.user?.role || findText([
    "[data-user-role]", "#userRole", ".user-role", "meta[name='user-role']"
  ]) || "unknown/unverified";
  const config = {
    tenant: data.tenant || provided.tenant || provided.tenantId || "demo",
    app: data.app || provided.app || provided.appId || "demo-hrms",
    userName,
    userRole,
    locale: data.locale || provided.locale || document.documentElement.lang || "en",
    serviceUrl: provided.serviceUrl || scriptOrigin,
    websocketUrl: provided.websocketUrl || "",
    token: provided.token || "",
    scriptOrigin,
    widgetBase: new URL(".", scriptUrl).href.replace(/\/$/, "")
  };
 import(`${config.widgetBase}/app.js`).then(({ createParth }) => {
    if (window.__parthBoot !== bootToken) return;
    createParth(config);
  }).catch(error => {
    if (window.__parthBoot === bootToken) console.error("Parth widget could not start:", error);
  });
})();
