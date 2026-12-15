$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (!(Test-Path .env)) { Copy-Item .env.example .env }
[System.IO.Directory]::CreateDirectory("$PSScriptRoot/secrets") | Out-Null
$generator = [Security.Cryptography.RandomNumberGenerator]::Create()
try {
    foreach ($role in 'db','master','owner','device','scheduler') {
        $file = "$PSScriptRoot/secrets/next_$role.txt"
        if (!(Test-Path -LiteralPath $file)) {
            $bytes = New-Object byte[] 32
            $generator.GetBytes($bytes)
            $value = [BitConverter]::ToString($bytes).Replace('-', '')
            [IO.File]::WriteAllText($file, $value)
        }
    }
} finally { $generator.Dispose() }
Write-Output 'Local credentials ready. Keep secrets/next_master.txt safe.'
