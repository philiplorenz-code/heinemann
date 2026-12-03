$ErrorActionPreference = 'Stop'
$employee = $env:EMPLOYEE | ConvertFrom-Json
$uri = "http://legacy:8000/erp/$($employee.employeeId)"

try {
    $result = Invoke-RestMethod -Method Put -Uri $uri `
        -ContentType 'application/json' -Body $env:EMPLOYEE -TimeoutSec 8
    if (-not $result.ok) { throw 'ERP rejected employee data' }
    $account = Invoke-RestMethod -Uri $uri -TimeoutSec 8
    if ($account.employeeId -cne $employee.employeeId -or
        $account.department -cne $employee.department) { throw 'ERP verification failed' }
} catch {
    throw 'ERP account could not be created or verified; inspect the ERP lab service.'
}

$output = @{ outputs = @{ verified = $true; created = $result.created } }
Write-Output ('::' + ($output | ConvertTo-Json -Compress) + '::')
