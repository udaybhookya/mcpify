# Deploying API2MCP on AWS

Two paths, both starting from the same Docker image. **App Runner** is the
fastest (one service, auto-TLS, scales to zero-ish). **ECS Fargate** gives
more control (VPC, ALB, service discovery) for team/production use.

## 0. Build & push the image to ECR (both paths)

```bash
AWS_REGION=us-east-1
AWS_ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REPO=api2mcp

aws ecr create-repository --repository-name $REPO --region $AWS_REGION || true
aws ecr get-login-password --region $AWS_REGION \
  | docker login --username AWS --password-stdin $AWS_ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com

docker build -t $REPO .
docker tag $REPO:latest $AWS_ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com/$REPO:latest
docker push $AWS_ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com/$REPO:latest
```

## 1. Store the LLM key in Secrets Manager (never in env files in the cloud)

```bash
aws secretsmanager create-secret \
  --name api2mcp/anthropic-key \
  --secret-string "sk-ant-..." --region $AWS_REGION
```

## Path A — App Runner (simplest)

```bash
aws apprunner create-service \
  --service-name api2mcp \
  --source-configuration '{
    "ImageRepository": {
      "ImageIdentifier": "'$AWS_ACCOUNT'.dkr.ecr.'$AWS_REGION'.amazonaws.com/api2mcp:latest",
      "ImageRepositoryType": "ECR",
      "ImageConfiguration": {
        "Port": "8000",
        "RuntimeEnvironmentSecrets": {
          "ANTHROPIC_API_KEY": "arn:aws:secretsmanager:'$AWS_REGION':'$AWS_ACCOUNT':secret:api2mcp/anthropic-key"
        },
        "RuntimeEnvironmentVariables": { "LLM_PROVIDER": "anthropic" }
      }
    },
    "AutoDeploymentsEnabled": true
  }' \
  --instance-configuration '{"Cpu":"1 vCPU","Memory":"2 GB"}' \
  --health-check-configuration '{"Protocol":"HTTP","Path":"/healthz"}' \
  --region $AWS_REGION
```

App Runner needs an instance role with `secretsmanager:GetSecretValue` on that
secret and the standard ECR access role. The service URL it prints is your UI.

## Path B — ECS Fargate (production)

1. Register the task definition (edit account/region placeholders first):

```bash
aws ecs register-task-definition --cli-input-json file://deploy/aws/taskdef.json
```

2. Create a cluster + service behind an ALB:

```bash
aws ecs create-cluster --cluster-name api2mcp
aws ecs create-service \
  --cluster api2mcp --service-name api2mcp \
  --task-definition api2mcp \
  --desired-count 1 --launch-type FARGATE \
  --network-configuration "awsvpcConfiguration={subnets=[subnet-xxx],securityGroups=[sg-xxx],assignPublicIp=ENABLED}" \
  --load-balancers "targetGroupArn=arn:...,containerName=api2mcp,containerPort=8000"
```

Point the ALB target group health check at `/healthz`.

## Hosting *generated* MCP servers on AWS

Each generated bundle ships its own Dockerfile and runs HTTP transport on
`:8080`. Deploy it exactly like above (its own ECR repo + App Runner service),
with the upstream API token injected as the `API_AUTH_TOKEN` secret. MCP
clients connect to `https://<service-url>/mcp` (streamable HTTP).

## Cost note

App Runner 1 vCPU / 2 GB runs ~$0.064/hr active. For a personal tool, pause
the service when idle, or run on a `t4g.small` with docker-compose instead.
