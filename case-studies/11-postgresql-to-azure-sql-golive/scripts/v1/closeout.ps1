# Reversible network closure, preserves both databases and all evidence.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$cfg = Get-Content config.json -Raw | ConvertFrom-Json
if (-not (Test-Path evidence/result.json)) { throw 'Capture run result before closeout' }
.\.venv\Scripts\python capture.py
if ($LASTEXITCODE) { throw 'Evidence capture failed; do not close yet' }
az sql server firewall-rule delete --subscription $cfg.subscription -g $cfg.resource_group -s $cfg.server -n LabClientOnly
if ($LASTEXITCODE) { throw 'Firewall rule removal failed' }
az sql server firewall-rule list --subscription $cfg.subscription -g $cfg.resource_group -s $cfg.server -o json | Set-Content evidence/final-firewall-rules.json
if ($LASTEXITCODE) { throw 'Cannot verify firewall removal' }
az sql server show --subscription $cfg.subscription -g $cfg.resource_group -n $cfg.server -o json | Set-Content evidence/final-server.json
az sql server ad-only-auth get --subscription $cfg.subscription -g $cfg.resource_group --name $cfg.server -o json | Set-Content evidence/entra-only.json
if ($LASTEXITCODE) { throw 'Cannot verify Entra-only authentication' }
docker stop $cfg.container | Set-Content evidence/stopped-container.txt
if ($LASTEXITCODE) { throw 'Cannot stop source container' }
@{utc=[DateTime]::UtcNow.ToString('o');azure_database_preserved=$true;azure_database_continues_billing=$true;firewall_rule_removed=$true;source_container_stopped=$true} | ConvertTo-Json | Set-Content evidence/closeout.json
