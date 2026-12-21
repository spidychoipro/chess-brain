# 공식 Stockfish 포터블 빌드를 engines\stockfish 에 받는다. (무료, GPLv3)
# 빌드/실행에 인터넷은 필요 없다. 이 스크립트는 엔진이 없을 때만 한 번 돌리면 된다.
$ErrorActionPreference = "Stop"
$OutputEncoding = [Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Push-Location (Split-Path -Parent $MyInvocation.MyCommand.Path)

$dest = "engines\stockfish"
$exe = Join-Path $dest "stockfish-windows-x86-64-universal.exe"
$pinnedTag = "sf_19"
$pinnedSha256 = "3c8bf1f9ea66a09350a40df4f632288285ac206d99f33ab5842c408fc30b48a7"
$marker = Join-Path $dest ".verified-$pinnedTag-$pinnedSha256"
# 마커에는 고정 zip 해시(파일명)와 exe 해시(내용)를 함께 기록한다.
# 앱이 실행할 때마다 exe 해시를 재검증하므로, 기록이 없거나 다르면
# 기존 exe를 믿지 않고 고정 버전을 다시 받는다.
if ((Test-Path $exe) -and (Test-Path $marker) -and (Test-Path (Join-Path $dest "Copying.txt"))) {
    $recorded = Get-Content $marker -Raw -ErrorAction SilentlyContinue
    $exeSha256 = (Get-FileHash -Algorithm SHA256 $exe).Hash.ToLowerInvariant()
    if ($recorded -match "exe_sha256=$exeSha256") {
        Write-Host "검증된 Stockfish 있음: $exe ($pinnedTag)"
        Pop-Location
        exit 0
    }
    Write-Host "기존 Stockfish exe 해시 기록 없음/불일치 — 고정 버전으로 다시 받습니다."
}
if (Test-Path $exe) { Write-Host "기존 Stockfish 검증 기록 없음 — 고정 버전으로 다시 받습니다." }
$api = "https://api.github.com/repos/official-stockfish/Stockfish/releases/tags/$pinnedTag"
$release = Invoke-RestMethod -Uri $api -Headers @{ "User-Agent" = "chess-brain" }
$asset = $release.assets | Where-Object { $_.name -eq "stockfish-windows-x86-64-universal.zip" } | Select-Object -First 1
if (-not $asset) { throw "공식 릴리스에서 Windows 범용 빌드를 찾지 못했다." }

$tmp = Join-Path $env:TEMP "chess-brain-stockfish.zip"
Write-Host "받는 중: $($asset.name) ($([math]::Round($asset.size / 1MB))MB)"
Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $tmp -UseBasicParsing
$actualSha256 = (Get-FileHash -Algorithm SHA256 $tmp).Hash.ToLowerInvariant()
if ($actualSha256 -ne $pinnedSha256) { Remove-Item $tmp -Force -ErrorAction SilentlyContinue; throw "Stockfish 체크섬 불일치: expected $pinnedSha256, got $actualSha256" }
Write-Host "체크섬 검증 완료: $actualSha256"

$unpack = Join-Path $env:TEMP "chess-brain-stockfish-unpack"
if (Test-Path $unpack) { Remove-Item $unpack -Recurse -Force }
Expand-Archive -Path $tmp -DestinationPath $unpack -Force
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item (Join-Path $unpack "stockfish\*") $dest -Recurse -Force
Remove-Item $tmp -Force -ErrorAction SilentlyContinue
Remove-Item $unpack -Recurse -Force -ErrorAction SilentlyContinue

$exeSha256 = (Get-FileHash -Algorithm SHA256 $exe).Hash.ToLowerInvariant()
Set-Content -Path $marker -Value "exe_sha256=$exeSha256" -Encoding ASCII
Write-Host "완료: $exe"
Write-Host "라이선스: engines\stockfish\Copying.txt (GPLv3), 소스는 같은 폴더 src\ 포함"
Pop-Location
