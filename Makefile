SHELL := /usr/bin/env bash
.DEFAULT_GOAL := help
.NOTPARALLEL: deploy-all kolla-all
TARGET ?= prod
ifneq ($(words $(TARGET)),1)
$(error Se requiere un entorno)
endif
ifneq ($(words $(filter prod,$(TARGET))),1)
$(error TARGET debe ser prod)
endif
INVENTORY ?= $(or $(wildcard inventory/$(TARGET)/generated.yml),inventory/$(TARGET)/hosts.yml)
ifneq ($(dir $(abspath $(INVENTORY))),$(abspath inventory/$(TARGET))/)
$(error INVENTORY y TARGET no coinciden)
endif
export TARGET
VERIFY_MODE ?= standalone
PILOT ?=
export PILOT

CSV ?= inventory/nodes.csv
CONTROLLER ?= $(shell python3 scripts/targets.py controller "$(INVENTORY)")
KOLLA_PROFILE ?= minimal
export CSV KOLLA_PROFILE
ANSIBLE_PLAYBOOK ?= ansible-playbook -i $(INVENTORY)

.PHONY: help check-csv sync-inventory syntax-check test lint pxe ironic deploy-os netboot verify-os deploy-all kolla-sync kolla-deploy kolla-images kolla-bios-check kolla-bios kolla-enroll kolla-deploy-os kolla-all clean

help: ## Muestra el menú de ayuda de instalación masiva de SO
	@echo "=================================================================="
	@echo "  INSTALACION MASIVA DE SO - OPENSTACK IRONIC / BIFROST / PXE"
	@echo "=================================================================="
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-18s\033[0m %s\n", $$1, $$2}'

check-csv: ## Valida inventory/nodes.csv sin sobrescribir archivos
	@python3 scripts/sync_inventory_from_csv.py --csv "$(CSV)" --target $(TARGET) $(CSV_FLAGS) --check

sync-inventory: ## Genera inventory/$(TARGET)/generated.yml desde $(CSV)
	@python3 scripts/sync_inventory_from_csv.py --csv "$(CSV)" --target $(TARGET) $(CSV_FLAGS)

syntax-check: ## Valida la sintaxis de todos los playbooks de Ansible
	@echo "==> Validando sintaxis de playbooks..."
	@$(ANSIBLE_PLAYBOOK) ansible/site.yml --syntax-check
	@$(ANSIBLE_PLAYBOOK) ansible/playbooks/20-provisioning/02_debian_netboot.yml -e debian_netboot_controller=$(CONTROLLER) --syntax-check

test: ## Ejecuta pruebas unitarias Python y validación de sintaxis Bash
	@echo "==> Ejecutando pruebas unitarias..."
	@python3 -m unittest discover -s tests -v
	@echo "==> Validando sintaxis Bash..."
	@find scripts/ network/ cloud-init/ -name "*.sh" -exec bash -ec 'for f do bash -n "$$f"; done' _ {} +

lint: export PATH := $(CURDIR)/.venv-lint/bin:$(PATH)
lint: ## Ejecuta validaciones estáticas (yamllint, ansible-lint, shellcheck)
	@yamllint -c .yamllint .
	@ansible-lint --offline ansible/site.yml ansible/playbooks/20-provisioning/02_debian_netboot.yml
	@find scripts/ network/ cloud-init/ -name "*.sh" -exec shellcheck -e SC1090,SC1091,SC2034,SC2086,SC2012 {} +

pxe ironic deploy-os verify-os netboot: preflight
.PHONY: preflight
preflight:
	@python3 scripts/targets.py preflight "$(INVENTORY)" "$(CONTROLLER)"

pxe: ## [1/3] Despliega controlador PXE (dnsmasq DHCP/TFTP, iPXE y Nginx HTTPBoot)
	@$(ANSIBLE_PLAYBOOK) ansible/playbooks/10-controller/01_pxe_controller.yml --limit $(CONTROLLER)

ironic: ## [2/3] Despliega OpenStack Ironic Standalone (Podman), IPA y enrola nodos
	@$(ANSIBLE_PLAYBOOK) ansible/playbooks/10-controller/02_ironic_deploy.yml --limit $(CONTROLLER)

deploy-os: ## [3/3] Pasa nodos a available, genera config-drive y lanza deploy masivo
	@$(ANSIBLE_PLAYBOOK) ansible/playbooks/20-provisioning/01_ironic_mass_deploy.yml --limit $(CONTROLLER)

deploy-all: pxe ironic deploy-os ## Prepara controlador PXE + Ironic y espera que el lote llegue a active

netboot: ## Alternativa ligera: despliega Debian 13 Netboot + preseed (sin Ironic)
	@$(ANSIBLE_PLAYBOOK) ansible/playbooks/20-provisioning/02_debian_netboot.yml -e debian_netboot_controller=$(CONTROLLER)

kolla-sync: ## [Opción 3: 1/5] Genera inventario, globals.yml y nodes.json de Kolla desde $(CSV)
	@python3 scripts/kolla/sync_kolla_from_csv.py --csv "$(CSV)" --target $(TARGET) --profile $(KOLLA_PROFILE)

kolla-deploy kolla-images kolla-bios-check kolla-bios kolla-enroll kolla-deploy-os: check-kolla-target
.PHONY: check-kolla-target
check-kolla-target:
	@python3 scripts/kolla/sync_kolla_from_csv.py --verify --csv "$(CSV)" --target $(TARGET) --profile $(KOLLA_PROFILE)
	@python3 scripts/targets.py kolla openstack/generated/nodes.json

kolla-deploy: ## [Opción 3: 2/5] Verifica conflictos y despliega OpenStack Kolla (Keystone+Glance+Ironic)
	@./scripts/kolla/deploy_kolla.sh

kolla-images: ## [Opción 3: 3/5] Sube kernel/initramfs IPA e imágenes de SO a Glance
	@./scripts/kolla/upload_glance_images.sh

kolla-bios-check: ## [Opción 3: iDRAC] Audita atributos BIOS Redfish sin aplicar cambios
	@python3 scripts/kolla/configure_idrac_bios.py --check

kolla-bios: ## [Opción 3: iDRAC] Aplica perfil de BIOS Redfish (usa BIOS_FLAGS="--reboot" para reiniciar)
	@python3 scripts/kolla/configure_idrac_bios.py $(BIOS_FLAGS)

kolla-enroll: ## [Opción 3: 4/5] Enrola nodos destino en Kolla Ironic y los pasa a available
	@./scripts/kolla/enroll_nodes.sh

kolla-deploy-os: ## [Opción 3: 5/5] Genera config-drive y lanza deploy masivo desde Glance/Ironic
	@./scripts/kolla/deploy_os.sh

kolla-all: kolla-sync kolla-deploy kolla-images kolla-enroll kolla-deploy-os ## [Opción 3] Flujo completo OpenStack Kolla (Glance + Ironic)

verify-os: ## Verifica servicios del controlador y conectividad SSH/Ansible de los nodos instalados
	@$(ANSIBLE_PLAYBOOK) ansible/playbooks/30-validation/01_verify_os.yml -e verify_mode=$(VERIFY_MODE)

clean: ## Limpia archivos temporales y cachés locales
	@find . -type f -name "*.retry" -delete
	@find . -type f -name "*.pyc" -delete
	@find . -type d -name "__pycache__" -delete
