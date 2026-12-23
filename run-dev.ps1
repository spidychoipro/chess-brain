# chess-brain 개발용 빠른 실행 (#217)
#
# 코드 수정 확인은 빌드(PyInstaller, 코드 변경 시 수 분)를 기다리지 말고
# 소스를 바로 실행해서 한다. 릴리스 빌드는 .\build.ps1 이 따로 담당하고,
# 이 스크립트는 산출물을 만들지 않으므로 릴리스에 영향이 없다.
#
# 데이터는 기존 빌드본과 같은 곳을 쓴다: dist\chess-brain 이 있으면
# CHESS_BRAIN_HOME 을 그 폴더로 잡아 같은 data\config\engines 를 공유한다.
# 그래서 개발 실행에서 가져온 대국/설정이 빌드본에도 그대로 보인다.
# dist 가 없으면 저장소 루트의 data\config 를 쓴다(소스 실행 기본값).
param(
    # main.py 에 그대로 넘길 인자 (예: .\run-dev.ps1 --selftest)
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$AppArgs
)
$ErrorActionPreference = "Stop"
$OutputEncoding = [Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# build.ps1 과 같은 Python 을 쓴다. 패키지가 설치된 인터프리터여야 한다.
$py = "C:\Users\swpar\AppData\Local\Programs\Python\Python315\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

Push-Location (Split-Path -Parent $MyInvocation.MyCommand.Path)
try {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    # import로 확인하면 PySide6를 두 번 로딩해 시작이 그만큼 늦어진다.
    # find_spec은 모듈을 실행하지 않고 존재만 확인한다.
    & $py -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('chess') and importlib.util.find_spec('PySide6') else 1)" 2>$null
    $importsOk = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $prev
    if (-not $importsOk) {
        throw "필요한 패키지가 없습니다. 한 번만 설치하세요: $py -m pip install -r requirements.txt"
    }

    $distHome = Join-Path (Get-Location).Path "dist\chess-brain"
    if (Test-Path $distHome) {
        $env:CHESS_BRAIN_HOME = $distHome
        try { $Host.UI.RawUI.WindowTitle = "chess-brain" } catch {}
        Write-Host "== 개발 실행 (데이터: dist\chess-brain 공유) =="
    } else {
        Write-Host "== 개발 실행 (데이터: 저장소 루트) =="
    }
    Write-Host "   빌드 없이 소스를 바로 실행합니다. 릴리스 빌드는 .\build.ps1 입니다."

    if ($AppArgs) {
        & $py main.py @AppArgs
    } else {
        & $py main.py
    }
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
