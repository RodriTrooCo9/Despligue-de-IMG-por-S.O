# Demo en Vivo: Multi-SO con OpenStack Kolla (4 VMs UEFI)

Guía directa de **solo copiar y pegar** ejecutada desde la raíz del proyecto principal para instalar Debian 13, Ubuntu 24.04 y Debian 13 vía PXE con OpenStack Kolla (`Keystone` + `Glance` + `Ironic`).

**Tiempo:** ~10–12 min (con `vm-01` activa) · **Config existente usada tal cual:** `inventory/lab/group_vars/all/vars.yml`, `openstack/images.yml` y `Makefile`.

| VM / Nodo | Rol | SO | Usuario | IP (`pxe-net`) | MAC | RAM / Disco |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `vm-01` (`node-03`) | Semilla Kolla | Debian 13 + Kolla | `debian` | `192.168.73.2` (mgmt `192.168.122.46`) | `52:54:00:11:22:01` | 6 GB / 40 GB |
| `demo-deb1` | Destino 1 | Debian 13 (Trixie) | `debian` | `192.168.73.41` | `52:54:00:d4:00:11` | 4 GB / 30 GB |
| `demo-ubu1` | Destino 2 | Ubuntu 24.04 LTS | `ubuntu` | `192.168.73.42` | `52:54:00:d4:00:12` | 4 GB / 30 GB |
| `demo-deb2` | Destino 3 | Debian 13 (Trixie) | `debian` | `192.168.73.43` | `52:54:00:d4:00:13` | 4 GB / 30 GB |

> **Nota:** Cada VM destino requiere **4096 MB de RAM** (IPA descomprime `qcow2` en RAM) y red `pxe-net` **sin `<dhcp>`**. Despliega **1 VM a la vez** y apágala antes de la siguiente.

## Paso 0. Abrir `bash`, activar `.venv-kolla` y cargar OpenStack

Desde la raíz del proyecto (`PruebaSoloDeInstalacion`), abre `bash` si usas `fish`:

```bash
bash
```

Activa el entorno virtual de Kolla, carga credenciales y asegura la huella SSH de `vm-01` en `~/.ssh/known_hosts`:

```bash
source .venv-kolla/bin/activate
source openstack/secrets/admin-openrc.sh
ssh-keygen -F 192.168.122.46 >/dev/null 2>&1 || ssh-keyscan -T 5 192.168.122.46 >> ~/.ssh/known_hosts 2>/dev/null
```

## Paso 1. Configurar `inventory/nodes.csv` (único archivo a editar)

```bash
cat <<'EOF' > inventory/nodes.csv
id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip,cpus,boot_mode,root_device,user,mgmt_ip,password,image,driver,bmc_system_id
node-03,52:54:00:11:22:01,pxe-controller,192.168.73.2,pxe_controller,6,40,,2,,,debian,192.168.122.46,,,,
demo-deb1,52:54:00:d4:00:11,demo-deb1,192.168.73.41,pxe_target,4,30,,2,uefi,/dev/vda,debian,,,debian-13-amd64,manual-management,
demo-ubu1,52:54:00:d4:00:12,demo-ubu1,192.168.73.42,pxe_target,4,30,,2,uefi,/dev/vda,ubuntu,,,ubuntu-24.04-amd64,manual-management,
demo-deb2,52:54:00:d4:00:13,demo-deb2,192.168.73.43,pxe_target,4,30,,2,uefi,/dev/vda,debian,,,debian-13-amd64,manual-management,
EOF
```

## Paso 2. Sincronizar inventario y cargar imágenes en Glance

```bash
make check-csv
make sync-inventory
make kolla-sync
make kolla-images
openstack image list
```

**Deberías ver:** `debian-13-amd64`, `ubuntu-24.04-amd64`, `ipa-kernel` e `ipa-initramfs` en estado `active`.

## Paso 3. Crear las 3 VMs UEFI destino (sin `sudo`)

```bash
for entry in \
  "demo-deb1:52:54:00:d4:00:11" \
  "demo-ubu1:52:54:00:d4:00:12" \
  "demo-deb2:52:54:00:d4:00:13"; do
  vm="${entry%%:*}"; mac="${entry#*:}"
  virsh -c qemu:///system vol-create-as default "${vm}.qcow2" 30G --format qcow2
  virt-install --connect qemu:///system --name "$vm" --memory 4096 --vcpus 2 --os-variant debian12 \
    --boot loader=/usr/share/edk2/x64/OVMF_CODE.4m.fd,loader.readonly=yes,loader.type=pflash,nvram.template=/usr/share/edk2/x64/OVMF_VARS.4m.fd,network,hd \
    --disk "vol=default/${vm}.qcow2,bus=virtio" --network "network=pxe-net,model=virtio,mac=${mac}" \
    --graphics none --console pty,target_type=serial --pxe --print-xml 1 | virsh -c qemu:///system define /dev/stdin
done
virsh -c qemu:///system list --all
```

**Deberías ver:** `vm-01` corriendo y `demo-deb1`, `demo-ubu1`, `demo-deb2` apagadas.

## Paso 4. Instalar y comprobar `demo-deb1` (Debian 13)

```bash
make kolla-enroll PILOT=demo-deb1
make kolla-deploy-os PILOT=demo-deb1 &
DEPLOY_PID=$!
until ./scripts/kolla/system_scope.sh node show demo-deb1 -f value -c provision_state 2>/dev/null | grep -q "wait call-back"; do sleep 2; done
virsh -c qemu:///system start demo-deb1
wait "$DEPLOY_PID"

until virsh -c qemu:///system domstate demo-deb1 | grep -qiE "shut off|apagado"; do sleep 2; done
virsh -c qemu:///system dumpxml demo-deb1 | sed "/<boot dev='network'\/>/d" | virsh -c qemu:///system define /dev/stdin
virsh -c qemu:///system start demo-deb1
until ssh-keyscan -T 2 192.168.73.41 2>/dev/null | grep -q "ssh-"; do sleep 2; done
ssh-keygen -R 192.168.73.41 2>/dev/null || true
ssh-keyscan -T 5 192.168.73.41 >> ~/.ssh/known_hosts 2>/dev/null
until ssh -i ~/.ssh/id_ed25519 -o ConnectTimeout=3 debian@192.168.73.41 cat /etc/os-release; do sleep 3; done
make verify-os VERIFY_MODE=kolla PILOT=demo-deb1
virsh -c qemu:///system shutdown demo-deb1
until virsh -c qemu:///system domstate demo-deb1 | grep -qiE "shut off|apagado"; do sleep 2; done
```

**Deberías ver:** `Debian GNU/Linux 13 (trixie)`, `verify-os` con `failed=0 unreachable=0` y `demo-deb1` apagada.

## Paso 5. Instalar y comprobar `demo-ubu1` (Ubuntu 24.04)

```bash
make kolla-enroll PILOT=demo-ubu1
make kolla-deploy-os PILOT=demo-ubu1 &
DEPLOY_PID=$!
until ./scripts/kolla/system_scope.sh node show demo-ubu1 -f value -c provision_state 2>/dev/null | grep -q "wait call-back"; do sleep 2; done
virsh -c qemu:///system start demo-ubu1
wait "$DEPLOY_PID"

until virsh -c qemu:///system domstate demo-ubu1 | grep -qiE "shut off|apagado"; do sleep 2; done
virsh -c qemu:///system dumpxml demo-ubu1 | sed "/<boot dev='network'\/>/d" | virsh -c qemu:///system define /dev/stdin
virsh -c qemu:///system start demo-ubu1
until ssh-keyscan -T 2 192.168.73.42 2>/dev/null | grep -q "ssh-"; do sleep 2; done
ssh-keygen -R 192.168.73.42 2>/dev/null || true
ssh-keyscan -T 5 192.168.73.42 >> ~/.ssh/known_hosts 2>/dev/null
until ssh -i ~/.ssh/id_ed25519 -o ConnectTimeout=3 ubuntu@192.168.73.42 cat /etc/os-release; do sleep 3; done
make verify-os VERIFY_MODE=kolla PILOT=demo-ubu1 \
  ANSIBLE_PLAYBOOK="ansible-playbook -i inventory/lab/generated.yml -e expected_distribution=Ubuntu -e expected_major_version=24"
virsh -c qemu:///system shutdown demo-ubu1
until virsh -c qemu:///system domstate demo-ubu1 | grep -qiE "shut off|apagado"; do sleep 2; done
```

**Deberías ver:** `Ubuntu 24.04` LTS, `verify-os` con `failed=0 unreachable=0` y `demo-ubu1` apagada.

## Paso 6. Instalar y comprobar `demo-deb2` (Debian 13)

```bash
make kolla-enroll PILOT=demo-deb2
make kolla-deploy-os PILOT=demo-deb2 &
DEPLOY_PID=$!
until ./scripts/kolla/system_scope.sh node show demo-deb2 -f value -c provision_state 2>/dev/null | grep -q "wait call-back"; do sleep 2; done
virsh -c qemu:///system start demo-deb2
wait "$DEPLOY_PID"

until virsh -c qemu:///system domstate demo-deb2 | grep -qiE "shut off|apagado"; do sleep 2; done
virsh -c qemu:///system dumpxml demo-deb2 | sed "/<boot dev='network'\/>/d" | virsh -c qemu:///system define /dev/stdin
virsh -c qemu:///system start demo-deb2
until ssh-keyscan -T 2 192.168.73.43 2>/dev/null | grep -q "ssh-"; do sleep 2; done
ssh-keygen -R 192.168.73.43 2>/dev/null || true
ssh-keyscan -T 5 192.168.73.43 >> ~/.ssh/known_hosts 2>/dev/null
until ssh -i ~/.ssh/id_ed25519 -o ConnectTimeout=3 debian@192.168.73.43 cat /etc/os-release; do sleep 3; done
make verify-os VERIFY_MODE=kolla PILOT=demo-deb2
virsh -c qemu:///system shutdown demo-deb2
until virsh -c qemu:///system domstate demo-deb2 | grep -qiE "shut off|apagado"; do sleep 2; done
```

**Deberías ver:** `Debian GNU/Linux 13 (trixie)`, `verify-os` con `failed=0 unreachable=0` y `demo-deb2` apagada.

## Paso 7. Limpieza total post-presentación

> **Advertencia:** Elimina los 3 nodos/puertos en Ironic, las 3 VMs destino, sus discos `.qcow2`, NVRAM y huellas SSH (conserva `vm-01`).

```bash
for n in demo-deb1 demo-ubu1 demo-deb2; do ./scripts/kolla/system_scope.sh node undeploy "$n" 2>/dev/null || true; done
sleep 5
for n in demo-deb1 demo-ubu1 demo-deb2; do
  ./scripts/kolla/system_scope.sh node maintenance set "$n" --reason "post-demo" 2>/dev/null || true
  for p in $(./scripts/kolla/system_scope.sh port list --node "$n" -f value -c UUID 2>/dev/null); do ./scripts/kolla/system_scope.sh port delete "$p"; done
  ./scripts/kolla/system_scope.sh node delete "$n" 2>/dev/null || true
  virsh -c qemu:///system destroy "$n" 2>/dev/null || true
  virsh -c qemu:///system undefine "$n" --nvram --remove-all-storage 2>/dev/null || true
done
for ip in 192.168.73.41 192.168.73.42 192.168.73.43; do ssh-keygen -R "$ip" 2>/dev/null || true; done
./scripts/kolla/system_scope.sh node list
virsh -c qemu:///system list --all
```

**Deberías ver:** `node list` vacío y `virsh list --all` mostrando solo `vm-01` corriendo.

## Rescate rápido (fallas comunes en vivo)

| Falla en vivo | Rescate en 1 comando |
| :--- | :--- |
| Error de sintaxis en `fish` (`<<`, `for`, `source`) | `bash` y repite el Paso 0 |
| `403 Forbidden` / `system scope` al consultar Ironic | `./scripts/kolla/system_scope.sh node list` (no usar `openstack baremetal` directo) |
| `Host key verification failed` al reconectar por SSH | `ssh-keygen -R <IP> && ssh-keyscan -T 5 <IP> >> ~/.ssh/known_hosts` |
| `verify-os` falla en `demo-ubu1` esperando Debian 13 | Usa el override `ANSIBLE_PLAYBOOK="ansible-playbook -i inventory/lab/generated.yml -e expected_distribution=Ubuntu -e expected_major_version=24"` |
| VM vuelve a arrancar por PXE tras llegar a `active` | `virsh -c qemu:///system destroy <VM>; virsh -c qemu:///system dumpxml <VM> \| sed "/<boot dev='network'\/>/d" \| virsh -c qemu:///system define /dev/stdin && virsh -c qemu:///system start <VM>` |
| Nodo atascado al re-enrolar (`deploy failed` / `active`) | `./scripts/kolla/system_scope.sh node maintenance set <VM> --reason reset && for p in $(./scripts/kolla/system_scope.sh port list --node <VM> -f value -c UUID); do ./scripts/kolla/system_scope.sh port delete "$p"; done && ./scripts/kolla/system_scope.sh node delete <VM>` |
