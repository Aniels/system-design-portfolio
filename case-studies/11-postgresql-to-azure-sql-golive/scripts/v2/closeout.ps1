$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
$cfg=Get-Content ../pg-azsql-golive/config.json -Raw | ConvertFrom-Json
$result=Get-Content evidence/result.json -Raw | ConvertFrom-Json
if ($result.status -ne 'PASS') { throw 'Preserve failure evidence and inspect before closeout' }
az sql db show --subscription $cfg.subscription -g $cfg.resource_group -s $cfg.server -n $cfg.database -o json | Set-Content evidence/final-database.json
if ($LASTEXITCODE) { throw 'Database verification failed' }
az sql server firewall-rule delete --subscription $cfg.subscription -g $cfg.resource_group -s $cfg.server -n LabClientOnly
if ($LASTEXITCODE) { throw 'Firewall removal failed' }
az sql server firewall-rule list --subscription $cfg.subscription -g $cfg.resource_group -s $cfg.server -o json | Set-Content evidence/final-firewall-rules.json
if ($LASTEXITCODE) { throw 'Firewall verification failed' }
az sql server ad-only-auth get --subscription $cfg.subscription -g $cfg.resource_group -n $cfg.server -o json | Set-Content evidence/entra-only.json
if ($LASTEXITCODE) { throw 'Entra verification failed' }
docker stop $cfg.container | Set-Content evidence/stopped-container.txt
if ($LASTEXITCODE) { throw 'Source stop failed' }
@{utc=[DateTime]::UtcNow.ToString('o');database_preserved=$true;continues_billing=$true;source_stopped=$true;firewall_removed=$true;successful_source_db='golive_v2c';successful_target_schema='r2c'} | ConvertTo-Json | Set-Content evidence/closeout.json
