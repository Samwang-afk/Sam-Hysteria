$ErrorActionPreference = "Stop"

$root = Split-Path $PSScriptRoot -Parent
$resources = Join-Path $root "src-tauri\resources"
$binaries = Join-Path $resources "binaries"
$rules = Join-Path $resources "rules"
$licenses = Join-Path $resources "licenses"
New-Item -ItemType Directory -Force $binaries, $rules, $licenses | Out-Null

function Assert-Hash([string]$Path, [string]$Expected) {
    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $Expected) { throw "SHA-256 mismatch for ${Path}: $actual" }
}

$archive = Join-Path $env:TEMP "sing-box-1.13.19-windows-amd64.zip"
$corePath = Join-Path $binaries "sing-box.exe"
$coreReady = (Test-Path $corePath) -and (Get-FileHash -LiteralPath $corePath -Algorithm SHA256).Hash.ToLowerInvariant() -eq "a4476dd768168a77e249050066bb32774addefcc37da123978623e7b2819de28"
if (-not $coreReady) {
    if (-not (Test-Path $archive) -or (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant() -ne "e011a4def2f5e2b143ed54adb2b1a20a6be407806ab4442f3667f1dd817a2c8d") {
        & curl.exe -fL --retry 3 --connect-timeout 15 -o $archive "https://github.com/SagerNet/sing-box/releases/download/v1.13.19/sing-box-1.13.19-windows-amd64.zip"
        if ($LASTEXITCODE -ne 0) { throw "Failed to download sing-box" }
    }
    Assert-Hash $archive "e011a4def2f5e2b143ed54adb2b1a20a6be407806ab4442f3667f1dd817a2c8d"
    $extract = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ("sam-hysteria2-" + [guid]::NewGuid().ToString("N")))
    Expand-Archive -LiteralPath $archive -DestinationPath $extract.FullName
    $core = Get-ChildItem $extract.FullName -Recurse -Filter "sing-box.exe" | Select-Object -First 1
    Copy-Item -LiteralPath $core.FullName -Destination $corePath -Force
}
Assert-Hash $corePath "a4476dd768168a77e249050066bb32774addefcc37da123978623e7b2819de28"

Invoke-WebRequest "https://raw.githubusercontent.com/SagerNet/sing-geosite/a70ce9f1f078f129cd40500f0bc0aee6eb6d59cd/geosite-cn.srs" -OutFile (Join-Path $rules "geosite-cn.srs")
Invoke-WebRequest "https://raw.githubusercontent.com/SagerNet/sing-geoip/b9c5e675b4d5359d4b47f4434fa7ae77e9991306/geoip-cn.srs" -OutFile (Join-Path $rules "geoip-cn.srs")
Assert-Hash (Join-Path $rules "geosite-cn.srs") "40b73b6ceb3571fed76e5811b06865ce4c9a709b7ccfa3297d22656eedf27866"
Assert-Hash (Join-Path $rules "geoip-cn.srs") "0acf5dad38fba9db2dade29ce5e4edc6902220944f30628ae46ed16cb0ec5edd"

Invoke-WebRequest "https://raw.githubusercontent.com/SagerNet/sing-box/v1.13.19/LICENSE" -OutFile (Join-Path $licenses "sing-box-LICENSE.txt")
Invoke-WebRequest "https://raw.githubusercontent.com/SagerNet/sing-geosite/dd64ae0ebf2ee69166c0510042b3e96c085f27df/LICENSE" -OutFile (Join-Path $licenses "sing-geosite-LICENSE.txt")
Invoke-WebRequest "https://raw.githubusercontent.com/SagerNet/sing-geoip/ecd02c178af5efbac38d427a8d178f940327de1f/LICENSE" -OutFile (Join-Path $licenses "sing-geoip-LICENSE.txt")
Write-Host "Pinned Windows runtime is ready."
