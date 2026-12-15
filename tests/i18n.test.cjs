const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const staticRoot = path.join(root, "app/static");
const read = name => fs.readFileSync(path.join(staticRoot, name), "utf8");
const messages = lang => JSON.parse(read(`locales/${lang}.json`));
const languages = JSON.parse(read("locales/index.json")).languages;
const supported = Object.keys(languages);
const syntheticAdminToken = "0123456789abcdef".repeat(4);

class Element {
  constructor(tag = "div") {
    this.tagName = tag;
    this.children = [];
    this.dataset = {};
    this.textContent = "";
    this.value = "";
    this.hidden = false;
    this.attributes = {};
    this.handlers = {};
    this.classList = {toggle() {}};
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(type, handler) { this.handlers[type] = handler; }
  showModal() { this.open = true; }
  close() { this.open = false; this.handlers.close?.(); }
  focus() {}
  set innerHTML(_) { throw new Error("HTML injection is forbidden"); }
}

async function harness(browserLanguage = "en", savedLanguage) {
  const ids = new Map();
  const translated = [];
  const aria = [];
  const nav = [];
  for (const match of read("index.html").matchAll(/<([a-z][a-z0-9-]*)\b([^>]*)>/g)) {
    const attrs = Object.fromEntries([...match[2].matchAll(/([a-z][a-z0-9-]*)="([^"]*)"/g)].map(m => [m[1], m[2]]));
    const node = new Element(match[1]);
    node.hidden = /\bhidden\b/.test(match[2]);
    if (attrs.id) ids.set(attrs.id, node);
    if (attrs["data-i18n"]) { node.dataset.i18n = attrs["data-i18n"]; translated.push(node); }
    if (attrs["data-i18n-aria"]) { node.dataset.i18nAria = attrs["data-i18n-aria"]; aria.push(node); }
    if (attrs["data-page"]) { node.dataset.page = attrs["data-page"]; nav.push(node); }
  }
  const document = {
    documentElement: {lang: "en"},
    getElementById: id => ids.get(id),
    createElement: tag => new Element(tag),
    querySelectorAll: selector => selector === "[data-i18n]" ? translated :
      selector === "[data-i18n-aria]" ? aria : selector === "nav button" ? nav : [],
  };
  const preferences = new Map(savedLanguage ? [["mailrelay.language", savedLanguage]] : []);
  const requests = [];
  const configuration = {
    schema_version: 1, hostname: "relay.example.org", default_profile: "smtp",
    profiles: [{id: "smtp", name: "Operator supplied name", kind: "smtp", server: "smtp.example.org",
      port: 587, security: "starttls", username: "", secret_file: "", tenant_id: "", client_id: ""}], hosts: [],
  };
  const context = vm.createContext({
    window: {addEventListener() {}, isSecureContext: true}, document, navigator: {language: browserLanguage},
    localStorage: {getItem: key => preferences.get(key) || null, setItem: (key, value) => preferences.set(key, value)},
    Intl, Date, Map, JSON, Object, String, Number, Error, Promise, structuredClone,
    setInterval() {}, Blob, URL, confirm() { return false; },
    fetch: async (url, options = {}) => {
      requests.push({url, method: options.method || "GET"});
      let data;
      if (url.startsWith("/static/locales/")) data = JSON.parse(read(url.replace("/static/", "")));
      else if (options.headers?.["X-Mailrelay-Admin-Token"] !== syntheticAdminToken) {
        return {ok: false, json: async () => ({error_code: "admin_auth_required"})};
      }
      else if (url === "/api/me") data = {display_name: "admin", attributed: false};
      else if (url === "/api/config") data = {config: configuration, draft: {yaml: "original YAML", revision: "draft-v1"},
        active_revision: "active-v0", activation_available: false, management: "standalone", read_only: false, source_type: "standalone"};
      else if (url === "/api/status") data = {state: "unknown"};
      else if (url === "/api/history") data = [];
      else throw new Error("Unexpected request: " + url);
      return {ok: true, json: async () => structuredClone(data)};
    },
  });
  vm.runInContext(read("i18n.js"), context);
  await context.window.MailrelayI18n.ready;
  return {context, document, ids, requests, preferences, i18n: context.window.MailrelayI18n};
}

async function unlock(ids, token = syntheticAdminToken) {
  ids.get("admin-token").value = token;
  await ids.get("admin-access-form").onsubmit({preventDefault() {}});
}

test("admin access sends the token only in API headers and locks sensitive state", async () => {
  const {context, ids, requests, preferences} = await harness();
  vm.runInContext(read("app.js"), context);
  assert.equal(ids.get("shell").hidden, true);
  assert.equal(requests.some(r => r.url.startsWith("/api/")), false);
  await unlock(ids, "f".repeat(64));
  assert.equal(ids.get("shell").hidden, true);
  assert.equal(ids.get("admin-token").value, "");
  const fetch = context.fetch;
  context.fetch = async (url, options) => {
    assert.equal(options.headers["X-Mailrelay-Admin-Token"], syntheticAdminToken);
    assert.ok(!url.includes(syntheticAdminToken));
    assert.ok(!options.body?.includes(syntheticAdminToken));
    assert.equal(options.redirect, "error");
    if (url === "/api/bundle") return {ok: true, blob: async () => "synthetic zip"};
    return fetch(url, options);
  };
  await unlock(ids);
  assert.equal(ids.get("shell").hidden, false);
  assert.equal(await vm.runInContext('api("bundle", undefined, true)', context), "synthetic zip");
  assert.equal(ids.get("admin-token").value, "");
  assert.ok(!JSON.stringify([...preferences]).includes(syntheticAdminToken));
  ids.get("admin-lock").onclick();
  assert.equal(ids.get("shell").hidden, true);
  assert.equal(ids.get("content").children.length, 0);
  assert.equal(vm.runInContext("state.config", context), null);
  await assert.rejects(vm.runInContext('api("config")', context));
});

test("English and German have matching keys and placeholders", () => {
  const en = messages("en");
  assert.ok(supported.includes("en") && supported.includes("de"));
  const placeholders = value => [...String(value).matchAll(/\{([a-zA-Z0-9_]+)\}/g)].map(m => m[1]).sort();
  for (const language of supported) {
    const translated = messages(language);
    assert.deepEqual(Object.keys(en).sort(), Object.keys(translated).sort());
    for (const key of Object.keys(en)) {
      if (typeof en[key] === "string") {
        assert.equal(typeof translated[key], "string", key);
        assert.deepEqual(placeholders(en[key]), placeholders(translated[key]), key);
      } else {
        assert.ok(Object.hasOwn(translated[key], "other"), key);
        const categories = new Intl.PluralRules(languages[language].locale).resolvedOptions().pluralCategories;
        for (const variant of Object.keys(translated[key])) {
          assert.ok(categories.includes(variant), `${language}: ${key}.${variant}`);
          assert.deepEqual(placeholders(en[key].other), placeholders(translated[key][variant]), key);
        }
      }
    }
  }
});

test("all static and dynamic message IDs exist in both catalogs", () => {
  const keys = new Set();
  for (const file of ["app.js", "setup.js"]) {
    for (const match of read(file).matchAll(/\bt\("([a-z0-9_.]+)"(?=\s*[,\)])/g)) keys.add(match[1]);
  }
  for (const match of read("index.html").matchAll(/data-i18n(?:-aria)?="([a-z0-9_.]+)"/g)) keys.add(match[1]);
  for (const source of ["ansible", "standalone", "replica"]) keys.add("source." + source);
  const api = fs.readFileSync(path.join(root, "app/api.py"), "utf8");
  for (const match of api.matchAll(/failure\("([a-z_]+)"/g)) keys.add("error." + match[1]);
  for (const language of supported) {
    const catalog = messages(language);
    for (const key of keys) assert.ok(Object.hasOwn(catalog, key), `${language}: ${key}`);
  }
});

test("browser preference, explicit preference and English fallback", async () => {
  assert.equal((await harness("de-DE")).document.documentElement.lang, "de");
  const unsupported = ["fr", "ja", "zz"].find(code => !supported.includes(code));
  assert.equal((await harness(unsupported + "-ZZ")).document.documentElement.lang, "en");
  assert.equal((await harness("de-DE", "en")).document.documentElement.lang, "en");
  const {i18n, requests} = await harness();
  const before = requests.length;
  await assert.rejects(i18n.setLanguage("../../secrets"));
  assert.equal(requests.length, before);
});

test("plural messages and placeholders remain text", async () => {
  const {i18n} = await harness();
  assert.match(i18n.t("hosts.entries", {count: 1}), /^1 entry ·/);
  assert.match(i18n.t("hosts.entries", {count: 2}), /^2 entries ·/);
  await i18n.setLanguage("de");
  assert.match(i18n.t("hosts.entries", {count: 1}), /^1 Eintrag ·/);
  assert.match(i18n.t("hosts.entries", {count: 2}), /^2 Einträge ·/);
  assert.ok(i18n.t("ownership.read_only", {source: "<b>operator</b>"}).includes("<b>operator</b>"));
});

test("a language switch preserves unsaved YAML, revisions and activation lock", async () => {
  const {context, document, ids, requests, preferences} = await harness();
  vm.runInContext(read("setup.js"), context);
  vm.runInContext(read("app.js"), context);
  await unlock(ids);
  await vm.runInContext('navigate("yaml")', context);
  const findEditor = node => node.tagName === "textarea" ? node : node.children.map(findEditor).find(Boolean);
  const editor = findEditor(ids.get("content"));
  assert.ok(editor);
  editor.value = "unsaved: operator-data";
  editor.oninput();
  const configBefore = vm.runInContext("JSON.stringify(state.config)", context);
  const revisionBefore = vm.runInContext("state.revision", context);
  requests.length = 0;
  const selector = ids.get("language");
  selector.value = "de";
  await selector.onchange({target: selector});
  assert.equal(document.documentElement.lang, "de");
  assert.equal(ids.get("page-title").textContent, "YAML-Konfiguration");
  assert.equal(findEditor(ids.get("content")).value, "unsaved: operator-data");
  assert.equal(vm.runInContext("state.dirty && state.yamlDirty", context), true);
  assert.equal(vm.runInContext("state.revision", context), revisionBefore);
  assert.equal(vm.runInContext("JSON.stringify(state.config)", context), configBefore);
  assert.equal(ids.get("activate").disabled, true);
  assert.equal(preferences.get("mailrelay.language"), "de");
  assert.ok(requests.every(request => request.method === "GET"));
  selector.value = "en";
  await selector.onchange({target: selector});
  assert.equal(ids.get("page-title").textContent, "YAML configuration");
  assert.equal(findEditor(ids.get("content")).value, "unsaved: operator-data");
});

test("standalone credential input is blank, sent once and cleared without entering config or storage", async () => {
  const {context, ids, preferences} = await harness();
  vm.runInContext(read("setup.js"), context);
  vm.runInContext(read("app.js"), context);
  await unlock(ids);
  vm.runInContext("state.accountEditingAvailable=true", context);
  const originalFetch=context.fetch;
  let writes=0;
  const canary="synthetic-browser-once-only-secret";
  context.fetch=async (url, options={})=>{
    if(url==="/api/accounts/smtp")return {ok:true,json:async()=>({account:{networks:["127.0.0.1/32"],senders:["host@example.org"],recipients:[]}})};
    if(url==="/api/accounts"){
      const body=JSON.parse(options.body);assert.equal(body.secret,canary);writes++;
      assert.equal(Object.hasOwn(body.profile,"secret_file"),false);
      return {ok:true,json:async()=>({ok:true,account:{profile:{...body.profile,secret_file:"/run/secrets/gui_smtp_test",binding_version:"a".repeat(32)}}})};
    }
    if(url==="/api/validate"){
      const body=JSON.parse(options.body);assert.ok(!options.body.includes(canary));
      return {ok:true,json:async()=>({config:body.config,yaml:"normalised non-secret YAML"})};
    }
    return originalFetch(url,options);
  };
  await vm.runInContext("editProfile(0)", context);
  const inputs=ids.get("fields").children.flatMap(node=>node.children).filter(node=>node.name);
  const input=name=>inputs.find(node=>node.name===name);
  assert.equal(input("replacement").value,"");
  assert.equal(input("replacement").type,"password");
  input("replacement").value=canary;
  input("username").value="account@example.org";
  await ids.get("edit-form").onsubmit({preventDefault(){}});
  assert.equal(writes,1);
  assert.equal(input("replacement").value,"");
  assert.equal(input("credential_file").value,"");
  assert.ok(!vm.runInContext("JSON.stringify(state)",context).includes(canary));
  assert.ok(!JSON.stringify([...preferences]).includes(canary));
  assert.equal(vm.runInContext("state.dirty",context),true);
  assert.equal(ids.get("dialog").open,false);
});
