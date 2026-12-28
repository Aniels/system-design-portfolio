# User-operated convenience script for reviewing the retained lab.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$cfg = Get-Content config.json -Raw | ConvertFrom-Json
if ($cfg.resource_group -ne '<LAB_RESOURCE_GROUP>') { throw 'Unexpected resource group' }
$ip = (Invoke-RestMethod 'https://api.ipify.org').Trim()
az sql server firewall-rule create --subscription $cfg.subscription -g $cfg.resource_group -s $cfg.server -n LabClientOnly --start-ip-address $ip --end-ip-address $ip -o json
if ($LASTEXITCODE) { throw 'Cannot open current client IP' }
docker start $cfg.container
if ($LASTEXITCODE) { throw 'Cannot restart source container' }
Write-Output 'Lab access reopened. app.py read is safe; do not rerun single-use transfer or rehearse.py.'
