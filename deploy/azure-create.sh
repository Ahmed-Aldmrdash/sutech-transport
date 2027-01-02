#!/bin/bash
# Run in Azure Cloud Shell (Bash) once you are signed in to your Azure for Students account:
#   git clone -b <branch> https://github.com/Ahmed-Aldmrdash/sutech-transport.git && bash sutech-transport/deploy/azure-create.sh
# It makes one small Linux server (B2ats_v2, in the free services), gives it a fixed address
# <name>.<region>.cloudapp.azure.com, and installs the backend, the assistant and the database.
set -euo pipefail
NAME="${NAME:-suway-test}"
RG="${RG:-suway-test-rg}"
FRONTEND_ORIGIN="${FRONTEND_ORIGIN:-https://suway-live.vercel.app}"
BRANCH="${BRANCH:-main}"
SIZE="${SIZE:-Standard_B2ats_v2}"
# Student subscriptions allow only some regions: try these in order.
REGIONS="${REGIONS:-uaenorth italynorth polandcentral francecentral germanywestcentral swedencentral northeurope westeurope}"
HERE="$(cd "$(dirname "$0")" && pwd)"

read -rsp "Paste the NEW Gemini API key (hidden, Enter to skip): " GEMINI; echo

VM_HOST=""
for REGION in $REGIONS; do
  echo "[azure] trying $REGION ..."
  az group create -n "$RG" -l "$REGION" -o none 2>/dev/null || continue
  if az vm create -g "$RG" -n "$NAME" -l "$REGION" --image Ubuntu2404 --size "$SIZE" \
      --admin-username azureuser --generate-ssh-keys --public-ip-sku Standard \
      --public-ip-address-dns-name "$NAME" --os-disk-size-gb 30 -o none; then
    VM_HOST="$NAME.$REGION.cloudapp.azure.com"
    break
  fi
  az group delete -n "$RG" --yes -o none || true
done
[ -n "$VM_HOST" ] || { echo "[azure] no allowed region had $SIZE. Set REGIONS=... and retry."; exit 1; }

az vm open-port -g "$RG" -n "$NAME" --port 80,443 --priority 1010 -o none
echo "[azure] server: $VM_HOST"

SSH="ssh -o StrictHostKeyChecking=accept-new azureuser@$VM_HOST"
for i in 1 2 3 4 5 6; do $SSH true 2>/dev/null && break; sleep 10; done
printf '%s' "$GEMINI" | $SSH "sudo tee /root/gemini.key >/dev/null"
$SSH "sudo bash -s -- '$VM_HOST' '$FRONTEND_ORIGIN' '$BRANCH'" < "$HERE/setup-vm.sh"

echo
echo "Backend address (put it in the Vercel project as API_PROXY_TARGET): https://$VM_HOST"
echo "Check: https://$VM_HOST/api/v1/health"
