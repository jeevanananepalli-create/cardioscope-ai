<#
.SYNOPSIS
  Deploy CardioScope AI (API + dashboard) to Azure Container Apps, sized for an
  Azure for Students subscription.

.DESCRIPTION
  Creates (or reuses) in one resource group:
    - an Azure Container Registry (Basic), where the images are built with `az acr build`
      so Docker is not needed on this machine;
    - a storage account with a small Azure Files share, mounted into the API so the
      follow-up timelines survive restarts;
    - a Container Apps environment (consumption plan, no Log Analytics workspace);
    - two container apps that scale to zero when idle: cardioscope-api and cardioscope-web.

  Run it again to redeploy after a code change. The trained models (ml/models) must exist:
  train them first with `python -m ml.scripts.train_all`.

  Optional secrets are read from environment variables if they are set:
    GROQ_API_KEY       LLM-written briefings
    HINDSIGHT_URL      Hindsight server or Cloud API URL
    HINDSIGHT_API_KEY  Hindsight Cloud API key

.EXAMPLE
  $env:GROQ_API_KEY = "gsk_..."; .\deploy\azure\deploy.ps1
#>
param(
    [string]$ResourceGroup = "cardioscope-rg",
    [string]$Location = "centralindia",
    # The domain the dashboard will be served on (DNS records are printed at the end).
    [string]$CustomDomain = "cardioscope-ai.jjispl.co.in",
    # Reuse images already in the registry with this tag instead of building new ones.
    [string]$ImageTag = ""
)

$ErrorActionPreference = "Stop"
$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$EnvName = "cardioscope-env"
$ApiApp = "cardioscope-api"
$WebApp = "cardioscope-web"
$Share = "followup"
$StorageLink = "followupfiles"

function Invoke-Az {
    # Runs az with the given arguments and stops the script only if az itself fails.
    # az writes warnings to stderr; Windows PowerShell would treat them as errors.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $all = & az @args 2>&1
    } finally {
        $ErrorActionPreference = $previous
    }
    $stderr = @($all | Where-Object { $_ -is [System.Management.Automation.ErrorRecord] } | ForEach-Object { "$_" })
    $stdout = @($all | Where-Object { $_ -isnot [System.Management.Automation.ErrorRecord] })
    if ($LASTEXITCODE -ne 0) {
        throw "az $($args[0..1] -join ' ') failed (exit $LASTEXITCODE):`n$($stderr -join "`n")"
    }
    if ($stdout.Count -eq 1) { return $stdout[0] }
    return $stdout
}

function Write-Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

if (-not (Test-Path (Join-Path $Repo "ml\models\cad"))) {
    throw "ml/models is missing. Train the models first: python -m ml.scripts.train_all"
}

Write-Step "Resource group $ResourceGroup ($Location)"
Invoke-Az group create -n $ResourceGroup -l $Location -o none

$suffix = (Invoke-Az group show -n $ResourceGroup --query id -o tsv).GetHashCode().ToString("x8").Substring(0, 6)

Write-Step "Container registry (Basic)"
$Acr = Invoke-Az acr list -g $ResourceGroup --query "[0].name" -o tsv
if (-not $Acr) {
    $Acr = "cardioscope$suffix"
    Invoke-Az acr create -g $ResourceGroup -n $Acr --sku Basic --admin-enabled true -o none
}
$AcrServer = Invoke-Az acr show -n $Acr --query loginServer -o tsv
$AcrUser = Invoke-Az acr credential show -n $Acr --query username -o tsv
$AcrPassword = Invoke-Az acr credential show -n $Acr --query "passwords[0].value" -o tsv

Write-Step "Storage for follow-up timelines"
$Storage = Invoke-Az storage account list -g $ResourceGroup --query "[0].name" -o tsv
if (-not $Storage) {
    $Storage = "cardioscope$suffix"
    Invoke-Az storage account create -g $ResourceGroup -n $Storage -l $Location --sku Standard_LRS --kind StorageV2 --min-tls-version TLS1_2 -o none
}
$StorageKey = Invoke-Az storage account keys list -g $ResourceGroup -n $Storage --query "[0].value" -o tsv
Invoke-Az storage share-rm create -g $ResourceGroup --storage-account $Storage -n $Share --quota 1 -o none

Write-Step "Container Apps environment"
$existingEnv = Invoke-Az containerapp env list -g $ResourceGroup --query "[?name=='$EnvName'].name" -o tsv
if (-not $existingEnv) {
    # Azure now creates "Express" environments by default, which have no static IP (so no
    # custom domain by A record) and no Azure Files mounts. Ask for ConsumptionOnly
    # explicitly: pay-per-use with the free monthly grant, a static IP and storage mounts.
    $subscription = Invoke-Az account show --query id -o tsv
    $envUrl = "https://management.azure.com/subscriptions/$subscription/resourceGroups/$ResourceGroup" +
        "/providers/Microsoft.App/managedEnvironments/$($EnvName)?api-version=2025-10-02-preview"
    $bodyPath = Join-Path ([System.IO.Path]::GetTempPath()) "cardioscope-env.json"
    Set-Content -Path $bodyPath -Encoding ascii `
        -Value "{`"location`":`"$Location`",`"properties`":{`"environmentMode`":`"ConsumptionOnly`"}}"
    Invoke-Az rest --method put --url $envUrl --body "@$bodyPath" -o none
    Remove-Item $bodyPath
    do {
        Start-Sleep -Seconds 15
        $state = Invoke-Az rest --method get --url $envUrl --query properties.provisioningState -o tsv
    } while ($state -notin @("Succeeded", "Failed"))
    if ($state -eq "Failed") { throw "The Container Apps environment could not be created." }
}
Invoke-Az containerapp env storage set -g $ResourceGroup -n $EnvName --storage-name $StorageLink `
    --azure-file-account-name $Storage --azure-file-account-key $StorageKey `
    --azure-file-share-name $Share --access-mode ReadWrite -o none
$EnvId = Invoke-Az containerapp env show -g $ResourceGroup -n $EnvName --query id -o tsv
$Domain = Invoke-Az containerapp env show -g $ResourceGroup -n $EnvName --query properties.defaultDomain -o tsv
$ApiUrl = "https://$ApiApp.$Domain"
$WebUrl = "https://$WebApp.$Domain"

if ($ImageTag) {
    $Tag = $ImageTag
    Write-Step "Reusing the images tagged $Tag"
} else {
$Tag = (Get-Date -Format "yyyyMMddHHmm") + "-" + (git -C $Repo rev-parse --short HEAD)

Write-Step "Building the API image in Azure ($Tag)"
$stage = Join-Path ([System.IO.Path]::GetTempPath()) "cardioscope-api-build"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory -Path $stage | Out-Null
foreach ($item in @("pyproject.toml", "requirements-lock.txt", "apps\__init__.py", "apps\api", "ml\__init__.py", "ml\src", "ml\configs", "ml\models",
                    "ml\reports\metrics\class_distribution.json")) {
    $target = Join-Path $stage $item
    New-Item -ItemType Directory -Path (Split-Path $target) -Force | Out-Null
    Copy-Item (Join-Path $Repo $item) $target -Recurse
}
foreach ($junk in @("apps\api\var", "apps\api\tests")) {
    $path = Join-Path $stage $junk
    if (Test-Path $path) { Remove-Item $path -Recurse -Force }
}
Get-ChildItem $stage -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
Copy-Item (Join-Path $PSScriptRoot "api.Dockerfile") (Join-Path $stage "Dockerfile")
Invoke-Az acr build -r $Acr -t "$($ApiApp):$Tag" $stage --no-logs -o none
Remove-Item $stage -Recurse -Force

Write-Step "Building the dashboard image in Azure"
# The browser calls /api/v1 on the dashboard's own host; the dashboard forwards it to the
# API over the environment's private network (http://cardioscope-api).
Invoke-Az acr build -r $Acr -t "$($WebApp):$Tag" --build-arg "NEXT_PUBLIC_API_BASE_URL=/api/v1" `
    --build-arg "API_PROXY_TARGET=http://$ApiApp" (Join-Path $Repo "apps\web") --no-logs -o none
}

Write-Step "Deploying $ApiApp"
# Keep the keys and Hindsight address already set on the API when these variables are not given again.
$apiExists = [bool](Invoke-Az containerapp list -g $ResourceGroup --query "[?name=='$ApiApp'].name" -o tsv)
if ($apiExists) {
    foreach ($kept in @(@{ var = "GROQ_API_KEY"; secret = "groq-api-key" }, @{ var = "HINDSIGHT_API_KEY"; secret = "hindsight-api-key" })) {
        if (-not (Get-Item "env:$($kept.var)" -ErrorAction SilentlyContinue)) {
            $value = Invoke-Az containerapp secret list -g $ResourceGroup -n $ApiApp --show-values `
                --query "[?name=='$($kept.secret)'].value | [0]" -o tsv
            if ($value) { Set-Item "env:$($kept.var)" $value }
        }
    }
    if (-not $env:HINDSIGHT_URL) {
        $value = Invoke-Az containerapp show -g $ResourceGroup -n $ApiApp `
            --query "properties.template.containers[0].env[?name=='HINDSIGHT_URL'].value | [0]" -o tsv
        if ($value) { $env:HINDSIGHT_URL = $value }
    }
}

$secrets = @(@{ name = "acr-password"; value = $AcrPassword })
$envVars = @(
    @{ name = "CARDIOSCOPE_CORS_ORIGINS"; value = "$WebUrl,https://$CustomDomain" },
    @{ name = "CARDIOSCOPE_FOLLOWUP_DIR"; value = "/data/followup" }
)
if ($env:GROQ_API_KEY) {
    $secrets += @{ name = "groq-api-key"; value = $env:GROQ_API_KEY }
    $envVars += @{ name = "GROQ_API_KEY"; secretRef = "groq-api-key" }
}
if ($env:HINDSIGHT_URL) { $envVars += @{ name = "HINDSIGHT_URL"; value = $env:HINDSIGHT_URL } }
if ($env:HINDSIGHT_API_KEY) {
    $secrets += @{ name = "hindsight-api-key"; value = $env:HINDSIGHT_API_KEY }
    $envVars += @{ name = "HINDSIGHT_API_KEY"; secretRef = "hindsight-api-key" }
}

# The full app definition, sent to the management API as JSON (az containerapp's YAML path
# rejected it). Creating and updating are the same PUT.
$apiDefinition = @{
    location   = $Location
    properties = @{
        managedEnvironmentId = $EnvId
        configuration        = @{
            activeRevisionsMode = "Single"
            ingress             = @{ external = $false; targetPort = 8000; transport = "auto" }  # private
            registries          = @(@{ server = $AcrServer; username = $AcrUser; passwordSecretRef = "acr-password" })
            secrets             = $secrets
        }
        template             = @{
            containers = @(@{
                name         = "api"
                image        = "$AcrServer/$($ApiApp):$Tag"
                resources    = @{ cpu = 0.5; memory = "1Gi" }
                env          = $envVars
                volumeMounts = @(@{ volumeName = "followup"; mountPath = "/data" })
                probes       = @(@{
                    type = "Startup"; initialDelaySeconds = 5; periodSeconds = 5; failureThreshold = 30
                    httpGet = @{ path = "/api/v1/health"; port = 8000 }
                })
            })
            scale      = @{ minReplicas = 0; maxReplicas = 1 }
            volumes    = @(@{
                name = "followup"; storageType = "AzureFile"; storageName = $StorageLink
                mountOptions = "uid=1000,gid=1000,dir_mode=0700,file_mode=0600"
            })
        }
    }
}
$subscription = Invoke-Az account show --query id -o tsv
$apiResourceUrl = "https://management.azure.com/subscriptions/$subscription/resourceGroups/$ResourceGroup" +
    "/providers/Microsoft.App/containerApps/$($ApiApp)?api-version=2025-10-02-preview"
$bodyPath = Join-Path ([System.IO.Path]::GetTempPath()) "cardioscope-api.json"
[System.IO.File]::WriteAllText($bodyPath, ($apiDefinition | ConvertTo-Json -Depth 12))  # UTF-8 without BOM
try {
    Invoke-Az rest --method put --url $apiResourceUrl --body "@$bodyPath" -o none
} finally {
    Remove-Item $bodyPath -Force  # contains secrets
}
do {
    Start-Sleep -Seconds 10
    $state = Invoke-Az rest --method get --url $apiResourceUrl --query properties.provisioningState -o tsv
} while ($state -notin @("Succeeded", "Failed", "Canceled"))
if ($state -ne "Succeeded") { throw "$ApiApp could not be deployed ($state)." }

Write-Step "Deploying $WebApp"
$existingWeb = Invoke-Az containerapp list -g $ResourceGroup --query "[?name=='$WebApp'].name" -o tsv
if ($existingWeb) {
    Invoke-Az containerapp update -g $ResourceGroup -n $WebApp --image "$AcrServer/$($WebApp):$Tag" -o none
} else {
    Invoke-Az containerapp create -g $ResourceGroup -n $WebApp --environment $EnvName `
        --image "$AcrServer/$($WebApp):$Tag" --registry-server $AcrServer --registry-username $AcrUser `
        --registry-password $AcrPassword --ingress external --target-port 3000 `
        --cpu 0.25 --memory 0.5Gi --min-replicas 0 --max-replicas 1 -o none
}

$StaticIp = Invoke-Az containerapp env show -g $ResourceGroup -n $EnvName --query properties.staticIp -o tsv
$VerificationId = Invoke-Az containerapp env show -g $ResourceGroup -n $EnvName --query properties.customDomainConfiguration.customDomainVerificationId -o tsv

Write-Host "`nDeployed." -ForegroundColor Green
Write-Host "  Dashboard: $WebUrl"
Write-Host "  API:       private; reached through $WebUrl/api/v1/health"
Write-Host "  Public IP: $StaticIp"
$Label = $CustomDomain.Split(".")[0]
Write-Host "`nDNS records for $CustomDomain (GoDaddy > DNS > Manage, name relative to the parent domain):"
Write-Host "  A      $Label        $StaticIp"
Write-Host "  TXT    asuid.$Label  $VerificationId"
Write-Host "Then bind it: az containerapp hostname add/bind -g $ResourceGroup -n $WebApp --hostname $CustomDomain"
Write-Host "Both scale to zero when idle; the first request after a pause takes about 20-40 seconds."
