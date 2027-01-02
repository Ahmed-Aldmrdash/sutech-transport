#!/bin/bash
# Runs ON the Azure VM as root (azure-create.sh calls it over SSH). Safe to run again:
# it keeps deploy/.env (the secrets) and the database, and only updates the code and restarts.
#   sudo bash setup-vm.sh <api-domain> <frontend-origin> [git-branch]
set -euo pipefail
API_DOMAIN="$1"
FRONTEND_ORIGIN="$2"
BRANCH="${3:-main}"
REPO=https://github.com/Ahmed-Aldmrdash/sutech-transport.git
DIR=/opt/suway

# 1) Docker + 2 GB swap (the VM has 1 GB of memory).
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sh
fi
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# 2) Code.
if [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch --depth 1 origin "$BRANCH" && git -C "$DIR" checkout -q -B "$BRANCH" FETCH_HEAD
else
  git clone --depth 1 -b "$BRANCH" "$REPO" "$DIR"
fi

# 3) Secrets, made once on this server and kept in deploy/.env (readable by root only).
ENV="$DIR/deploy/.env"
if [ ! -f "$ENV" ]; then
  GEMINI=""
  [ -f /root/gemini.key ] && GEMINI="$(tr -d '\r\n' < /root/gemini.key)"
  AI_KEY="$(openssl rand -hex 32)"
  umask 077
  cat > "$ENV" <<VARS
API_DOMAIN=$API_DOMAIN
POSTGRES_PASSWORD=$(openssl rand -hex 24)
SUTECH_CORS_ORIGINS=["$FRONTEND_ORIGIN"]
SUTECH_DEMO_LOGIN=true
SUTECH_OTP_SECRET=$(openssl rand -hex 32)
SUTECH_QR_SIGNING_SECRET=$(openssl rand -hex 32)
CARD_ED25519_PRIVATE_KEY=$(openssl rand -base64 32)
SUTECH_AI_INTERNAL_API_KEY=$AI_KEY
INTERNAL_API_KEY=$AI_KEY
GEMINI_API_KEY=$GEMINI
SUTECH_VERSION=test
REPORTS_POLICY_JSON={"rode_states":["boarded","checked_out"],"suspended_handling":"count_in_subscribers_only","seat_capacity":"current_assignments_for_history","finance_staff_roles":["super_admin","transport_admin","finance","secretary_general"],"finance_not_paid_basis":"reserved_without_approved_payment","finance_refund_timestamp":"requested_at"}
VARS
fi
rm -f /root/gemini.key

# 4) Build and start (first build takes a few minutes).
cd "$DIR/deploy"
docker compose up -d --build
docker image prune -f >/dev/null
echo "[setup] done: https://$API_DOMAIN/api/v1/health"
