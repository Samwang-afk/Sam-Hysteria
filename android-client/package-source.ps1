[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$OutputPath,
    [Parameter(Mandatory = $true)]
    [string]$WorkDirectory,
    [string]$Revision = 'HEAD',
    [string]$Version = '0.2.4'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$singBoxCommit = 'b5ebaa1fc0f2b94256180b95468e73ef53caa27d'
$androidCommit = 'aed2b6ea126e627fca2c6189a944000dcf5315b5'
$singBoxUrl = "https://codeload.github.com/SagerNet/sing-box/tar.gz/$singBoxCommit"
$androidUrl = "https://codeload.github.com/SagerNet/sing-box-for-android/tar.gz/$androidCommit"
$rootName = "Sam-Hysteria-$Version-source"

$repositoryRoot = (& git -C $PSScriptRoot rev-parse --show-toplevel).Trim()
if ($LASTEXITCODE -ne 0 -or -not $repositoryRoot) { throw 'Not inside the project repository.' }

$workRoot = [IO.Path]::GetFullPath($WorkDirectory)
$output = [IO.Path]::GetFullPath($OutputPath)
if (Test-Path -LiteralPath $output) { throw "Output already exists: $output" }
New-Item -ItemType Directory -Force -Path $workRoot | Out-Null
New-Item -ItemType Directory -Force -Path ([IO.Path]::GetDirectoryName($output)) | Out-Null

$stage = Join-Path $workRoot ('.sam-android-source-' + [Guid]::NewGuid().ToString('N'))
$workPrefix = $workRoot.TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
if (-not $stage.StartsWith($workPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Unsafe staging path.'
}
New-Item -ItemType Directory -Path $stage | Out-Null

try {
    $clientTar = Join-Path $stage 'android-client.tar'
    & git -C $repositoryRoot archive --format=tar "--prefix=$rootName/" "--output=$clientTar" $Revision -- android-client
    if ($LASTEXITCODE -ne 0) { throw 'git archive failed.' }
    & tar -xf $clientTar -C $stage
    if ($LASTEXITCODE -ne 0) { throw 'Could not extract the Android client source.' }
    Remove-Item -LiteralPath $clientTar

    $sourceRoot = Join-Path $stage $rootName
    $singBoxArchive = Join-Path $stage 'sing-box.tar.gz'
    $androidArchive = Join-Path $stage 'sing-box-android.tar.gz'
    Invoke-WebRequest -Uri $singBoxUrl -OutFile $singBoxArchive -MaximumRedirection 0
    Invoke-WebRequest -Uri $androidUrl -OutFile $androidArchive -MaximumRedirection 0

    $singBoxExtract = Join-Path $stage 'sing-box-extract'
    $androidExtract = Join-Path $stage 'android-extract'
    New-Item -ItemType Directory -Path $singBoxExtract, $androidExtract | Out-Null
    & tar -xzf $singBoxArchive -C $singBoxExtract
    if ($LASTEXITCODE -ne 0) { throw 'Could not extract sing-box source.' }
    & tar -xzf $androidArchive -C $androidExtract
    if ($LASTEXITCODE -ne 0) { throw 'Could not extract sing-box Android source.' }

    $singBoxSource = @(Get-ChildItem -LiteralPath $singBoxExtract -Directory)
    $androidSource = @(Get-ChildItem -LiteralPath $androidExtract -Directory)
    if ($singBoxSource.Count -ne 1 -or $androidSource.Count -ne 1) {
        throw 'Unexpected upstream source archive layout.'
    }
    $singBoxTarget = Join-Path $sourceRoot 'sing-box'
    Move-Item -LiteralPath $singBoxSource[0].FullName -Destination $singBoxTarget
    $androidTarget = Join-Path $singBoxTarget 'clients/android'
    if (Test-Path -LiteralPath $androidTarget) { throw 'sing-box Android source target already exists.' }
    Move-Item -LiteralPath $androidSource[0].FullName -Destination $androidTarget

    $hashes = @(
        "$(Get-FileHash -Algorithm SHA256 $singBoxArchive | Select-Object -ExpandProperty Hash)  sing-box-$singBoxCommit.tar.gz"
        "$(Get-FileHash -Algorithm SHA256 $androidArchive | Select-Object -ExpandProperty Hash)  sing-box-for-android-$androidCommit.tar.gz"
    ) -join "`n"
    [IO.File]::WriteAllText(
        (Join-Path $sourceRoot 'UPSTREAM_SOURCES.sha256'),
        $hashes.ToLowerInvariant() + "`n",
        [Text.UTF8Encoding]::new($false)
    )

    $required = @(
        'android-client/gradlew'
        'android-client/SOURCE_BUILD.md'
        'android-client/THIRD_PARTY_NOTICES.md'
        'sing-box/LICENSE'
        'sing-box/clients/android'
        'UPSTREAM_SOURCES.sha256'
    )
    foreach ($relative in $required) {
        if (-not (Test-Path -LiteralPath (Join-Path $sourceRoot $relative))) {
            throw "Source archive is missing $relative"
        }
    }
    $gradlewBytes = [IO.File]::ReadAllBytes((Join-Path $sourceRoot 'android-client/gradlew'))
    if ($gradlewBytes -contains 13) { throw 'gradlew must use LF line endings.' }

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::Open($output, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($file in Get-ChildItem -LiteralPath $sourceRoot -File -Recurse | Sort-Object FullName) {
            $relative = [IO.Path]::GetRelativePath($stage, $file.FullName).Replace('\', '/')
            $entry = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $archive,
                $file.FullName,
                $relative,
                [IO.Compression.CompressionLevel]::Optimal
            )
            $prefix = [byte[]]::new(2)
            $input = [IO.File]::OpenRead($file.FullName)
            try { $prefixLength = $input.Read($prefix, 0, 2) } finally { $input.Dispose() }
            $executable = $relative.EndsWith('/gradlew', [StringComparison]::Ordinal) -or
                ($prefixLength -eq 2 -and $prefix[0] -eq 35 -and $prefix[1] -eq 33)
            $mode = if ($executable) { 33261L } else { 33188L }
            $entry.ExternalAttributes = [int](($mode * 65536L) - 4294967296L)
        }
    } finally {
        $archive.Dispose()
    }

    $verify = [IO.Compression.ZipFile]::OpenRead($output)
    try {
        $entryNames = @($verify.Entries | ForEach-Object FullName)
        foreach ($relative in $required) {
            $expected = "$rootName/$relative"
            if ($relative.EndsWith('android')) {
                if (-not ($entryNames | Where-Object { $_.StartsWith("$expected/", [StringComparison]::Ordinal) })) {
                    throw "Created archive is missing $relative"
                }
            } elseif ($expected -notin $entryNames) {
                throw "Created archive is missing $relative"
            }
        }
        $gradlewEntry = $verify.GetEntry("$rootName/android-client/gradlew")
        $attributes = [BitConverter]::ToUInt32([BitConverter]::GetBytes($gradlewEntry.ExternalAttributes), 0)
        if ((($attributes -shr 16) -band 73) -ne 73) { throw 'gradlew is not executable in the ZIP metadata.' }
    } finally {
        $verify.Dispose()
    }

    Get-FileHash -Algorithm SHA256 $output
} finally {
    if (Test-Path -LiteralPath $stage) {
        $resolvedStage = [IO.Path]::GetFullPath($stage)
        if (-not $resolvedStage.StartsWith($workPrefix, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Refusing to remove an unsafe staging path.'
        }
        Remove-Item -LiteralPath $resolvedStage -Recurse -Force
    }
}
