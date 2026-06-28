# Deploying API2MCP on Azure

**Azure Container Apps** is the sweet spot: serverless containers, built-in
HTTPS ingress, secrets management, and scale-to-zero so an idle tool costs
almost nothing.

## One-shot deploy

`deploy/azure/deploy.sh` does everything below; or run it step by step:

```bash
RG=api2mcp-rg
LOC=centralindia            # pick a region near you
ACR=api2mcpacr$RANDOM       # ACR names are globally unique
APP=api2mcp

# 1. Resource group + container registry
az group create --name $RG --location $LOC
az acr create --resource-group $RG --name $ACR --sku Basic --admin-enabled true

# 2. Build the image in the cloud (no local docker needed)
az acr build --registry $ACR --image api2mcp:latest .

# 3. Container Apps environment
az extension add --name containerapp --upgrade
az containerapp env create --name $APP-env --resource-group $RG --location $LOC

# 4. Deploy with the LLM key as a managed secret
az containerapp create \
  --name $APP --resource-group $RG --environment $APP-env \
  --image $ACR.azurecr.io/api2mcp:latest \
  --registry-server $ACR.azurecr.io \
  --target-port 8000 --ingress external \
  --min-replicas 0 --max-replicas 2 \
  --cpu 1.0 --memory 2.0Gi \
  --secrets anthropic-key=<YOUR_ANTHROPIC_KEY> \
  --env-vars LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=secretref:anthropic-key

az containerapp show --name $APP --resource-group $RG \
  --query properties.configuration.ingress.fqdn -o tsv   # → your UI URL
```

### Using Azure OpenAI as the LLM backend instead

```bash
  --secrets aoai-key=<AZURE_OPENAI_KEY> \
  --env-vars LLM_PROVIDER=azure_openai \
             LLM_MODEL=<your-deployment-name> \
             AZURE_OPENAI_ENDPOINT=https://<resource>.openai.azure.com \
             OPENAI_API_VERSION=2024-08-01-preview \
             AZURE_OPENAI_API_KEY=secretref:aoai-key
```

Heads-up from production experience: Azure OpenAI enforces stricter function
name constraints (length/character rules) than other providers. API2MCP's
`sanitize_identifier` already produces compliant snake_case names, so
generated tools are safe — but if you hand-edit tool names, keep them
`[a-zA-Z0-9_]` and under 64 chars.

## Hosting *generated* MCP servers on Azure

Each generated bundle has its own Dockerfile (HTTP transport on `:8080`):

```bash
az acr build --registry $ACR --image my-api-mcp:latest ./path-to-bundle
az containerapp create \
  --name my-api-mcp --resource-group $RG --environment $APP-env \
  --image $ACR.azurecr.io/my-api-mcp:latest \
  --registry-server $ACR.azurecr.io \
  --target-port 8080 --ingress external --min-replicas 0 \
  --secrets api-token=<UPSTREAM_API_TOKEN> \
  --env-vars MCP_TRANSPORT=http API_AUTH_TOKEN=secretref:api-token
```

MCP clients connect to `https://<fqdn>/mcp`.

## Cleanup

```bash
az group delete --name $RG --yes --no-wait
```
