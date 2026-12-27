#!/usr/bin/env bash
# Déploie le bot en tant qu'add-on local sur Home Assistant OS via SSH.
# Usage : ./scripts/deploy_to_ha.sh root@homeassistant.local
set -euo pipefail

HA_HOST="${1:-root@homeassistant.local}"
REMOTE_ADDON_DIR="/addons/veruska_admin_bot"
STAGE_DIR="$(mktemp -d)"

cleanup() {
  rm -rf "$STAGE_DIR"
}
trap cleanup EXIT

echo "📦 Préparation du contexte de build add-on..."
cp -R veruska_admin_bot/* "$STAGE_DIR/"

echo "🚀 Envoi vers ${HA_HOST}:${REMOTE_ADDON_DIR}..."
ssh "$HA_HOST" "mkdir -p ${REMOTE_ADDON_DIR}"
rsync -av --delete --exclude '__pycache__' --exclude '*.pyc' "${STAGE_DIR}/" "${HA_HOST}:${REMOTE_ADDON_DIR}/"

if [[ -f data/google_token.json ]]; then
  echo "🔐 Copie de data/google_token.json vers /addon_configs/local_veruska_admin_bot/..."
  ssh "$HA_HOST" "mkdir -p /addon_configs/local_veruska_admin_bot"
  scp data/google_token.json "${HA_HOST}:/addon_configs/local_veruska_admin_bot/google_token.json"
fi

echo "✅ Déploiement terminé !"
echo "👉 Dans Home Assistant : Paramètres > Modules complémentaires > Boutique > ⋮ > Vérifier les mises à jour > Assistant Admin Veruska > Installer."
