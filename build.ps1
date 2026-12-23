# chess-brain 실행 파일 빌드 (PyInstaller, onedir + windowed)
# onedir = 실행 시 매번 74MB 를 임시폴더에 풀지 않아서 시작이 빠르다.
# 결과: dist\chess-brain\chess-brain.exe  → 더블클릭으로 실행
#
# 주의: PyInstaller --noconfirm 은 출력 폴더(dist\chess-brain)를 통째로 지운다.
#   그 안에 사용자 설정(config\config.json, token.json ...)과 학습 DB(data\app.db)가
#   같이 들어 있다. 빌드 전에 backups\build-<시각> 으로 복사해두고, 성공하든
#   실패하든 그 사본을 남기고 되돌린다. 임시폴더는 쓰지 않는다(청소되면 끝).
param(
    # 기본은 PyInstaller 분석 캐시(build\)를 재사용해 빠르게 빌드한다 (#217).
    # PyInstaller 는 spec/모듈 변경을 스스로 감지해 필요한 부분만 다시 분석하므로
    # 캐시 재사용이 오래된 산출물을 내보내지 않는다. 그래도 처음부터 다시
    # 분석하고 싶으면 .\build.ps1 -Clean 으로 실행한다.
    [switch]$Clean
)
$ErrorActionPreference = "Stop"
$OutputEncoding = [Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# 단계별 시간 로그 (#217): 어디가 오래 걸리는지 수치로 본다.
$script:buildStopwatch = [System.Diagnostics.Stopwatch]::StartNew()
$script:stageStopwatch = [System.Diagnostics.Stopwatch]::StartNew()
function Write-StageTime([string]$stage) {
    $sec = $script:stageStopwatch.Elapsed.TotalSeconds
    Write-Host ("   [{0}] {1:N1}초" -f $stage, $sec)
    $script:stageStopwatch.Restart()
}

# 설정/DB 복사는 작은 파일이 많아 Copy-Item 이 느리다. robocopy 병렬 복사로
# 바꾸되 의미는 같다(전부 복사, 백업 유지). 잠긴 파일 재시도는 짧게 제한한다
# (robocopy 기본값은 사실상 무한 재시도라 반드시 /R 을 준다).
function Copy-TreeFast([string]$src, [string]$dst) {
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    if (Get-Command robocopy -ErrorAction SilentlyContinue) {
        & robocopy $src $dst /E /MT:16 /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
        # robocopy 종료 코드 0~7 은 성공(복사됨/이미 같음 등), 8 이상이 실패다.
        if ($LASTEXITCODE -ge 8) { throw "복사 실패 (robocopy $LASTEXITCODE): $src -> $dst" }
    } else {
        Copy-Item (Join-Path $src "*") $dst -Recurse -Force -ErrorAction Stop
    }
}

# 앱이 켜진 채로 빌드하면 PyInstaller 가 dist\chess-brain 을 지우려다
# 파일 잠금(WinError 5/32)에 걸려 빌드가 실패한다. 빌드 전에 이 저장소의
# 앱을 닫는다. 대상은 셋이다:
#   1) dist\chess-brain 안에서 실행된 모든 프로세스 (빌드본 exe 와 그
#      Stockfish 자식 포함 — 자식이 남으면 engines 파일이 잠긴 채 남는다)
#   2) run-dev.ps1 로 띄운 개발 실행 (python main.py). dist 를 데이터
#      폴더로 공유하므로 DB 와 dist 안 Stockfish 를 똑같이 잠근다.
#      창 제목이 chess-brain 인 python 만 대상으로 해 다른 main.py 는
#      건드리지 않는다.
#   3) 위 프로세스들의 자식 전부 (Stockfish 등)
# 이름이 같은 다른 폴더/설치본의 chess-brain 은 건드리지 않는다.
function Get-AppProcesses([string]$distHome, [string]$repoRoot) {
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
    if ($all.Count -eq 0) { return @() }
    $mainPy = Join-Path $repoRoot "main.py"
    $roots = @()
    foreach ($proc in $all) {
        if ($proc.ProcessId -eq $PID) { continue }
        $exe = $proc.ExecutablePath
        $isTarget = $false
        if ($exe -and $exe.StartsWith($distHome + "\", [StringComparison]::OrdinalIgnoreCase)) {
            $isTarget = $true
        } elseif ($exe -and $proc.Name -like "stockfish*" -and
                  $exe.StartsWith($repoRoot + "\", [StringComparison]::OrdinalIgnoreCase)) {
            $isTarget = $true
        } elseif ($proc.Name -in @("python.exe", "pythonw.exe") -and $proc.CommandLine -and
                  ($proc.CommandLine -match '(?i)(^|[\s"])main\.py([\s"]|$)')) {
            if ($proc.CommandLine.IndexOf($mainPy, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
                $isTarget = $true
            } else {
                # run-dev 는 상대 경로(main.py)로 띄운다. 창 제목으로 확인한다.
                $gp = Get-Process -Id $proc.ProcessId -ErrorAction SilentlyContinue
                if ($gp -and $gp.MainWindowTitle -like "chess-brain*") { $isTarget = $true }
            }
        }
        if ($isTarget) { $roots += $proc }
    }
    # 자식 프로세스까지 모은다 (부모가 죽어도 Stockfish 가 남는 경우 방지).
    $targets = @{}
    $queue = @($roots)
    while ($queue.Count -gt 0) {
        $cur = $queue[0]
        $queue = @($queue | Select-Object -Skip 1)
        if ($targets.ContainsKey([int]$cur.ProcessId)) { continue }
        $targets[[int]$cur.ProcessId] = $cur
        $queue += @($all | Where-Object { $_.ParentProcessId -eq $cur.ProcessId -and $_.ProcessId -ne $PID })
    }
    return @($targets.Values)
}

function Close-RunningApp([string]$exePath) {
    $fullExe = [IO.Path]::GetFullPath($exePath)
    $distHome = Split-Path -Parent $fullExe
    $repoRoot = Split-Path -Parent (Split-Path -Parent $distHome)
    $targets = @(Get-AppProcesses $distHome $repoRoot)
    if ($targets.Count -eq 0) { return }

    Write-Host "== 열려 있는 chess-brain 앱을 닫습니다 (빌드 폴더 잠금 해제) =="
    # 먼저 정상 종료를 시도한다. 창이 있는 프로세스에 닫기 신호를 보내면
    # 앱이 동기화 상태를 저장하고 스스로 종료할 시간을 벌 수 있다.
    foreach ($proc in $targets) {
        $gp = Get-Process -Id $proc.ProcessId -ErrorAction SilentlyContinue
        try {
            if ($gp -and $gp.MainWindowHandle -ne [IntPtr]::Zero) {
                $gp.CloseMainWindow() | Out-Null
            }
        } catch { }
    }
    $deadline = (Get-Date).AddSeconds(5)
    while ((Get-Date) -lt $deadline) {
        $alive = @($targets | Where-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue })
        if ($alive.Count -eq 0) { break }
        Start-Sleep -Milliseconds 200
    }
    # 그래도 남아 있으면 강제 종료한다 (자식부터).
    foreach ($proc in @($targets | Sort-Object ProcessId -Descending)) {
        if (Get-Process -Id $proc.ProcessId -ErrorAction SilentlyContinue) {
            Write-Host "   앱이 아직 종료되지 않아 강제 종료합니다 ($($proc.Name) PID $($proc.ProcessId))"
            Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
        }
    }
    $deadline = (Get-Date).AddSeconds(5)
    while ((Get-Date) -lt $deadline) {
        if (@(Get-AppProcesses $distHome $repoRoot).Count -eq 0) { break }
        Start-Sleep -Milliseconds 200
    }
    $left = @(Get-AppProcesses $distHome $repoRoot)
    if ($left.Count -gt 0) {
        $desc = ($left | ForEach-Object { "$($_.Name) PID $($_.ProcessId)" }) -join ", "
        throw "앱을 닫지 못했습니다: $desc — 작업 관리자에서 종료한 뒤 다시 빌드하세요."
    }
    # 프로세스가 죽어도 파일 잠금이 풀리기까지 잠깐 걸릴 수 있다.
    # DB 파일을 배타적으로 열어보며 잠금 해제를 확인한다.
    $dbPath = Join-Path $distHome "data\app.db"
    if (Test-Path $dbPath) {
        foreach ($attempt in 1..25) {
            try {
                $stream = [IO.File]::Open($dbPath, [IO.FileMode]::Open,
                    [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
                $stream.Close()
                break
            } catch {
                if ($attempt -eq 25) {
                    throw "앱을 닫았는데도 DB 파일 잠금이 풀리지 않았습니다: $dbPath — 작업 관리자에서 chess-brain 이 남아 있는지 확인하세요."
                }
                Start-Sleep -Milliseconds 200
            }
        }
    }
    Write-Host "== 앱 종료 완료 =="
}

# fetch 가 실행 중인 Stockfish 를 옆으로 밀면 *.old-* 파일이 남는다.
# 앱을 닫아도 이 파일이 읽기 전용이거나 잠금이 늦게 풀리면 PyInstaller 의
# dist 폴더 삭제가 WinError 5 로 실패한다 (앱이 꺼져 있어도 재현됨).
# 빌드 전에 지우고, 잠겨서 못 지우면 backups 로 옮겨 삭제 경로에서 뺀다.
# 실행 중인 exe 도 같은 드라이브 안 이름 바꾸기/이동은 허용된다.
function Clear-StaleOldEngineFiles([string]$repoRoot) {
    $dirs = @(
        (Join-Path $repoRoot "dist\chess-brain\engines\stockfish"),
        (Join-Path $repoRoot "engines\stockfish")
    )
    foreach ($dir in $dirs) {
        if (-not (Test-Path $dir)) { continue }
        foreach ($file in @(Get-ChildItem $dir -Recurse -Force -Filter "*.old-*" -File -ErrorAction SilentlyContinue)) {
            $removed = $false
            foreach ($attempt in 1..5) {
                try {
                    if ($file.Attributes -band [IO.FileAttributes]::ReadOnly) {
                        $file.Attributes = $file.Attributes -band (-bnot [IO.FileAttributes]::ReadOnly)
                    }
                    Remove-Item $file.FullName -Force -ErrorAction Stop
                    $removed = $true
                    break
                } catch {
                    if ($attempt -lt 5) { Start-Sleep -Milliseconds 200 }
                }
            }
            if ($removed) { continue }
            # 못 지우면 옮긴다. dist 안에 남아 있으면 PyInstaller 삭제가
            # 또 막히고, engines 안에 남아 있으면 동봉 복사로 다시 들어간다.
            $asideDir = Join-Path $repoRoot ("backups\stale-old-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
            New-Item -ItemType Directory -Force -Path $asideDir | Out-Null
            $aside = Join-Path $asideDir $file.Name
            if (Test-Path $aside) {
                $aside = Join-Path $asideDir ($file.Name + "-" + [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds())
            }
            try {
                Move-Item $file.FullName $aside -Force -ErrorAction Stop
                Write-Host "== 잠긴 옛 Stockfish 파일을 옮겼습니다: $($file.FullName) -> $aside =="
            } catch {
                throw "옛 Stockfish 파일을 지우거나 옮기지 못했습니다: $($file.FullName) — 작업 관리자에서 stockfish 프로세스를 종료한 뒤 다시 빌드하세요."
            }
        }
    }
}

# 패키지 설치/Stockfish 다운로드보다 먼저 닫는다. 앱이 켜진 채로
# fetch 가 돌면 실행 중인 Stockfish 를 옆으로 밀어 .old 파일이 남고,
# 그 파일 잠금 때문에 PyInstaller 폴더 삭제가 실패한다.
Close-RunningApp (Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "dist\chess-brain\chess-brain.exe")
Clear-StaleOldEngineFiles (Split-Path -Parent $MyInvocation.MyCommand.Path)

$py = "C:\Users\swpar\AppData\Local\Programs\Python\Python315\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

# 필요한 패키지가 없으면 자동으로 설치한다. 사용자가 pip 명령을 따로 칠 필요 없음.
function Test-BuildImports {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $py -c "import chess, PySide6, PyInstaller" 2>$null
        return ($LASTEXITCODE -eq 0)
    } finally {
        $ErrorActionPreference = $prev
    }
}

Push-Location (Split-Path -Parent $MyInvocation.MyCommand.Path)
try {
    if (Test-BuildImports) {
        Write-Host "== 필요한 패키지 이미 있음 — 설치 건너뜀 =="
    } else {
        Write-Host "== 필요한 패키지가 없습니다. 자동 설치합니다 (requirements.txt + pyinstaller) =="
        Write-Host "   처음 한 번만 시간이 걸립니다. 잠시 기다려 주세요..."
        & $py -m pip install -r requirements.txt pyinstaller
        if ($LASTEXITCODE -ne 0) {
            throw "패키지 자동 설치 실패 — 인터넷 연결을 확인하거나, 수동으로 실행하세요: py -m pip install -r requirements.txt pyinstaller"
        }
        if (-not (Test-BuildImports)) {
            # 3.14 site-packages fallback (기존 동작 유지)
            $fallback = "C:\Users\swpar\AppData\Local\Programs\Python\Python314\Lib\site-packages"
            if (Test-Path $fallback) {
                Write-Host "== 설치 후에도 import 실패 — 3.14 site-packages 사용 =="
                $own = Join-Path (Split-Path $py) "Lib\site-packages"
                $env:PYTHONPATH = $own + [IO.Path]::PathSeparator + $fallback +
                    [IO.Path]::PathSeparator + $env:PYTHONPATH
            }
            if (-not (Test-BuildImports)) {
                throw "패키지 설치 후에도 import 실패 — 수동으로 확인하세요: py -m pip install -r requirements.txt pyinstaller"
            }
        }
        Write-Host "== 패키지 설치 완료 =="
    }
} finally {
    Pop-Location
}


# Stockfish 검증 기록/라이선스가 없으면 fetch-stockfish.ps1 을 자동 실행한다.
# 빌드 다 하고 마지막에 멈추지 않도록 PyInstaller 전에 미리 준비한다.
function Test-StockfishVerified {
    $engineSrc = "engines\stockfish"
    if (-not (Test-Path $engineSrc)) { return $false }
    $marker = Get-ChildItem $engineSrc -Filter ".verified-*" -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $marker -or -not (Test-Path (Join-Path $engineSrc "Copying.txt"))) { return $false }
    # 앱이 실행 시 재검증할 exe 해시 기록까지 있어야 검증된 것으로 본다.
    $recorded = Get-Content $marker.FullName -Raw -ErrorAction SilentlyContinue
    return [bool]($recorded -match "exe_sha256=[0-9a-f]{64}")
}

function Ensure-Stockfish {
    if (Test-StockfishVerified) {
        Write-Host "== 검증된 Stockfish 있음 — fetch 건너뜀 =="
        return
    }
    Write-Host "== Stockfish 검증 기록/라이선스 없음 — fetch-stockfish.ps1 자동 실행 =="
    Write-Host "   처음 한 번만 다운로드합니다. 잠시 기다려 주세요..."
    # 지금 돌고 있는 PowerShell(pwsh/Windows PowerShell)로 자식 스크립트를
    # 실행한다. powershell.exe(5.1)로 강제하면 인코딩이 달라 한글 출력이 깨진다.
    $hostExe = (Get-Process -Id $PID).Path
    if (-not $hostExe) { $hostExe = "powershell" }
    & $hostExe -ExecutionPolicy Bypass -File .\fetch-stockfish.ps1
    if ($LASTEXITCODE -ne 0) {
        throw "Stockfish 자동 가져오기 실패 — 인터넷 연결을 확인하거나, 수동으로 실행하세요: .\fetch-stockfish.ps1"
    }
    if (-not (Test-StockfishVerified)) {
        throw "Stockfish 자동 가져오기 후에도 검증 기록/라이선스 없음 — 수동으로 확인하세요: .\fetch-stockfish.ps1"
    }
    Write-Host "== Stockfish 준비 완료 =="
}

Push-Location (Split-Path -Parent $MyInvocation.MyCommand.Path)
try {
    Ensure-Stockfish
} catch {
    Pop-Location
    throw
}

$out = "dist\chess-brain"

# 백업 복사 전에 앱을 닫아야 DB 사본이 일관되고, PyInstaller 의 폴더 삭제도
# 파일 잠금에 걸리지 않는다.
Close-RunningApp (Join-Path (Get-Location).Path "dist\chess-brain\chess-brain.exe")

$backupRoot = Join-Path (Get-Location).Path "backups"
New-Item -ItemType Directory -Force -Path $backupRoot | Out-Null
$keep = Join-Path $backupRoot ("build-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Force -Path $keep | Out-Null

# -- 빌드 전: 사용자 설정/DB 를 영구 백업 ------------------------------------
$saved = @()
foreach ($sub in @("config", "data")) {
    $src = Join-Path $out $sub
    if (Test-Path $src) {
        Copy-TreeFast $src (Join-Path $keep $sub)
        $saved += $sub
    }
}
if ($saved.Count -gt 0) {
    Write-Host "== 설정/DB 백업: $keep =="
}

# exe 아이콘을 현재 테마 색으로 재생성 (옛 파란 .ico 방지)
& $py tools\make_icon.py
if ($LASTEXITCODE -ne 0) { throw "아이콘 재생성 실패" }

Write-Host "== PyInstaller 확인 완료 =="

# 복원은 조용히 실패하면 안 된다 (#221). 잠금이 풀릴 때까지 몇 번 재시도하고,
# 그래도 안 되면 $false 를 돌려 호출 쪽이 오류/경고로 드러낸다.
$restore = {
    foreach ($sub in @("config", "data")) {
        $bk = Join-Path $keep $sub
        if (-not (Test-Path $bk)) { continue }
        $dst = Join-Path $out $sub
        $done = $false
        foreach ($attempt in 1..5) {
            try {
                Copy-TreeFast $bk $dst
                $done = $true
                break
            } catch {
                if ($attempt -lt 5) { Start-Sleep -Milliseconds 500 }
            }
        }
        if (-not $done) { return $false }
    }
    return $true
}

# PyInstaller 가 dist 를 지우기 직전에 한 번 더 정리한다 (fetch/복사
# 과정에서 .old 가 새로 생겼을 수 있다). 여기서 막히면 몇 분짜리
# PyInstaller 실행 뒤 traceback 대신 바로 이유를 알려주고 멈춘다.
Clear-StaleOldEngineFiles (Get-Location).Path

$verified = $false
$selftestProc = $null
try {
    Write-Host "== 빌드 =="
    # 주의: unittest 는 절대 제외하지 말 것.
    #   googleapiclient -> httplib2 -> pyparsing -> pyparsing.testing 이 import 시점에
    #   unittest 를 끌어온다. 빼면 드라이브/로컬 동기화가 "No module named 'unittest'" 로 깨진다.
    Write-StageTime "준비(패키지/Stockfish/백업)"
    if ($Clean) {
        Write-Host "== -Clean: PyInstaller 캐시를 지우고 처음부터 분석 =="
        & $py -m PyInstaller --noconfirm --clean chess-brain.spec
    } else {
        # 캐시 재사용 (#217). spec/의존성이 바뀌면 PyInstaller 가 감지해
        # 해당 부분만 다시 분석한다.
        & $py -m PyInstaller --noconfirm chess-brain.spec
    }
    if ($LASTEXITCODE -ne 0) { throw "빌드 실패" }
    Write-StageTime "PyInstaller"

    # -- 빌드 후: 포터블 Stockfish 를 앱 폴더에 넣는다 ------------------------
    # PyInstaller 가 dist\chess-brain 을 통째로 지우므로 빌드 뒤에 복사해야 한다.
    # zip 에 같이 들어가서 새 사용자도 설정 없이 실수 분석을 바로 쓸 수 있다.
    $engineSrc = "engines\stockfish"
    if (Test-Path $engineSrc) {
        $marker = Get-ChildItem $engineSrc -Filter ".verified-*" -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $marker -or -not (Test-Path (Join-Path $engineSrc "Copying.txt"))) { throw "Stockfish 검증 기록/라이선스 없음 — 자동 가져오기 후에도 확인되지 않았습니다." }
        $engineDst = Join-Path $out "engines\stockfish"
        Copy-TreeFast $engineSrc $engineDst
        # 옛 파일이 동봉본에 다시 들어가면 다음 빌드 삭제가 또 막힌다.
        Get-ChildItem $engineDst -Recurse -Force -Filter "*.old-*" -File -ErrorAction SilentlyContinue |
            ForEach-Object {
                if ($_.Attributes -band [IO.FileAttributes]::ReadOnly) {
                    $_.Attributes = $_.Attributes -band (-bnot [IO.FileAttributes]::ReadOnly)
                }
                Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue
            }
        Write-Host "== 포터블 Stockfish 동봉 =="
    } else {
        throw "engines\stockfish 없음 — 자동 가져오기 후에도 확인되지 않았습니다."
    }

    # -- 빌드 후: 백업한 설정/DB 복원 (셀프테스트보다 먼저) -------------------
    Copy-Item "THIRD_PARTY_NOTICES.md" (Join-Path $out "THIRD_PARTY_NOTICES.md") -Force
    if (-not (& $restore)) {
        throw "설정/DB 복원 실패 — 백업이 여기 있습니다: $keep"
    }
    foreach ($sub in $saved) {
        if (-not (Test-Path (Join-Path $out $sub))) {
            throw "복원 확인 실패: $sub"
        }
    }
    if ($saved.Count -gt 0) {
        Write-Host "== 설정/DB 복원 완료 =="
    }

    $exe = "dist\chess-brain\chess-brain.exe"
    if (Test-Path $exe) {
        Write-Host "== 완료: $((Get-Item $exe).FullName) =="
        # 빌드본 자체 검증 (오프스크린 셀프테스트)
        Write-Host "== 셀프테스트 실행 =="
        $marker = Join-Path $env:TEMP "chess_brain_selftest_ok"
        Remove-Item $marker -ErrorAction SilentlyContinue
        # 셀프테스트는 임시 DB/설정으로 격리돼 있어(#221) 보통 몇 초면 끝난다.
        # 무한정 기다리지 않고 60초에서 끊는다.
        $selftestProc = Start-Process -FilePath $exe `
            -ArgumentList "--selftest" -PassThru
        if (-not $selftestProc.WaitForExit(60000)) {
            Stop-Process -Id $selftestProc.Id -Force -ErrorAction SilentlyContinue
            throw "셀프테스트 시간 초과 (60초) — 임시 데이터 기준이라 정상이면 몇 초 안에 끝나야 합니다"
        }
        $selftestProc.Refresh()
        $proc = $selftestProc
        $content = ""
        if (Test-Path $marker) {
            $content = (Get-Content $marker -Raw -ErrorAction SilentlyContinue)
        }
        # 마커 존재만이 아니라 drive=True 까지 확인한다.
        # 구글 라이브러리 번들이 깨지면 drive=False 로 찍히므로 빌드 단계에서 잡힌다.
        if (($proc.ExitCode -eq 0) -and ($content -match "drive=True")) {
            Write-Host "셀프테스트 통과 (drive=True)"
            Write-StageTime "동봉/복원/셀프테스트"
            Write-Host ("== 전체 빌드 시간: {0:N1}초 ==" -f $script:buildStopwatch.Elapsed.TotalSeconds)
        } else {
            throw "셀프테스트 실패: 마커='$($content.Trim())' (exit=$($proc.ExitCode))"
        }
    } else {
        throw "$exe 가 생성되지 않음"
    }
    $verified = $true
}
finally {
    # 빌드 실패든 셀프테스트 실패든 상관없이 마지막에 한 번 더 되돌린다.
    # 백업 폴더는 지우지 않는다. 사고 나면 여기서 꺼내 쓰면 된다.
    if (-not $verified) {
        # 빌드 중단(Ctrl+C)/실패 시에도 여기로 온다. 셀프테스트가 살아 있으면
        # 먼저 정리해야 복원 복사가 파일 잠금에 막히지 않는다 (#221).
        if ($selftestProc -and -not $selftestProc.HasExited) {
            Stop-Process -Id $selftestProc.Id -Force -ErrorAction SilentlyContinue
            $selftestProc.WaitForExit(5000) | Out-Null
        }
        if (Test-Path $out) {
            Copy-Item "THIRD_PARTY_NOTICES.md" (Join-Path $out "THIRD_PARTY_NOTICES.md") -Force -ErrorAction SilentlyContinue
        }
        if (& $restore) {
            if ($saved.Count -gt 0) {
                Write-Host "== 실패 — 백업에서 복구함: $keep =="
            }
        } elseif ($saved.Count -gt 0) {
            Write-Warning "설정/DB 복원 실패! 백업 폴더에서 직접 복사하세요: $keep"
        }
    }
    # 최근 5개 빌드 백업만 남긴다.
    Get-ChildItem $backupRoot -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending |
        Select-Object -Skip 5 |
        ForEach-Object { Remove-Item $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
}

Pop-Location
