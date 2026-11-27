"use strict";
function renderSetup(){
  const root=document.getElementById("content");
  function section(title,text){const box=panel(title,text);root.append(box);return box;}
  section(t("ui.development_version_activation_and_deployment_blocked"),t("ui.the_required_assume_breach_process_boundary_is_not_fully_implemented_this_interface_curr"));
  section(t("ui.access_protection"),t("ui.the_reverse_proxy_and_firewall_handle_authentication_and_access_protection_the_applicati"));
  section(t("ui.secrets_stay_outside_the_ui"),t("ui.passwords_tokens_and_private_keys_are_provisioned_only_through_the_protected_operations_"));
  section(t("ui.docker_and_ansible"),t("setup.environment_policy"));
  section(t("ui.configuration_ownership"),t("ui.ansible_ownership_makes_the_ui_read_only_standalone_drafts_must_be_validated_and_activat"));
  const box=section(t("ui.documentation_and_next_steps"),t("ui.the_project_security_architecture_documents_the_risks_and_outstanding_acceptance_checks_"));
  box.append(el("p",t("ui.live_oauth_permissions_production_delivery_and_vip_failover_have_not_been_accepted_yet"),"hint"));
}
