# Arquitectura Comparativa: Glance, Ironic, Bifrost y Debian Netboot

Este proyecto agrupa los enfoques de aprovisionamiento masivo de sistemas operativos bare-metal y en laboratorio KVM, separando las responsabilidades de cada componente:

| Componente / Modo | Rol en el aprovisionamiento | Consumo en Controlador | Cuándo usarlo |
| :--- | :--- | :--- | :--- |
| **Ironic Standalone (estilo Bifrost)** (`ansible/roles/ironic` + `pxe_controller`) | Motor bare-metal en Podman (`:6385`) + `dnsmasq` + `Nginx :8089` + `IPA` + `cloud-init`. Estampa imágenes `qcow2` en paralelo. | ~1.5 - 2.5 GB RAM | **Recomendado** para despliegues masivos rápidos (~3 min por lote) con imágenes doradas `qcow2` y `config-drive`. |
| **Debian Netboot** (`ansible/roles/debian_netboot`) | `dnsmasq-base` + `iPXE` + `server.py` + `preseed.cfg` sobre Debian Installer oficial. | < 50 MB RAM | Cuando el controlador o los nodos destino tienen muy poca RAM (< 4 GB) o se prefiere instalación nativa vía `preseed`. |
| **OpenStack Kolla (Ironic + Glance)** (`openstack/`) | Suite OpenStack contenerizada (Keystone, Glance, Neutron, Nova, Ironic, Horizon). | 12 - 21 GB RAM | Cuando se requiere nube privada multitenant completa con catálogo Glance y portal web Horizon. |

## Flujo interno de Ironic Standalone (sin OpenStack completo)

```mermaid
flowchart TD
    A["Ansible (Playbooks 10-controller & 20-provisioning)"] --> B["dnsmasq (DHCP/TFTP) + Nginx (:8089)"]
    A --> C["Ironic Conductor Podman (:6385)"]
    C --> D["Almacenamiento unificado /srv/ironic (/shared)"]
    D --> E["/shared/html/ipa (ipa.kernel + ipa.initramfs)"]
    D --> F["/shared/html/images (debian-baremetal.qcow2)"]
    D --> G["/shared/tftpboot (ipxe.efi, undionly.kpxe, boot.ipxe)"]
    B -->|"PXE / iPXE"| H["Nodos Destino (VMs UEFI o Dell 3020M)"]
    C -->|"Heartbeat + Streaming qcow2 + config-drive"| H
```
