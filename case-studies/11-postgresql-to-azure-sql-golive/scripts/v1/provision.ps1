$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
New-Item -ItemType Directory -Force evidence | Out-Null
$sub = '<SUBSCRIPTION_ID>'
$rg = '<LAB_RESOURCE_GROUP>'
$existing = Test-Path config.json
if ($existing) { throw 'config.json exists; inspect existing lab instead of provisioning twice.' }
$server = 'sql-pggolive-' + ([guid]::NewGuid().ToString('N').Substring(0,10))
$who = az ad signed-in-user show -o json | ConvertFrom-Json
if ($LASTEXITCODE) { throw 'Cannot read signed-in user' }
$ip = (Invoke-RestMethod 'https://api.ipify.org').Trim()
$tenant = az account show --subscription $sub --query tenantId -o tsv
$cfg = @{subscription=$sub;resource_group=$rg;server=$server;database='golive_lab';location='eastasia';container='pggolive-source-20261228';pg_port=55432;client_ip=$ip}
$cfg | ConvertTo-Json | Set-Content config.json -Encoding utf8
$params = @{serverName=@{value=$server};adminObjectId=@{value=$who.id};adminLogin=@{value=$who.userPrincipalName};tenantId=@{value=$tenant};clientIp=@{value=$ip}}
@{'$schema'='https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#';contentVersion='1.0.0.0';parameters=$params} | ConvertTo-Json -Depth 10 | Set-Content infra/parameters.json -Encoding utf8
az group create --subscription $sub --name $rg --location eastasia --tags purpose=migration-rehearsal 'resource group=<LAB_RESOURCE_GROUP>' -o json | Set-Content evidence/resource-group.json
if ($LASTEXITCODE) { throw 'Resource group failed' }
az deployment group what-if --subscription $sub -g $rg --name pg-golive-lab --template-file infra/main.json --parameters '@infra/parameters.json' --no-pretty-print -o json | Set-Content evidence/what-if.json
if ($LASTEXITCODE) { throw 'What-if failed; do not deploy' }
$preview = Get-Content evidence/what-if.json -Raw | ConvertFrom-Json
if ($preview.status -ne 'Succeeded') { throw 'What-if not Succeeded' }
$unsafe = @($preview.changes | Where-Object {$_.changeType -notin @('Create','NoChange','Ignore')})
if ($unsafe.Count) { throw 'Preview unexpectedly changes existing resources' }
az deployment group create --subscription $sub -g $rg --name pg-golive-lab --template-file infra/main.json --parameters '@infra/parameters.json' -o json | Set-Content evidence/deployment.json
if ($LASTEXITCODE) { throw 'Azure deployment failed; inspect evidence' }
az sql db show --subscription $sub -g $rg -s $server -n golive_lab -o json | Set-Content evidence/database.json
Write-Output "Azure SQL ready: $server.database.windows.net / golive_lab"
