<p align="center">
  <img src="https://raw.githubusercontent.com/spidychoipro/chess-brain/main/assets/chess-brain.svg" width="80" alt="chess-brain">
</p>

# chess-brain

![Python 3.15.x](https://img.shields.io/badge/Python-3.15.x-3776ab?logo=python&logoColor=white)
![tests](https://img.shields.io/badge/tests-pytest%2Funittest-brightgreen)
![engine Stockfish](https://img.shields.io/badge/engine-Stockfish%20(GPLv3)-orange)
![release](https://img.shields.io/github/v/release/spidychoipro/chess-brain.svg)

chess-brain은 체스 복기를 넘어, 내가 자주 틀리는 패턴을 찾고 오늘 할 훈련을 제안하는 것을 목표로 하는 데스크톱 앱이다. 분석 엔진은 로컬 Stockfish를 사용한다.

## 제품 목표

- 내가 반복하는 약점을 발견하고, 오늘 훈련을 처방하고, (앞으로) 실제 대국 개선을 확인하는 개인 코치에 가깝게 만드는 것.
- 핵심 경험은 오프라인/로컬에서 동작해야 한다.

## 평생 0원 원칙 (Phase 0)

- **핵심 기능은 전부 로컬 실행**이며, 사용량 기반 과금이 붙는 외부 API에 의존하지 않는다.
- **외부 API는 선택 기능**이다. 없어도 핵심 기능(로컬 PGN 분석, 학습 흐름 등)은 동작해야 한다.
- 허용되는 외부 통신은 예: GitHub 릴리스 확인, chess.com 공개 API(키 불필요, 공개 엔드포인트), 사용자가 직접 설정한 로컬/개인 저장소 연동(rclone, Google Drive API 등 “사용자 계정/설정 기반”) 범위로 제한하며, **유료 LLM·종량제 분석 API를 핵심 경로에 넣지 않는다.**
- CI/테스트에서 `tests/test_no_paid_services.py`로 과금/유료 서비스 흔적을 가드한다.

## 핵심 기능 (현재 기준)

- PGN 가져오기/분석(로컬 Stockfish)
- 실수 복습, 커리큘럼/훈련 탭(앱 내 흐름)
- 설정, 업데이트 확인 등

자세한 사용 방법은 기존 문서/릴리스 노트를 참고한다.

## 설치

### 실행 파일 (Windows)

[Releases](https://github.com/spidychoipro/chess-brain/releases)에서 zip을 받아 원하는 폴더에 풀고 `chess-brain.exe`를 실행한다.

### 소스에서 실행

```powershell
git clone https://github.com/spidychoipro/chess-brain.git
cd chess-brain
py -3.15 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\fetch-stockfish.ps1
python main.py
```

`fetch-stockfish.ps1`는 Stockfish를 내려받아 `engines\stockfish\` 아래에 배치한다(저장소 정책에 맞는 버전/라이선스 파일 포함).

## 개발

```powershell
python -m unittest discover -s tests -v
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

- UI 테스트(PySide6)는 로컬 환경에 Qt가 없으면 일부 테스트가 스킵/실패할 수 있다.

## 문서

- `docs/learning-upgrade.md`: 학습 관련 메모
- `docs/phase0-product-principles.md`: Phase 0 제품 원칙, 오프라인 기준, 메뉴 구조 결정, Maia 결정 게이트 (이 저장소에서 추가)

## 라이선스/엔진

Stockfish는 GPLv3 계열로 배포되며, 관련 고지/소스 안내는 저장소 및 배포물 내 파일을 따른다.