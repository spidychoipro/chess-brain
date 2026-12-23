# 릴리스 zip 만들기: dist\chess-brain 에서 data/config 를 빼고 압축하고,
# zip 안에 개인 데이터가 없는지 목록으로 다시 확인한다.
# 사용법: .\build.ps1 후  .\make-release.ps1 -Version v0.4.0
param(
    [Parameter(Mandatory = $true)][string]$Version
)
$ErrorActionPreference = "Stop"
$OutputEncoding = [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location $PSScriptRoot

$src = Join-Path $PSScriptRoot "dist\chess-brain"
$exe = Join-Path $src "chess-brain.exe"
if (-not (Test-Path $exe)) { throw "빌드본이 없습니다: $exe (먼저 .\build.ps1)" }

$stage = Join-Path $env:TEMP ("chess-brain-release-" + [guid]::NewGuid().ToString("N"))
$stageApp = Join-Path $stage "chess-brain"
New-Item -ItemType Directory -Force -Path $stageApp | Out-Null
try {
    Get-ChildItem $src -Force |
        Where-Object { $_.Name -notin @("data", "config") } |
        ForEach-Object { Copy-Item $_.FullName (Join-Path $stageApp $_.Name) -Recurse -Force }

    # 스테이징에 개인 데이터가 섞이지 않았는지 확인
    foreach ($sub in @("data", "config")) {
        if (Test-Path (Join-Path $stageApp $sub)) { throw "스테이징에 $sub 가 들어갔습니다" }
    }

    $zip = Join-Path $PSScriptRoot ("chess-brain-" + $Version + "-windows.zip")
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Compress-Archive -Path $stageApp -DestinationPath $zip

    # zip 목록 재확인
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [System.IO.Compression.ZipFile]::OpenRead($zip)
    try {
        $bad = $archive.Entries | Where-Object {
            $_.FullName -match '(^|/)(data|config)/'
        }
        if ($bad) { throw "zip 안에 data/config 가 있습니다: $($bad[0].FullName)" }
        $count = $archive.Entries.Count
    } finally {
        $archive.Dispose()
    }

    $hash = (Get-FileHash $zip -Algorithm SHA256).Hash
    Write-Host "== 릴리스 zip 완료: $zip =="
    Write-Host "파일 수: $count (data/config 없음 확인)"
    Write-Host "SHA256: $hash"
} finally {
    Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
}
