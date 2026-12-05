$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$cargo = Join-Path $env:USERPROFILE '.cargo\bin\cargo.exe'
if (-not (Test-Path $cargo)) {
    $cargo = 'cargo.exe'
}

$vswhere = 'C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe'
$vsPath = if (Test-Path $vswhere) {
    (& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath).Trim()
}
if (-not $vsPath) {
    throw 'Visual C++ Build Tools are not installed. Install the VC tools workload.'
}

$vcRoot = Join-Path $vsPath 'VC\Tools\MSVC'
$vcVersion = Get-ChildItem $vcRoot -Directory | Sort-Object Name -Descending | Select-Object -First 1
$sdkRoot = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10'
$sdkVersion = Get-ChildItem (Join-Path $sdkRoot 'Lib') -Directory | Sort-Object Name -Descending | Select-Object -First 1
if (-not $vcVersion -or -not $sdkVersion) {
    throw 'The MSVC toolset or Windows SDK libraries are missing.'
}

$vc = $vcVersion.FullName
$sdk = $sdkVersion.FullName
$env:PATH = "$vc\bin\Hostx64\x64;$env:USERPROFILE\.cargo\bin;$env:SystemRoot\System32;$env:SystemRoot;$env:PATH"
$env:LIB = "$vc\lib\x64;$sdk\um\x64;$sdk\ucrt\x64"
$env:INCLUDE = "$vc\include;$sdkVersion.Parent.Parent.FullName\Include\$($sdkVersion.Name)\ucrt;$sdkVersion.Parent.Parent.FullName\Include\$($sdkVersion.Name)\shared;$sdkVersion.Parent.Parent.FullName\Include\$($sdkVersion.Name)\um"

Write-Host "Using MSVC: $($vcVersion.Name)"
Write-Host "Using Windows SDK: $($sdkVersion.Name)"
& $cargo build --release --manifest-path (Join-Path $repoRoot 'rust\Cargo.toml')
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
