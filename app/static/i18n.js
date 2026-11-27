"use strict";

window.MailrelayI18n = (() => {
  const catalogs = new Map();
  const storageKey = "mailrelay.language";
  let manifest;
  let language = "en";
  let selector;

  async function readJson(url) {
    const response = await fetch(url, {cache: "no-store"});
    if (!response.ok) throw new Error("Language resources unavailable.");
    return response.json();
  }

  async function catalog(id) {
    if (!Object.hasOwn(manifest.languages, id)) throw new Error("Unsupported language.");
    if (!catalogs.has(id)) {
      const data = await readJson(`/static/locales/${encodeURIComponent(id)}.json`);
      if (!data || typeof data !== "object" || Array.isArray(data)) {
        throw new Error("Invalid language resources.");
      }
      catalogs.set(id, data);
    }
    return catalogs.get(id);
  }

  function t(key, parameters = {}) {
    const selected = catalogs.get(language) || {};
    const fallback = catalogs.get("en") || {};
    let value = Object.hasOwn(selected, key) ? selected[key] : fallback[key];
    if (value && typeof value === "object" && !Array.isArray(value)) {
      const plural = new Intl.PluralRules(language).select(Number(parameters.count));
      value = value[plural] || value.other;
    }
    if (typeof value !== "string") return key;
    return value.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, name) =>
      Object.hasOwn(parameters, name) ? String(parameters[name]) : match);
  }

  function translateDocument() {
    document.documentElement.lang = language;
    document.querySelectorAll("[data-i18n]").forEach(node => {
      node.textContent = t(node.dataset.i18n);
    });
    document.querySelectorAll("[data-i18n-aria]").forEach(node => {
      node.setAttribute("aria-label", t(node.dataset.i18nAria));
    });
    if (selector) selector.value = language;
  }

  async function setLanguage(id) {
    await catalog(id);
    language = id;
    try { localStorage.setItem(storageKey, id); } catch { /* Preference storage is optional. */ }
    translateDocument();
  }

  async function initialize() {
    manifest = await readJson("/static/locales/index.json");
    if (manifest.fallback !== "en" || !Object.hasOwn(manifest.languages, "en") ||
        Object.keys(manifest.languages).some(id => !/^[a-z]{2}(?:-[A-Z]{2})?$/.test(id))) {
      throw new Error("Invalid language manifest.");
    }
    await catalog("en");
    let saved;
    try { saved = localStorage.getItem(storageKey); } catch { /* Use browser preference. */ }
    const preferred = (navigator.language || "en").split("-")[0].toLowerCase();
    const selected = Object.hasOwn(manifest.languages, saved || "") ? saved :
      Object.hasOwn(manifest.languages, preferred) ? preferred : "en";
    selector = document.getElementById("language");
    if (selector) {
      selector.replaceChildren();
      Object.entries(manifest.languages).forEach(([id, data]) => {
        const option = document.createElement("option");
        option.value = id;
        option.textContent = data.label;
        selector.append(option);
      });
    }
    try { await setLanguage(selected); } catch { await setLanguage("en"); }
  }

  function formatDate(timestamp) {
    const locale = manifest.languages[language].locale;
    return new Intl.DateTimeFormat(locale, {dateStyle: "medium", timeStyle: "medium"})
      .format(new Date(timestamp));
  }

  return Object.freeze({ready: initialize(), t, setLanguage, translateDocument, formatDate,
    get language() { return language; }});
})();
