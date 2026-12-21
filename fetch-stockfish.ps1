# 공식 Stockfish 포터블 빌드를 engines\stockfish 에 받는다. (무료, GPLv3)
# 빌드/실행에 인터넷은 필요 없다. 이 스크립트는 엔진이 없을 때만 한 번 돌리면 된다.
$ErrorActionPreference = "Stop"
$OutputEncoding = [Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Push-Location (Split-Path -Parent $MyInvocation.MyCommand.Path)

$dest = "engines\stockfish"
$exe = Join-Path $dest "stockfish-windows-x86-64-universal.exe"
$assetName = "stockfish-windows-x86-64-universal.zip"
# 최신 확인이 실패했을 때 물러날 고정 버전.
$pinnedTag = "sf_19"
$pinnedSha256 = "3c8bf1f9ea66a09350a40df4f632288285ac206d99f33ab5842c408fc30b48a7"
# 마커에는 받은 태그/zip 해시(파일명)와 exe 해시(내용)를 함께 기록한다.
# 앱이 실행할 때마다 exe 해시를 재검증하므로, 기록이 없거나 다르면
# 기존 exe를 믿지 않고 공식 버전을 다시 받는다.
if ((Test-Path $exe) -and (Test-Path (Join-Path $dest "Copying.txt"))) {
    $exeSha256 = (Get-FileHash -Algorithm SHA256 $exe).Hash.ToLowerInvariant()
    foreach ($old in @(Get-ChildItem $dest -Filter ".verified-*" -ErrorAction SilentlyContinue)) {
        $recorded = Get-Content $old.FullName -Raw -ErrorAction SilentlyContinue
        if ($recorded -match "exe_sha256=$exeSha256") {
            Write-Host "검증된 Stockfish 있음: $exe ($($old.Name))"
            Pop-Location
            exit 0
        }
    }
    Write-Host "기존 Stockfish 검증 기록 없음/불일치 — 공식 버전을 다시 받습니다."
}

# GitHub API 무인증 호출은 rate limit(403)에 걸릴 수 있어 API 없이
# github.com 웹 주소만 쓴다. releases/latest 리다이렉트로 최신 태그를,
# releases/expanded_assets/<태그> 페이지에서 공식 sha256을 읽는다.
$tag = $pinnedTag
$expectedSha256 = $pinnedSha256
try {
    $req = [System.Net.HttpWebRequest]::Create("https://github.com/official-stockfish/Stockfish/releases/latest")
    $req.AllowAutoRedirect = $false
    $req.UserAgent = "chess-brain"
    $resp = $req.GetResponse()
    $location = $resp.Headers["Location"]
    $resp.Close()
    if ($location -notmatch "/releases/tag/([^/?#]+)") { throw "최신 태그 확인 실패" }
    $latestTag = [System.Uri]::UnescapeDataString($Matches[1])
    if ($latestTag -notmatch "^[A-Za-z0-9_.-]+$") { throw "최신 태그 형식 오류" }
    $assetsPage = Invoke-WebRequest -Uri "https://github.com/official-stockfish/Stockfish/releases/expanded_assets/$latestTag" -UseBasicParsing -Headers @{ "User-Agent" = "chess-brain" }
    $found = $null
    foreach ($block in ($assetsPage.Content -split "<li")) {
        if ($block.Contains($assetName) -and $block -match "sha256:([0-9a-f]{64})") {
            $found = $Matches[1]
            break
        }
    }
    if (-not $found) { throw "공식 해시를 찾지 못함" }
    $tag = $latestTag
    $expectedSha256 = $found
    Write-Host "최신 Stockfish: $tag"
} catch {
    Write-Host "최신 확인 실패 — 고정 버전 $pinnedTag 로 받습니다. ($($_.Exception.Message))"
}
$assetUrl = "https://github.com/official-stockfish/Stockfish/releases/download/$tag/$assetName"

$tmp = Join-Path $env:TEMP "chess-brain-stockfish.zip"
Write-Host "받는 중: $assetName ($tag)"
Invoke-WebRequest -Uri $assetUrl -OutFile $tmp -UseBasicParsing -Headers @{ "User-Agent" = "chess-brain" }
$actualSha256 = (Get-FileHash -Algorithm SHA256 $tmp).Hash.ToLowerInvariant()
if ($actualSha256 -ne $expectedSha256) { Remove-Item $tmp -Force -ErrorAction SilentlyContinue; throw "Stockfish 체크섬 불일치: expected $expectedSha256, got $actualSha256" }
Write-Host "체크섬 검증 완료: $actualSha256"

$unpack = Join-Path $env:TEMP "chess-brain-stockfish-unpack"
if (Test-Path $unpack) { Remove-Item $unpack -Recurse -Force }
Expand-Archive -Path $tmp -DestinationPath $unpack -Force
New-Item -ItemType Directory -Force -Path $dest | Out-Null
# 실행 중인 exe는 덮어쓸 수 없지만 이름 바꾸기는 된다. 직접 복사가
# 막히면 기존 파일을 .old- 이름으로 옆에 옮긴 뒤 새 파일을 넣는다.
Get-ChildItem $dest -Filter "*.old-*" -ErrorAction SilentlyContinue |
    Remove-Item -Force -ErrorAction SilentlyContinue
$srcRoot = Join-Path $unpack "stockfish"
foreach ($file in @(Get-ChildItem $srcRoot -Recurse -File)) {
    $rel = $file.FullName.Substring($srcRoot.Length + 1)
    $target = Join-Path $dest $rel
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
    try {
        Copy-Item $file.FullName $target -Force
    } catch {
        if (-not (Test-Path $target)) { throw }
        $backup = "$target.old-$PID-$([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds())"
        Move-Item $target $backup -Force
        try {
            Copy-Item $file.FullName $target -Force
        } catch {
            Move-Item $backup $target -Force -ErrorAction SilentlyContinue
            throw
        }
        Remove-Item $backup -Force -ErrorAction SilentlyContinue
    }
}
Remove-Item $tmp -Force -ErrorAction SilentlyContinue
Remove-Item $unpack -Recurse -Force -ErrorAction SilentlyContinue
if (-not (Test-Path $exe)) {
    $candidates = @(Get-ChildItem $dest -Filter "stockfish*.exe")
    if ($candidates.Count -ne 1) { throw "받은 Stockfish에서 실행 파일을 찾지 못했습니다." }
    Move-Item $candidates[0].FullName $exe -Force
}

Get-ChildItem $dest -Filter ".verified-*" -ErrorAction SilentlyContinue | Remove-Item -Force
$marker = Join-Path $dest ".verified-$tag-$expectedSha256"
$exeSha256 = (Get-FileHash -Algorithm SHA256 $exe).Hash.ToLowerInvariant()
Set-Content -Path $marker -Value "exe_sha256=$exeSha256" -Encoding ASCII
Write-Host "완료: $exe ($tag)"
Write-Host "라이선스: engines\stockfish\Copying.txt (GPLv3), 소스는 같은 폴더 src\ 포함"
Pop-Location
