<p align="center">
  <img src="https://raw.githubusercontent.com/spidychoipro/chess-brain/main/assets/chess-brain.svg" width="80" alt="chess-brain">
</p>

# chess-brain

![Python](https://img.shields.io/badge/Python-3.15.x-3776ab?logo=python&logoColor=white)
![Engine](https://img.shields.io/badge/engine-Stockfish%20(GPLv3)-orange)
![Release](https://img.shields.io/github/v/release/spidychoipro/chess-brain.svg)

**내 대국에서 반복되는 약점을 찾고, 오늘 할 훈련을 제안하는 개인 체스 코치 앱입니다.**

chess-brain은 단순히 실수를 나열하는 복기 도구가 아닙니다. 실제 대국을 분석해 자주 틀리는 패턴을 찾고, 그 패턴을 훈련 문제로 바꾸며, 이후 대국에서 실제로 개선됐는지 확인하는 것을 목표로 합니다.

분석은 로컬 Stockfish로 수행됩니다. 핵심 기능은 오프라인에서 동작하고, 사용량에 따라 비용이 발생하지 않습니다.

## 이런 분께 맞습니다

- 체스 실수를 반복하는데 무엇부터 고쳐야 할지 모르겠는 분
- 엔진 평가만 보는 복기가 아니라 훈련까지 이어지고 싶은 분
- 유료 분석 서비스 없이 내 컴퓨터에서만 분석하고 싶은 분
- Scholar's Mate, 걸린 기물, 퀸 실수처럼 결정적인 패턴을 줄이고 싶은 분

## 핵심 기능

- 메뉴: 오늘 / 탐색 / 내 대국 / 성장 / 설정
- PGN·chess.com 대국 가져오기 (일반 체스만 분석하고 변종 대국은 제외) 및 로컬 Stockfish 분석
- 결정적인 실수와 기회 대비 반복 약점 확인
- 오늘 세션·실수 복습과 커리큘럼/훈련 흐름
- what-if 탐색: 다른 수를 뒀다면 어땠는지 비교
- 성장 추세로 실제 대국 개선 여부 확인
- 오프라인 중심의 개인 학습 기록, 백업/복구
- 업데이트 확인과 설정 관리

## 앞으로의 방향

chess-brain은 개인 체스 코치로 발전 중입니다.

1. 실제 대국의 모든 선택을 기록합니다.
2. 기회 대비 반복 약점을 추정합니다.
3. 오늘 할 훈련을 처방합니다.
4. 다른 수를 뒀다면 어땠는지 탐색할 수 있게 합니다.
5. 이후 실제 대국에서 개선됐는지 확인합니다.

## 평생 0원 원칙

- 핵심 기능은 전부 로컬에서 실행됩니다.
- 사용량 기반 과금이 붙는 외부 API에 의존하지 않습니다.
- 외부 API는 선택 기능이며, 없어도 핵심 기능은 동작해야 합니다.
- 유료 LLM이나 종량제 분석 API를 핵심 경로에 넣지 않습니다.
- 테스트에서 `tests/test_no_paid_services.py`로 과금 서비스 흔적을 검사합니다. CI 워크플로 준비본은 `docs/ci-tests-workflow.yml`에 있으며, `.github/workflows/` 활성화는 아직 안 됐습니다(#141).

## 지원 플랫폼

chess-brain은 **Windows와 Linux만** 지원합니다.

- **Windows**: 현재 안정화 우선순위 1순위입니다. Windows 부분이 안정화된 뒤 Linux 지원을 본격화합니다.
- **Linux**: Arch 기반 배포판을 우선으로 합니다. 그 외 배포판은 추후 고려합니다. Linux 위에서 Wine으로 실행하는 것도 허용됩니다.
- **Mac (macOS)**: 지원하지 않으며, 지원 계획도 없습니다. Wine·CrossOver 등 호환 레이어를 통한 실행도 지원 대상이 아니며 앱이 차단합니다. 유일한 예외는, Wine 없이 macOS에서 Windows EXE를 직접 설치·실행할 수 있게 되는 경우입니다. 그때가 오면 지원을 재검토하겠습니다.

## 설치

### 실행 파일 (Windows)

[Releases](https://github.com/spidychoipro/chess-brain/releases)에서 zip을 받아 원하는 폴더에 풀고 `chess-brain.exe`를 실행하세요.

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

`fetch-stockfish.ps1`는 Stockfish를 내려받아 `engines\stockfish\` 아래에 배치합니다.

## 사용 흐름

1. PGN 파일이나 chess.com 대국을 가져옵니다. 변종 대국은 자동으로 제외됩니다.
2. 로컬 Stockfish로 대국을 분석합니다.
3. 오늘 화면에서 처방된 훈련을 합니다.
4. 탐색에서 다른 수를 뒀다면 어땠는지 비교합니다.
5. 성장 화면에서 다음 대국에서 개선됐는지 확인합니다.

## chess.com 대국 가져오기

봇 대국까지 포함해 전체 대국을 가져오는 방법은 두 가지입니다. 어느 쪽이든 비밀번호는 앱이 받거나 저장하지 않고, 평소 브라우저의 로그인 세션(쿠키)을 앱이 읽어가지 않습니다.

### 1. 앱 전용 브라우저 (기본)

앱 설정에서 "전체 대국 공식 다운로드로 가져오기"를 누르면 앱 전용 브라우저가 열립니다. 처음 한 번은 그 브라우저에서 Chess.com에 직접 로그인해야 하고, 이후에는 로그인 상태가 유지됩니다. 앱은 모두 탭에서 전체 총판수를 읽은 뒤 실시간(사람)·일일(사람)·봇(봇)·코치(봇, 출처 기록) 탭을 각각 페이지 단위로 다운로드해 탭 출처로 분류를 확정하고, 탭 합계가 전체 총판수와 맞을 때만 완료로 처리합니다.

### 2. 평소 브라우저 + 유저스크립트 (선택)

평소 쓰는 브라우저의 로그인 상태를 그대로 쓰고 싶다면 유저스크립트를 설치하세요.

1. 평소 브라우저에 [Tampermonkey](https://www.tampermonkey.net/)나 Violentmonkey를 설치합니다.
2. 아래 설치 링크를 그 브라우저에서 열면 유저스크립트 설치 창이 뜹니다.

   **설치 링크: https://raw.githubusercontent.com/spidychoipro/chess-brain/main/userscript/chess-brain-history-download.user.js**

3. 앱 설정에서 "평소 브라우저로 가져오기"를 누르면 평소 브라우저로 Game History 페이지가 열립니다.
4. 페이지 오른쪽 아래 "chess-brain 전체 다운로드" 버튼을 한 번 누르면 페이지마다 전체 선택·다운로드가 반복되고, 앱이 다운로드 폴더에서 파일을 가져가 사람/봇으로 분류합니다.

유저스크립트는 Chess.com Game History 페이지 안에서만 동작하고, 쿠키를 읽거나 밖으로 보내는 코드가 없습니다. 소스는 이 저장소의 `userscript/chess-brain-history-download.user.js`에서 확인할 수 있습니다.

## 개발

코드 수정 확인은 빌드를 기다리지 말고 개발 실행으로 바로 확인하세요. `dist\chess-brain`이 있으면 같은 데이터/설정을 공유합니다.

```powershell
.\run-dev.ps1
python -m unittest discover -s tests -v
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

릴리스 빌드(`build.ps1`)는 코드가 바뀌면 PyInstaller 분석을 다시 해서 수 분 걸립니다. 검증은 `run-dev.ps1`로 하고, 빌드는 릴리스할 때만 돌리는 게 빠릅니다.

UI 테스트(PySide6)는 로컬 환경에 Qt가 없으면 일부 테스트가 스킵되거나 실패할 수 있습니다.

## 문서

- `docs/learning-upgrade.md`: 학습 관련 메모
- `docs/phase0-product-principles.md`: 제품 원칙, 오프라인 기준, 메뉴 구조, Maia 결정 게이트
- `docs/maia-decision.md`: Maia 라이선스/배포 결정
- `docs/maia-experiment.md`: Maia findability 실험 상태 (현재 결론 보류, 보정 비활성)
- `docs/ci-tests-workflow.yml`: CI 워크플로 준비본 (아직 활성화 안 됨, #141)

## 의견·버그 제보

- 질문, 사용 후기, 가르치는 방식에 대한 제안: [GitHub Discussions](https://github.com/spidychoipro/chess-brain/discussions)
- 재현 가능한 버그: [GitHub Issues](https://github.com/spidychoipro/chess-brain/issues) (앱 버전, Windows/Linux 여부, 재현 순서를 적어주세요)

## 라이선스/엔진

Stockfish는 GPLv3 계열로 배포되며, 관련 고지와 소스 안내는 `THIRD_PARTY_NOTICES.md`와 배포물 내 `engines/stockfish/Copying.txt`를 따릅니다.
