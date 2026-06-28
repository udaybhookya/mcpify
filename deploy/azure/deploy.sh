#!/usr/bin/env bash
# One-shot Azure Container Apps deployment for API2MCP.
# Usage: ANTHROPIC_API_KEY=sk-ant-... ./deploy/azure/deploy.sh
set -euo pipefail

: "${ANTHROPIC_API_KEY:?Set ANTHROPIC_API_KEY in the environment first}"
RG="${RG:-api2mcp-rg}"
LOC="${LOC:-centralindia}"
ACR="${ACR:-api2mcpacr$RANDOM}"
APP="${APP:-api2mcp}"

echo "→ Resource group: $RG ($LOC)"
az group create --name "$RG" --location "$LOC" -o none

echo "→ Container registry: $ACR"
az acr create --resource-group "$RG" --name "$ACR" --sku Basic --admin-enabled true -o none

echo "→ Building image in ACR"
az acr build --registry "$ACR" --image api2mcp:latest . -o none

echo "→ Container Apps environment"
az extension add --name containerapp --upgrade -o none
az containerapp env create --name "$APP-env" --resource-group "$RG" --location "$LOC" -o none

echo "→ Deploying app"
az containerapp create \
  --name "$APP" --resource-group "$RG" --environment "$APP-env" \
  --image "$ACR.azurecr.io/api2mcp:latest" \
  --registry-server "$ACR.azurecr.io" \
  --target-port 8000 --ingress external \
  --min-replicas 0 --max-replicas 2 \
  --cpu 1.0 --memory 2.0Gi \
  --secrets anthropic-key="$ANTHROPIC_API_KEY" \
  --env-vars LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=secretref:anthropic-key \
  -o none

FQDN=$(az containerapp show --name "$APP" --resource-group "$RG" \
  --query properties.configuration.ingress.fqdn -o tsv)
echo "✓ Deployed: https://$FQDN"
