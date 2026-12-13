param(
    [Parameter(Mandatory)] [guid]$Subscription,
    [Parameter(Mandatory)] [string]$ResourceGroup,
    [Parameter(Mandatory)] [string]$Deployment,
    [Parameter(Mandatory)] [switch]$ConfirmTemporarySqlAdmin
)

$ErrorActionPreference = 'Stop'
if (!$ConfirmTemporarySqlAdmin) { throw 'Explicitly confirm the temporary SQL administrator change.' }

function Invoke-AzChecked {
    param([string[]]$Arguments)
    $result = & az @Arguments --subscription "$Subscription" --only-show-errors
    if ($LASTEXITCODE -ne 0) { throw "Azure CLI failed: $($Arguments[0..1] -join ' ')." }
    return $result
}

$group = Invoke-AzChecked @('group', 'show', '-g', $ResourceGroup, '-o', 'json') | ConvertFrom-Json
if ($group.tags.workload -ne 'url-shortener-poc') { throw 'This script runs only in the isolated PoC group.' }
$deploymentInfo = Invoke-AzChecked @('deployment', 'sub', 'show', '-n', $Deployment, '-o', 'json') | ConvertFrom-Json
$outputs = $deploymentInfo.properties.outputs
if ($deploymentInfo.properties.provisioningState -ne 'Succeeded' -or
    $outputs.resourceGroupName.value -ne $ResourceGroup) { throw 'A successful deployment in the expected group is required.' }

$server = $outputs.sqlServerName.value
$job = $outputs.seedJobName.value
$seedName = $outputs.seedIdentityName.value
$seedSid = $outputs.seedIdentityPrincipalId.value
$serverId = "$($group.id)/providers/Microsoft.Sql/servers/$server"
$adminUrl = "https://management.azure.com$serverId/administrators/ActiveDirectory?api-version=2023-08-01"
$serverProperties = (Invoke-AzChecked @('sql', 'server', 'show', '-g', $ResourceGroup, '-n', $server, '-o', 'json') | ConvertFrom-Json)
if ($serverProperties.publicNetworkAccess -ne 'Disabled') { throw 'SQL public access must be disabled.' }
$admin = (Invoke-AzChecked @('rest', '--method', 'get', '--url', $adminUrl, '-o', 'json') | ConvertFrom-Json).properties
if (!$admin.sid -or !$admin.login -or !$admin.tenantId -or $admin.sid -eq $seedSid) {
    throw 'The original non-bootstrap Entra administrator could not be established.'
}

function Set-SqlAdmin {
    param([string]$Login, [string]$Sid)
    $body = @{
        properties = @{
            administratorType = 'ActiveDirectory'
            login = $Login
            sid = $Sid
            tenantId = $admin.tenantId
            azureADOnlyAuthentication = $true
        }
    } | ConvertTo-Json -Compress
    $file = [System.IO.Path]::GetTempFileName()
    try {
        Set-Content -LiteralPath $file -Value $body -Encoding utf8NoBOM
        Invoke-AzChecked @('rest', '--method', 'put', '--url', $adminUrl, '--body', "@$file", '-o', 'none')
        $deadline = (Get-Date).AddSeconds(90)
        do {
            $current = (Invoke-AzChecked @('rest', '--method', 'get', '--url', $adminUrl, '-o', 'json') | ConvertFrom-Json).properties
            if ($current.sid -eq $Sid) { return }
            Start-Sleep -Seconds 4
        } while ((Get-Date) -lt $deadline)
        throw 'Azure did not confirm the expected Entra SQL administrator.'
    } finally {
        Remove-Item -LiteralPath $file
    }
}

$running = Invoke-AzChecked @('containerapp', 'job', 'execution', 'list', '-g', $ResourceGroup, '-n', $job, '-o', 'json') | ConvertFrom-Json
if ($running | Where-Object { $_.properties.status -in @('Running', 'Processing', 'Pending') }) {
    throw 'The initializer Job already has an active execution.'
}

$initializationError = $null
try {
    Set-SqlAdmin -Login $seedName -Sid $seedSid
    $execution = Invoke-AzChecked @('containerapp', 'job', 'start', '-g', $ResourceGroup, '-n', $job, '--query', 'name', '-o', 'tsv')
    if (!$execution) { throw 'Azure did not return the Job execution name.' }
    $deadline = (Get-Date).AddMinutes(8)
    do {
        $executions = Invoke-AzChecked @('containerapp', 'job', 'execution', 'list', '-g', $ResourceGroup, '-n', $job, '-o', 'json') | ConvertFrom-Json
        $status = ($executions | Where-Object name -eq $execution).properties.status
        if ($status -eq 'Succeeded') {
            Write-Output "Initializer completed: $execution"
            break
        }
        if ($status -in @('Failed', 'Stopped', 'Canceled', 'Cancelled')) { throw "Initializer $execution ended with state $status." }
        Start-Sleep -Seconds 10
    } while ((Get-Date) -lt $deadline)
    if ($status -ne 'Succeeded') { throw "Initializer $execution was not confirmed complete." }
} catch {
    $initializationError = $_
} finally {
    $restored = $false
    for ($attempt = 0; !$restored -and $attempt -lt 3; $attempt++) {
        try {
            Set-SqlAdmin -Login $admin.login -Sid $admin.sid
            $restored = $true
        } catch {
            if ($attempt -eq 2) { throw 'URGENT: original Entra SQL administrator was not confirmed restored; check the SQL server before any further work.' }
            Start-Sleep -Seconds 5
        }
    }
    Write-Output 'Original Entra SQL administrator restored and verified.'
}
if ($initializationError) { throw $initializationError }
