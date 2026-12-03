# Installs Inno Setup 6.7.3 for the current user (CI runners), refusing the download unless its SHA-256 matches.
$ErrorActionPreference = 'Stop'
$version = '6.7.3'
$sha256 = '9c73c3bae7ed48d44112a0f48e66742c00090bdb5bef71d9d3c056c66e97b732'
$url = "https://github.com/jrsoftware/issrc/releases/download/is-$($version -replace '\.', '_')/innosetup-$version.exe"
$exe = Join-Path ([IO.Path]::GetTempPath()) "innosetup-$version.exe"

Invoke-WebRequest -Uri $url -OutFile $exe -UseBasicParsing
$hash = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
if ($hash -ne $sha256) { throw "Inno Setup download: SHA-256 $hash, expected $sha256" }
$p = Start-Process -FilePath $exe -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', '/CURRENTUSER' -Wait -PassThru
if ($p.ExitCode -ne 0) { throw "Inno Setup installer exit code $($p.ExitCode)" }
Write-Host "Inno Setup $version installed"
