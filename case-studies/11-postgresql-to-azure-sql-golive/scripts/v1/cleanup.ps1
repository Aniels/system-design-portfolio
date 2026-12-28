$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$cfg = Get-Content config.json -Raw | ConvertFrom-Json
if ($cfg.resource_group -ne '<LAB_RESOURCE_GROUP>') { throw 'Unexpected resource group; refusing cleanup' }
az resource list --subscription $cfg.subscription -g $cfg.resource_group --query '[].{name:name,type:type}' -o table
if ($LASTEXITCODE) { throw 'Cannot inspect resources' }
$confirm = Read-Host '刪除前請確認已保存需要的資料。輸入精確資源群組名稱以刪除本次 lab'
if ($confirm -ne $cfg.resource_group) { throw 'Cancelled' }
az group delete --subscription $cfg.subscription -n $cfg.resource_group --yes
if ($LASTEXITCODE) { throw 'Azure cleanup failed' }
docker rm $cfg.container
if ($LASTEXITCODE) { Write-Warning 'Container cleanup incomplete; inspect Docker manually' }
