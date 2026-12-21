<p align="center">
  <img src="https://raw.githubusercontent.com/spidychoipro/chess-brain/main/assets/chess-brain.svg" width="80" alt="chess-brain">
</p>

<h1 align="center">chess-brain</h1>

<p align="center">
  <strong>내 대국에서 반복되는 약점을 찾고, 오늘 할 훈련을 제안하는 개인 체스 코치 앱</strong>
</p>

<p align="center">
  <a href="https://github.com/spidychoipro/chess-brain/releases"><img alt="Release" src="https://img.shields.io/github/v/release/spidychoipro/chess-brain.svg"></a>
  <img alt="Platform" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-blue">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.15.x-3776ab?logo=python&logoColor=white">
  <img alt="Engine" src="https://img.shields.io/badge/engine-Stockfish%20(GPLv3)-orange">
  <img alt="Cost" src="https://img.shields.io/badge/cost-%E2%82%A90%20forever-brightgreen">
</p>

<p align="center">
  <a href="#빠른-시작">빠른 시작</a> ·
  <a href="#핵심-흐름">핵심 흐름</a> ·
  <a href="#주요-기능">주요 기능</a> ·
  <a href="#chesscom-대국-가져오기">Chess.com 가져오기</a> ·
  <a href="#보안과-개인정보">보안과 개인정보</a> ·
  <a href="#자주-묻는-질문">자주 묻는 질문</a>
</p>

<!-- 스크린샷 자리: 실제 앱 화면을 docs/screenshots/home.png 등으로 추가한 뒤 아래 주석을 풀고 경로를 맞추세요.
<p align="center">
  <img src="docs/screenshots/home.png" width="860" alt="chess-brain 오늘 화면">
</p>
-->

chess-brain은 실수를 나열만 하는 복기 도구가 아닙니다. 실제 대국을 가져와 로컬 [Stockfish](https://stockfishchess.org/)로 분석하고, 자주 틀리는 패턴을 훈련 문제로 바꾸며, 이후 대국에서 실제로 개선됐는지 확인합니다. 초보자부터 고수까지 약점은 각자 다르다는 전제로, 자기 대국에서 드러난 패턴만 개인화합니다.

분석과 학습 기록은 내 컴퓨터에 남습니다. 핵심 기능은 오프라인에서 동작하고, 사용량에 따라 비용이 발생하지 않습니다.

## 빠른 시작

### Windows 실행 파일

1. [Releases](https://github.com/spidychoipro/chess-brain/releases)에서 최신 zip을 받습니다.
2. 원하는 폴더에 풉니다.
3. `chess-brain.exe`를 실행하고, 설정에서 Chess.com 아이디를 입력하거나 PGN 파일을 가져옵니다.

> 릴리스 zip에는 개인 데이터(`data`)와 설정(`config`)이 들어가지 않습니다. 업데이트할 때는 새 zip으로 실행 파일을 교체하되, 기존 `data`와 `config` 폴더는 지우지 마세요.

Stockfish는 따로 받을 필요가 없습니다. 번들 엔진이 없거나 해시 기록이 없는 구버전이면, 앱이 공식 릴리스의 최신 버전을 자동으로 받아 공식 페이지에 공개된 SHA-256 해시와 대조해 검증한 뒤 준비합니다. 최신 확인이 실패하면 검증된 고정 버전으로 물러납니다. 기록된 해시와 실제 파일이 다르면 변조 의심으로 보고 자동 교체하지 않고 실행을 막습니다.

### 소스에서 실행 (Windows)

```powershell
git clone https://github.com/spidychoipro/chess-brain.git
cd chess-brain
py -3.15 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

개발 중 코드 수정 확인은 빌드를 기다리지 말고 개발 실행으로 바로 확인하세요. `dist\chess-brain`이 있으면 같은 데이터/설정을 공유하고, 터미널에서 `Ctrl+C`를 누르면 앱이 안전하게 종료됩니다.

```powershell
.\run-dev.ps1
```

## 이런 분께 맞습니다

- 체스 실수를 반복하는데 무엇부터 고쳐야 할지 모르겠는 분
- 엔진 평가만 보는 복기가 아니라 훈련까지 이어지고 싶은 분
- 유료 분석 서비스 없이 내 컴퓨터에서만 분석하고 싶은 분
- 걸린 기물, 퀸 실수, Scholar's Mate처럼 결정적인 패턴을 줄이고 싶은 분
- Chess.com 사람·봇·코치 대국을 한곳에 모아 보고 싶은 분

## 핵심 흐름

<p align="center">
  <strong>대국 가져오기 → 분류(사람 · 봇 · 코치) → Stockfish 분석 → 실수 카드 정리</strong><br>
  <strong>→ 오늘 훈련 · 복습 → 실제 대국 → 성장 추세로 개선 확인 ↺</strong>
</p>

1. PGN 파일이나 Chess.com 대국을 가져옵니다. 일반 체스만 분석하고 변종 대국은 제외합니다.
2. 대국 출처로 사람·봇·코치를 분류합니다. 근거가 없으면 억지로 단정하지 않고 모름으로 남깁니다.
3. 로컬 Stockfish가 실수를 찾고, 놓친 실수는 뒤에서 감사 분석으로 한 번 더 확인합니다.
4. 실수 표에서는 정답을 기본으로 가립니다. 훈련 전에 답을 봐 버리지 않도록, 선택한 행만 "정답 보기"로 공개합니다.
5. 카드 정리로 중복·이미 진 국면·너무 뻔한 수 같은 불필요한 카드를 걸러 냅니다. 삭제가 아니라 제외라 되돌릴 수 있습니다.
6. 오늘 훈련과 복습을 합니다. 훈련은 상대 위협 찾기 → 안전한 후보 고르기 → 원인 찍기 → 엔진 최선수 비교 순서이며, 최선수가 아니어도 안전 등급이면 통과합니다. 성장 화면에서는 훈련 정답률이 아니라 이후 실제 대국의 기회 대비 패턴 오류율로 개선을 확인합니다.

## 주요 기능

| 기능 | 설명 |
| --- | --- |
| 메뉴 | 오늘 / 탐색 / 내 대국 / 성장 / 설정 |
| 대국 가져오기 | PGN·ZIP 파일, Chess.com 공식 전체 다운로드, 평소 브라우저 + 유저스크립트 |
| 분류 | 실시간·일일은 사람, 봇 탭은 봇, 코치 탭은 코치로 따로 셉니다. 탭 합계가 전체 총판수와 맞을 때만 전체 확보 완료로 처리합니다 |
| 자동 동기화 | 전부 가져와 분류까지 끝난 상태에서는 브라우저를 다시 열지 않습니다. 새 사람 대국이 공개 아카이브로 먼저 들어와 개수가 어긋나면 총판수부터 확인해 탭별 첫 구간에서 새 대국만 확인합니다. 봇 대국만 새로 뒀다면 수동 공식 전체 다운로드로 확인하세요(언제든 강제 재실행 가능). |
| 중복 정리 | 중복 대국 행과 해시가 완전히 같은 중복 다운로드 파일을 정리합니다. 대표 파일 하나는 남기고, 정리 전 DB 백업을 만듭니다 |
| 분석 | 이미 분석한 대국은 다시 분석하지 않습니다. 엔진 워커 수와 우선순위를 제한해 분석 중에도 컴퓨터를 쓸 수 있게 하고, 엔진 시작에 실패하면 안전하게 중단해 안내합니다 |
| 훈련 | 오늘 세션, 실수 복습, 기보 연습, 커리큘럼 흐름 |
| 탐색 | 다른 수를 뒀다면 어땠는지 what-if로 비교 |
| 성장 | 반복 약점과 성장 추세로 실제 대국 개선 여부 확인 |
| 백업/복구 | 개인 학습 기록을 로컬에 보관하고 백업 |

## 사용법

1. 설정에서 Chess.com 아이디를 입력하거나, PGN 파일을 가져옵니다.
2. 처음 한 번은 공식 전체 다운로드로 첫 대국부터 마지막 대국까지 가져옵니다.
3. 헤더에서 확보 수와 사람·봇·코치·모름 분류를 확인합니다. 모름이 남으면 중복 대국 정리를 먼저 실행해 보세요.
4. 내 대국 화면에서 분석을 실행합니다. 대국 수에 따라 시간이 걸리며, 진행률은 화면에 표시됩니다.
5. 분석이 끝나면 카드 정리를 눌러 불필요한 카드를 걸러 냅니다.
6. 오늘 화면에서 훈련을 시작합니다. 실수 표의 정답은 가려져 있으니, 먼저 스스로 생각한 뒤 필요할 때만 공개하세요.
7. 며칠 뒤 새 대국을 두고 다시 열면, 자동 동기화가 새 대국만 가져와 분석 대상에 넣습니다.

## Chess.com 대국 가져오기

봇·코치 대국까지 포함해 전체 대국을 가져오는 방법은 두 가지입니다. 어느 쪽이든 비밀번호는 앱이 받거나 저장하지 않고, 평소 브라우저의 로그인 세션(쿠키)을 앱이 읽어가지 않습니다.

### 1. 앱 전용 브라우저 (기본)

앱 설정에서 공식 전체 다운로드를 누르면 앱 전용 브라우저가 열립니다. 처음 한 번은 그 브라우저에서 Chess.com에 직접 로그인해야 하고, 이후에는 로그인 상태가 유지됩니다.

앱은 모두 탭에서 전체 총판수를 읽은 뒤 실시간(사람)·일일(사람)·봇(봇)·코치(코치) 탭을 각각 페이지 단위로 다운로드해 탭 출처로 분류를 확정합니다. 빈 탭은 실패가 아니라 0판으로 처리하고, 탭 합계가 전체 총판수와 맞을 때만 완료로 처리합니다.

브라우저 선택은 저장한 선택, 시스템 기본 브라우저, 최근 사용 브라우저 순으로 정합니다. 최근 사용 판단은 실행 중인 프로세스 이름과 프로필 폴더 수정 시각만 봅니다. 방문 기록, 쿠키, 프로필 안 파일은 읽지 않습니다. Firefox 계열(Zen 등)은 자동화에 쓸 수 없어, 그 경우 아래 평소 브라우저 방식을 안내합니다.

### 2. 평소 브라우저 + 유저스크립트 (선택)

평소 쓰는 브라우저의 로그인 상태를 그대로 쓰고 싶다면 유저스크립트를 설치하세요.

1. 평소 브라우저에 [Tampermonkey](https://www.tampermonkey.net/)나 Violentmonkey를 설치합니다.
2. 아래 설치 링크를 그 브라우저에서 열면 유저스크립트 설치 창이 뜹니다.

   **설치 링크: https://raw.githubusercontent.com/spidychoipro/chess-brain/main/userscript/chess-brain-history-download.user.js**

3. 앱 설정에서 "평소 브라우저로 가져오기"를 누르면 평소 브라우저로 Game History 페이지가 열립니다.
4. 페이지의 "chess-brain 전체 다운로드" 버튼을 한 번 누르면 페이지마다 전체 선택·다운로드가 반복되고, 앱이 다운로드 폴더에서 새 파일을 가져가 분류합니다.

유저스크립트는 Chess.com Game History 페이지 안에서만 동작하고, 쿠키를 읽거나 밖으로 보내는 코드가 없습니다. 소스는 이 저장소의 `userscript/chess-brain-history-download.user.js`에서 확인할 수 있습니다.

> Chess.com 자동화에는 서비스 약관 해석에 따른 위험이 완전히 0이라고 보장할 수 없습니다. 앱은 공식 다운로드 기능을 사용하고, 쿠키 추출·헤더 위장·비밀번호 수집은 하지 않습니다.

## 보안과 개인정보

- **로컬 중심**: 대국, 분석 결과, 학습 기록은 내 컴퓨터의 `data` 폴더에 저장됩니다. 핵심 분석은 로컬 Stockfish로 수행됩니다.
- **비밀번호 없음**: 앱은 Chess.com 비밀번호를 받지 않습니다. 로그인은 사용자가 브라우저에서 직접 합니다.
- **세션 보호**: 앱 전용 브라우저의 로그인 쿠키는 그 프로필 안에만 남습니다. `data` 폴더를 통째로 공유하면 로그인 세션까지 나갈 수 있으니 공유하지 마세요.
- **브라우저 제어 제한**: 앱 전용 브라우저 제어 포트는 루프백에만 열고, 로그인 대기 상태는 15분 뒤 자동 종료됩니다.
- **엔진 검증**: 번들 Stockfish는 고정 해시로 검증합니다. 다운로드 폴더 등에 있는 검증되지 않은 실행 파일을 자동으로 실행하지 않습니다.
- **악성 파일 방어**: 가져온 PGN/ZIP의 크기 상한을 두고, 악성 PGN이 기존 대국을 지우지 못하게 막습니다.
- **공유 주의**: 진단 파일이나 스크린샷을 공개 게시판에 올릴 때는 아이디, 파일 경로, 로그인 화면이 보이지 않는지 먼저 확인하세요.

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

## 자주 묻는 질문

<details>
<summary><strong>비용이 드나요?</strong></summary>

아니요. 핵심 분석은 로컬 Stockfish로 수행되고, 사용량 기반 과금이 붙는 외부 API에 의존하지 않습니다.

</details>

<details>
<summary><strong>Chess.com 비밀번호를 입력해야 하나요?</strong></summary>

앱에는 입력하지 않습니다. 앱 전용 브라우저나 평소 브라우저에서 사용자가 직접 로그인하고, 앱은 비밀번호와 평소 브라우저 쿠키를 받지 않습니다.

</details>

<details>
<summary><strong>앱을 다시 열면 전체 대국을 또 받나요?</strong></summary>

아니요. 전부 가져와 분류까지 끝난 상태에서는 브라우저를 다시 열지 않습니다. 새 사람 대국이 들어와 개수가 어긋나면 총판수부터 확인해 새 대국만 확인합니다. 봇 대국만 새로 뒀다면 수동 공식 전체 다운로드를 눌러주세요.

</details>

<details>
<summary><strong>이미 분석한 대국을 다시 분석하나요?</strong></summary>

아니요. 이미 분석한 대국은 다시 분석하지 않고, 새 대국만 분석 대상에 들어갑니다.

</details>

<details>
<summary><strong>Mac에서 쓸 수 있나요?</strong></summary>

아니요. Windows와 Linux만 지원하며, Mac은 Wine·CrossOver를 포함해 지원하지 않습니다. 자세한 이유는 [지원 플랫폼](#지원-플랫폼)을 보세요.

</details>

## 개발

```powershell
.\run-dev.ps1
python -m unittest discover -s tests -v
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

릴리스 빌드(`build.ps1`)는 코드가 바뀌면 PyInstaller 분석을 다시 해서 수 분 걸립니다. 검증은 `run-dev.ps1`로 하고, 빌드는 릴리스할 때만 돌리는 게 빠릅니다. 빌드 중 앱이 열려 있으면 빌드 스크립트가 이 저장소의 앱만 닫고 진행합니다.

릴리스 zip을 만들 때는 `data`와 `config`가 들어가지 않았는지 한 번 확인하세요. UI 테스트(PySide6)는 로컬 환경에 Qt가 없으면 일부 테스트가 스킵되거나 실패할 수 있습니다.

## 문서

- `docs/learning-upgrade.md`: 학습 관련 메모
- `docs/phase0-product-principles.md`: 제품 원칙, 오프라인 기준, 메뉴 구조, Maia 결정 게이트
- `docs/maia-decision.md`: Maia 라이선스/배포 결정
- `docs/maia-experiment.md`: Maia findability 실험 상태 (현재 결론 보류, 보정 비활성)
- `docs/ci-tests-workflow.yml`: CI 워크플로 준비본 (아직 활성화 안 됨, #141)

## 의견·버그 제보

- 질문, 사용 후기, 가르치는 방식에 대한 제안: [GitHub Discussions](https://github.com/spidychoipro/chess-brain/discussions)
- 재현 가능한 버그: [GitHub Issues](https://github.com/spidychoipro/chess-brain/issues)

버그를 제보할 때는 앱 버전, Windows/Linux 여부, 재현 순서, 화면에 뜬 오류 문구를 적어 주세요. 개인 대국 파일, 로그인 정보, `data` 폴더 전체는 올리지 마세요.

## 라이선스/엔진

Stockfish는 GPLv3 계열로 배포되며, 관련 고지와 소스 안내는 `THIRD_PARTY_NOTICES.md`와 배포물 내 `engines/stockfish/Copying.txt`를 따릅니다.
