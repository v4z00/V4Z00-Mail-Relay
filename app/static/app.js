"use strict";
const $ = id => document.getElementById(id);
const i18n = window.MailrelayI18n;
const t = (key, parameters) => i18n.t(key, parameters);
const initialState = {page:"overview", config:null, yaml:"", revision:"", active:"", dirty:false, yamlDirty:false, readonly:false, status:null};
let state = {...initialState};
let adminToken = "";
let adminSession = 0;
function pageTitles(){return {overview:[t("ui.overview"),t("ui.system_mail_in_one_place_with_clear_rules_and_a_traceable_change_history")],hosts:[t("ui.hosts"),t("ui.choose_which_systems_may_send_mail_and_which_sender_address_they_use")],profiles:[t("ui.delivery_profiles"),t("ui.manage_central_delivery_through_microsoft_365_or_an_smtp_provider")],yaml:[t("ui.yaml_configuration"),t("ui.the_same_configuration_as_the_forms_validate_save_and_explicitly_activate_a_revision")],history:[t("ui.change_log"),t("ui.see_who_changed_what_and_when_the_latest_200_entries")],setup:[t("ui.setup"),t("ui.docker_smtp_and_ansible_essential_setup_steps")]};}
function el(tag,text,cls){const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(cls)node.className=cls;return node;}
function button(text,fn,cls=""){const node=el("button",text,cls);node.type="button";node.onclick=()=>Promise.resolve().then(fn).catch(error=>notice(error.message,true));return node;}
function notice(text,error=false){$("notice").textContent=text;$("notice").className=error?"failure":"";$("notice").hidden=false;}
async function api(path, body, asBlob = false) {
  if (!adminToken) throw new Error(t("error.admin_auth_required"));
  const session = adminSession;
  const headers = {"X-Mailrelay-Admin-Token": adminToken};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch("/api/" + path, {
      method: body === undefined ? "GET" : "POST",
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      redirect: "error",
    });
  } catch { throw new Error(t("error.request_failed")); }
  let result;
  try { result = await (response.ok && asBlob ? response.blob() : response.json()); }
  catch { throw new Error(t("ui.cannot_read_the_server_response")); }
  if (session !== adminSession) throw new Error(t("error.admin_auth_required"));
  if (!response.ok) {
    const key = "error." + (result.error_code || "request_failed");
    const translated = t(key);
    const message = translated === key ? t("error.request_failed") : translated;
    if (["admin_auth_required", "admin_auth_unavailable"].includes(result.error_code)) {
      lockAdmin(message);
    }
    throw new Error(message);
  }
  return result;
}

function lockAdmin(error = "") {
  adminToken = "";
  adminSession++;
  state = {...initialState};
  if ($("dialog").open) $("dialog").close();
  $("content").replaceChildren();
  $("identity").textContent = "";
  $("avatar").textContent = "";
  $("revision").textContent = "";
  $("notice").textContent = "";
  $("notice").hidden = true;
  $("shell").hidden = true;
  $("admin-error").textContent = error;
  $("admin-access").hidden = false;
  $("admin-token").focus();
}

function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = el("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}
function writable(node){node.disabled=state.readonly;return node;}
function markDirty(){state.dirty=true;updateActions();}
function updateActions(){$("save").disabled=state.readonly||!state.config||!state.dirty;$("activate").disabled=!state.activationAvailable||state.readonly||!state.config||state.dirty||state.revision===state.active;$("revision").textContent=state.dirty?t("ui.unsaved_changes"):t("ui.draft")+state.revision.slice(0,10);}
async function loadConfig(){const data=await api("config");state.config=data.config;state.yaml=data.draft.yaml;state.revision=data.draft.revision;state.active=data.active_revision;state.readonly=data.read_only;state.activationAvailable=data.activation_available;state.accountEditingAvailable=data.account_editing_available;state.sourceType=data.source_type;state.source=t("source."+data.source_type);state.dirty=false;state.yamlDirty=false;updateOwnership();updateActions();}
async function enter(){
  state.identity=await api("me");
  updateIdentity();
  await loadConfig();
  await refreshStatus();
  if (!adminToken) return;
  await render();
  $("admin-access").hidden=true;
  $("shell").hidden=false;
}
async function refreshStatus(){try{state.status=await api("status");}catch{return;}if(state.page==="overview")renderOverview();}
function panel(title,description,action){const box=el("section",undefined,"panel");const head=el("div",undefined,"panel-head"),copy=el("div");copy.append(el("h2",title));if(description)copy.append(el("p",description));head.append(copy);if(action)head.append(action);box.append(head);return box;}
function row(label,value){const node=el("div",undefined,"info-row");node.append(el("span",label),el("strong",value));return node;}
function empty(title,text,action){const node=el("div",undefined,"empty");node.append(el("h2",title),el("p",text));if(action)node.append(action);return node;}
function table(headings){const wrap=el("div",undefined,"table-wrap"),t=el("table"),head=el("thead"),tr=el("tr"),body=el("tbody");headings.forEach(h=>tr.append(el("th",h)));head.append(tr);t.append(head,body);wrap.append(t);return {wrap,body};}
async function validated(candidate){const data=await api("validate",{config:candidate});state.config=data.config;state.yaml=data.yaml;state.yamlDirty=false;markDirty();}
async function syncYaml(){if(!state.yamlDirty)return;const data=await api("validate",{yaml:state.yaml});state.config=data.config;state.yaml=data.yaml;state.yamlDirty=false;}
async function navigate(page){if(state.yamlDirty){await syncYaml();}state.page=page;$("notice").hidden=true;await render();}
async function render(){$("breadcrumb").textContent=pageTitles()[state.page][0];$("page-title").textContent=pageTitles()[state.page][0];$("page-description").textContent=pageTitles()[state.page][1];document.querySelectorAll("nav button").forEach(b=>b.classList.toggle("selected",b.dataset.page===state.page));$("content").replaceChildren();updateActions();if(state.page==="overview")renderOverview();if(state.page==="hosts")renderHosts();if(state.page==="profiles")renderProfiles();if(state.page==="yaml")renderYaml();if(state.page==="history")await renderHistory();if(state.page==="setup")renderSetup();}
function renderOverview(){if(state.page!=="overview")return;const root=$("content");root.replaceChildren();if(!state.config){root.append(empty(t("ui.no_configuration_yet"),t("ui.start_with_an_empty_rule_set_no_hosts_are_authorised_until_activation"),writable(button(t("ui.start_configuration"),async()=>{await validated({schema_version:1,hostname:"relay.example.org",default_profile:"smtp",profiles:[{id:"smtp",name:t("ui.smtp_profile"),kind:"smtp",server:"smtp.example.org",port:587,security:"starttls",username:"",secret_file:"",tenant_id:"",client_id:""}],hosts:[]});await render();},"primary"))));return;}const status=state.status||{},ready=status.state==="ready"&&!status.stale;const cards=el("div",undefined,"cards");const entries=[[t("ui.enabled_hosts"),String(state.config.hosts.filter(h=>h.enabled).length),t("ui.explicitly_authorised_systems")],[t("ui.mail_service"),ready?t("ui.ready"):status.stale?t("ui.stale_status"):t("ui.not_verified"),ready?t("ui.ingress_and_the_local_queue_are_reachable"):t("ui.no_verified_service_status_yet")],[t("ui.queue"),Number.isInteger(status.queue_count)?String(status.queue_count):"—",t("ui.messages_on_this_node_the_queue_is_not_shared")]];entries.forEach(([label,value,hint])=>{const card=el("section",undefined,"card");card.append(el("div",label,"card-label"),el("div",value,"card-value"+(value.length>8?" text":"")),el("p",hint));cards.append(card);});root.append(cards);const columns=el("div",undefined,"two-col"),flow=panel(t("ui.the_message_route"),t("ui.central_credentials_stay_on_the_relay")),steps=el("div",undefined,"flow");[[t("ui.your_hosts"),t("ui.ip_authorisation")],["Mail Relay",t("ui.tls_and_a_persistent_queue")],[t("ui.mail_service"),t("ui.oauth_or_smtp")]].forEach(([title,sub],i)=>{if(i)steps.append(el("div",undefined,"flow-line"));const step=el("div",title,"flow-step");step.append(el("small",sub));steps.append(step);});flow.append(steps,el("p",t("ui.postfix_retries_delivery_when_a_connection_fails_the_virtual_ip_does_not_replicate_queue"),"hint"));const system=panel(t("ui.configuration_status"),t("ui.draft_and_active_revisions_remain_separate"));system.append(row(t("ui.source"),state.source),row(t("ui.relay_hostname"),state.config.hostname),row(t("ui.delivery_profiles"),String(state.config.profiles.length)),row(t("ui.configuration"),state.dirty?t("ui.unsaved_draft"):state.revision===state.active?t("ui.active_revision_matches_the_draft"):t("ui.draft_not_yet_activated")),row(t("ui.node_revision"),status.revision?status.revision.slice(0,10):t("ui.not_reported_yet")));columns.append(flow,system);root.append(columns);const settings=panel(t("ui.general_settings"),t("ui.relay_hostname_and_default_profile_for_local_delivery_reports"),writable(button(t("ui.edit"),editSettings)));settings.append(row(t("ui.default_profile"),state.config.default_profile));root.append(settings);}
function requireConfig(){if(state.config)return true;$("content").append(empty(t("ui.start_a_configuration_first"),t("ui.open_overview_and_create_a_rule_set")));return false;}
function renderHosts(){if(!requireConfig())return;const box=panel(t("ui.authorised_hosts"),t("hosts.entries",{count:state.config.hosts.length}),writable(button(t("ui.add_host"),()=>editHost(),"primary")));if(!state.config.hosts.length){box.append(empty(t("ui.your_host_list_starts_here"),t("ui.use_individual_ips_as_32_or_128_networks_networks_must_not_overlap")));}else{const {wrap,body}=table([t("ui.host"),t("ui.source_network"),t("ui.sender"),t("ui.profile"),t("ui.status"),""]);state.config.hosts.forEach((host,index)=>{const tr=el("tr"),name=el("td",host.name);name.append(el("small",host.id));tr.append(name,el("td",host.networks.join(", ")),el("td",host.sender||t("ui.unchanged")),el("td",host.profile));const status=el("td");status.append(el("span",host.enabled?t("ui.enabled"):t("ui.disabled"),"badge"+(host.enabled?"":" neutral")));const actions=el("td");actions.append(writable(button(t("ui.edit"),()=>editHost(index))),writable(button(t("ui.remove"),async()=>{if(!confirm(t("ui.remove_this_host_from_the_draft")))return;const next=structuredClone(state.config);next.hosts.splice(index,1);await validated(next);renderHostsPage();},"danger")));tr.append(status,actions);body.append(tr);});box.append(wrap);}$("content").append(box);}
function renderHostsPage(){$("content").replaceChildren();renderHosts();}
function renderProfiles(){if(!requireConfig())return;const box=panel(t("ui.outgoing_delivery"),t("accounts.write_only_hint"),writable(button(t("ui.add_profile"),()=>editProfile(),"primary")));const {wrap,body}=table([t("ui.profile"),t("ui.service"),t("ui.connection"),t("ui.authentication"),""]);state.config.profiles.forEach((profile,index)=>{const tr=el("tr"),name=el("td",profile.name);name.append(el("small",profile.id+(profile.id===state.config.default_profile?t("ui.default"):"")));const action=el("td");action.append(writable(button(t("ui.edit"),()=>editProfile(index))));tr.append(name,el("td",profile.kind==="m365"?"Microsoft 365 · OAuth":profile.kind==="google"?"Google · OAuth":"SMTP"),el("td",profile.server+":"+profile.port),el("td",profile.username||t("ui.no_authentication")),action);body.append(tr);});box.append(wrap);if(!state.readonly&&!state.accountEditingAvailable)box.append(el("p",t("accounts.service_unavailable"),"hint"));$("content").append(box);}
function field(name,label,value="",options={}){const wrap=el("label",label),input=options.choices?el("select"):el("input");input.name=name;if(options.choices){options.choices.forEach(([v,t])=>{const option=el("option",t);option.value=v;input.append(option);});input.value=value;}else{input.type=options.type||"text";if(input.type==="checkbox"){input.checked=!!value;wrap.className="checkbox";}else{input.value=value;input.maxLength=options.max||253;}}if(options.required)input.required=true;if(options.min)input.minLength=options.min;if(options.autocomplete)input.autocomplete=options.autocomplete;wrap.append(input);if(options.hint)wrap.append(el("span",options.hint,"field-hint"));return {wrap,input};}
function modal(title,fields,submit){$("dialog-title").textContent=title;$("dialog-error").textContent="";$("fields").replaceChildren(...fields.map(f=>f.wrap));$("edit-form").onsubmit=async event=>{event.preventDefault();$("dialog-submit").disabled=true;try{const values={};fields.forEach(f=>values[f.input.name]=f.input.type==="checkbox"?f.input.checked:f.input.value);await submit(values);$("dialog").close();await render();}catch(error){$("dialog-error").textContent=error.message;}finally{$("dialog-submit").disabled=false;}};$("dialog").showModal();}
function editSettings(){modal(t("ui.general_settings"),[field("hostname",t("ui.relay_hostname"),state.config.hostname,{required:true}),field("default_profile",t("ui.default_profile"),state.config.default_profile,{choices:state.config.profiles.map(p=>[p.id,p.name])})],async values=>{await validated({...state.config,...values});});}
function editHost(index){const host=index===undefined?{id:"",name:"",networks:[],sender:"",profile:state.config.default_profile,enabled:true}:state.config.hosts[index];modal(index===undefined?t("ui.add_host"):t("ui.edit_host"),[field("id",t("ui.id"),host.id,{required:true,max:40}),field("name",t("ui.display_name"),host.name,{required:true,max:80}),field("networks",t("ui.ip_addresses_networks"),host.networks.join(", "),{required:true,hint:t("ui.comma_separated_for_example_192_0_2_10_32_no_overlapping_networks")}),field("sender",t("ui.outgoing_sender"),host.sender,{required:true,hint:t("ui.leave_empty_to_keep_the_original_sender")}),field("profile",t("ui.delivery_profile"),host.profile,{choices:state.config.profiles.map(p=>[p.id,p.name])}),field("enabled",t("ui.authorise_host"),host.enabled,{type:"checkbox"})],async values=>{values.networks=values.networks.split(",").map(s=>s.trim()).filter(Boolean);const next=structuredClone(state.config);if(index===undefined)next.hosts.push(values);else next.hosts[index]=values;await validated(next);});}

async function editProfile(index){
  if(state.readonly||!state.accountEditingAvailable){notice(t("accounts.service_unavailable"),true);return;}
  if(state.dirty){notice(t("ui.save_the_draft_first"),true);return;}
  const existing=index!==undefined;
  const profile=existing?state.config.profiles[index]:{id:"",name:"",kind:"smtp",server:"",port:587,security:"starttls",username:"",tenant_id:"",client_id:"",certificate_thumbprint:""};
  const account=existing?(await api("accounts/"+encodeURIComponent(profile.id))).account:{networks:[],senders:[],recipients:[]};
  const fields=[field("id",t("ui.id"),profile.id,{required:true,max:40}),field("name",t("ui.display_name"),profile.name,{required:true,max:80}),field("kind",t("ui.service"),profile.kind,{choices:[["smtp",t("ui.smtp_provider")],["m365",t("ui.microsoft_365_application_oauth")],["google","Google · OAuth"]]}),field("server",t("ui.smtp_server"),profile.server,{required:true}),field("port",t("ui.port"),String(profile.port),{type:"number",required:true}),field("security",t("ui.encryption"),profile.security,{choices:[["starttls","STARTTLS"],["tls",t("ui.implicit_tls")]]}),field("username",t("ui.authentication_mailbox"),profile.username),field("tenant_id","M365 Tenant-ID",profile.tenant_id),field("client_id","M365 Client-ID",profile.client_id),field("certificate_thumbprint",t("accounts.certificate_thumbprint"),profile.certificate_thumbprint||"",{max:40}),field("networks",t("accounts.allowed_networks"),account.networks.join(", "),{required:true,max:8192}),field("senders",t("accounts.allowed_senders"),account.senders.join(", "),{required:true,max:65536}),field("recipients",t("accounts.allowed_recipients"),account.recipients.join(", "),{max:65536,hint:t("accounts.recipient_hint")})];
  fields[0].input.disabled=existing;
  const password=field("replacement",t("accounts.replacement_secret"),"",{type:"password",max:65536,autocomplete:"new-password",hint:t("accounts.replacement_hint")});
  const upload=field("credential_file",t("accounts.native_credential_file"),"",{type:"file",hint:t("accounts.file_hint")});
  upload.input.accept=".pem,.json,.txt";
  fields.push(password,upload);
  modal(existing?t("ui.edit_delivery_profile"):t("ui.add_delivery_profile"),fields,async values=>{
    try{
      const file=upload.input.files&&upload.input.files[0];
      if(file&&password.input.value)throw new Error(t("accounts.choose_one_secret"));
      if(file&&file.size>65536)throw new Error(t("error.payload_too_large"));
      const secret=file?await file.text():password.input.value||null;
      const metadata={};["id","name","kind","server","security","username","tenant_id","client_id","certificate_thumbprint"].forEach(key=>metadata[key]=values[key]);metadata.port=Number(values.port);
      const list=value=>value.split(",").map(item=>item.trim()).filter(Boolean);
      const result=await api("accounts",{profile:metadata,networks:list(values.networks),senders:list(values.senders),recipients:list(values.recipients),secret});
      const next=structuredClone(state.config);if(existing)next.profiles[index]=result.account.profile;else next.profiles.push(result.account.profile);
      await validated(next);notice(t("accounts.provisioned_save_activate"));
    }finally{password.input.value="";upload.input.value="";}
  });
}

function renderYaml(){const box=panel(t("ui.configuration_file"),state.readonly?t("ui.read_only_view_of_the_authoritative_yaml"):t("ui.forms_and_the_editor_use_the_same_schema"));const editor=el("textarea",undefined,"yaml-editor");editor.value=state.yaml;editor.readOnly=state.readonly;editor.spellcheck=false;editor.setAttribute("aria-label",t("ui.yaml_configuration"));editor.oninput=()=>{state.yaml=editor.value;state.yamlDirty=true;markDirty();};const tools=el("div",undefined,"yaml-tools");tools.append(writable(button(t("ui.validate_yaml"),async()=>{await syncYaml();editor.value=state.yaml;notice(t("ui.yaml_is_valid_save_the_draft_activation_remains_subject_to_the_security_boundary"));})),button(t("ui.download_yaml"),()=>download(new Blob([state.yaml],{type:"application/yaml"}),"mailrelay.yml")));tools.append(button(t("ui.separate_yaml_files"),async()=>{if(state.dirty)throw new Error(t("ui.save_the_draft_first"));download(await api("bundle",undefined,true),"mailrelay-config.zip");}));box.append(editor,tools);$("content").append(box);}
async function renderHistory(){const rows=await api("history"),box=panel(t("ui.configuration_changes"),t("ui.local_change_log_credentials_and_message_contents_are_not_recorded"));const labels={"config.save":t("ui.draft_saved"),"config.activate":t("ui.configuration_activated"),"secret.stage":t("ui.delivery_secret_provisioned"),"account.provision":t("accounts.provisioned")};const {wrap,body}=table([t("ui.time"),t("ui.actor"),t("ui.action"),t("ui.reference"),""]);rows.forEach(item=>{const tr=el("tr"),action=el("td");if(item.action.startsWith("config.") && /^[a-f0-9]{64}$/.test(item.target))action.append(writable(button(t("ui.load_as_draft"),async()=>{if(state.dirty&&!confirm(t("ui.replace_unsaved_changes_with_this_historical_revision")))return;const snapshot=await api("revisions/"+item.target);const result=await api("validate",{yaml:snapshot.yaml});state.config=result.config;state.yaml=result.yaml;state.yamlDirty=false;markDirty();await navigate("yaml");notice(t("ui.historical_revision_loaded_as_an_unsaved_draft"));})));tr.append(el("td",i18n.formatDate(item.at*1000)),el("td",item.actor==="Netzzugang"?t("identity.network"):item.actor),el("td",labels[item.action]||item.action),el("td",item.target.length===64?item.target.slice(0,10):item.target),action);body.append(tr);});box.append(rows.length?wrap:empty(t("ui.no_entries_yet"),t("ui.future_changes_will_appear_here")));$("content").append(box);}
$("save").onclick=async()=>{try{await syncYaml();const result=await api("config",{yaml:state.yaml,revision:state.revision});state.yaml=result.yaml;state.revision=result.revision;state.dirty=false;await render();notice(t("ui.draft_saved_the_active_mail_configuration_remains_unchanged_until_activation"));}catch(error){notice(error.message,true);}};
$("activate").onclick=async()=>{if(!confirm(t("ui.activate_the_saved_draft_on_this_node")))return;try{const result=await api("activate",{revision:state.revision});state.active=result.revision;await render();notice(t("ui.configuration_activated_the_node_revision_shows_when_the_mail_service_has_loaded_it"));}catch(error){notice(error.message,true);}};
document.querySelectorAll("nav button").forEach(node=>node.onclick=()=>navigate(node.dataset.page).catch(error=>notice(error.message,true)));
$("close-dialog").onclick=$("cancel-dialog").onclick=()=>$("dialog").close();
window.addEventListener("beforeunload",event=>{if(state.dirty){event.preventDefault();event.returnValue="";}});
$("admin-access-form").onsubmit = async event => {
  event.preventDefault();
  await i18n.ready;
  if (!window.isSecureContext) {
    lockAdmin(t("error.credential_transport_required"));
    $("admin-token").value = "";
    return;
  }
  adminToken = $("admin-token").value;
  $("admin-token").value = "";
  $("admin-error").textContent = "";
  $("admin-submit").disabled = true;
  try { await enter(); }
  catch (error) { lockAdmin(error.message); }
  finally { $("admin-submit").disabled = false; }
};
$("admin-lock").onclick = () => {
  if (!state.dirty || confirm(t("admin.discard"))) lockAdmin();
};
setInterval(()=>{if(!$("shell").hidden)refreshStatus();},10000);

$("dialog").addEventListener("close",()=>{$("fields").replaceChildren();$("edit-form").onsubmit=null;});

function updateOwnership(){
  state.source=t("source."+(state.sourceType||"standalone"));
  $("ownership").textContent=state.readonly?t("ownership.read_only",{source:state.source}):t("ui.development_version_standalone_drafts_are_available_activation_remains_blocked_pending_s");
  $("ownership").className="ownership"+(state.readonly?" readonly":"");
}
function updateIdentity(){
  const label=state.identity?.attributed?state.identity.display_name:t("admin.identity");
  $("identity").textContent=label;$("avatar").textContent=label.slice(0,1).toUpperCase();
}
$("language").onchange=async event=>{
  try{
    await i18n.setLanguage(event.target.value);
    updateIdentity();updateOwnership();
    // Keep user data, unsaved YAML and revisions intact; only rebuild labels.
    await render();
  }catch(error){event.target.value=i18n.language;notice(t("error.request_failed"),true);}
};
