#!/usr/bin/env bash
# Ironic 2025.1 requiere ámbito de sistema. Glance conserva el de proyecto.
kolla_system() (
  if [[ -n "${KOLLA_SYSTEM_CLOUD:-}" ]]; then
    export OS_CLOUD="$KOLLA_SYSTEM_CLOUD"
  fi
  unset OS_PROJECT_NAME OS_PROJECT_ID OS_PROJECT_DOMAIN_NAME OS_PROJECT_DOMAIN_ID
  unset OS_TENANT_NAME OS_TENANT_ID OS_DOMAIN_NAME OS_DOMAIN_ID
  export OS_SYSTEM_SCOPE=all
  "$@"
)

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  kolla_system openstack baremetal "$@"
fi
