"""#217 빌드 속도: 캐시 재사용이 기본, 검증/셀프테스트는 그대로."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = (ROOT / "build.ps1").read_text(encoding="utf-8")
SPEC = (ROOT / "chess-brain.spec").read_text(encoding="utf-8")
RUN_DEV = (ROOT / "run-dev.ps1").read_text(encoding="utf-8")


class BuildSpeed217Test(unittest.TestCase):
    def test_clean_is_opt_in_not_default(self):
        self.assertIn("[switch]$Clean", BUILD)
        # --clean 은 -Clean 분기 안에서만 나온다.
        clean_lines = [ln for ln in BUILD.splitlines() if "--clean" in ln]
        self.assertEqual(len(clean_lines), 1)
        idx = BUILD.index("--clean")
        self.assertIn("if ($Clean)", BUILD[max(0, idx - 400):idx])
        # 기본 경로는 캐시 재사용으로 빌드한다.
        self.assertIn("PyInstaller --noconfirm chess-brain.spec", BUILD)

    def test_stage_timing_logged(self):
        self.assertIn("Write-StageTime", BUILD)
        self.assertIn("전체 빌드 시간", BUILD)

    def test_fast_copy_bounds_robocopy_retries(self):
        self.assertIn("robocopy", BUILD)
        self.assertIn("/MT:16", BUILD)
        self.assertIn("/R:2", BUILD)  # 기본 무한 재시도 방지
        self.assertIn("$LASTEXITCODE -ge 8", BUILD)

    def test_running_app_closed_before_backup_and_build(self):
        # 앱이 켜진 채 빌드하면 app.db 잠금(WinError 32)으로 실패하므로
        # 백업/PyInstaller 전에 닫아야 한다.
        self.assertIn("function Close-RunningApp", BUILD)
        call = BUILD.index("Close-RunningApp (Join-Path")
        self.assertLess(call, BUILD.index("설정/DB 백업"))
        self.assertLess(call, BUILD.index('Write-Host "== 빌드 =="'))

    def test_only_this_dist_exe_is_closed(self):
        # 이름만으로 죽이면 다른 폴더/설치본의 chess-brain 까지 종료된다.
        # 실행 파일 전체 경로가 이 저장소 dist 와 일치할 때만 대상이다.
        self.assertIn("$proc.Path -ieq $fullExe", BUILD)
        self.assertNotIn("Stop-Process -Name", BUILD)
        self.assertNotIn("taskkill", BUILD)

    def test_graceful_close_before_force(self):
        # 정상 종료를 먼저 시도하고, 남아 있을 때만 강제 종료한다.
        self.assertLess(BUILD.index("CloseMainWindow"),
                        BUILD.index("Stop-Process -Id $proc.Id -Force"))
        self.assertIn("열려 있는 chess-brain 앱을 닫습니다", BUILD)

    def test_upx_disabled(self):
        # UPX 는 빌드 시간과 백신 오탐만 늘린다. 꺼도 동작은 같다.
        self.assertNotIn("upx=True", SPEC)
        self.assertEqual(SPEC.count("upx=False"), 2)

    def test_run_dev_shares_dist_data_without_building(self):
        # 개발 실행은 빌드 없이 소스를 돌리고, 기존 빌드본 데이터를 공유한다.
        self.assertIn("CHESS_BRAIN_HOME", RUN_DEV)
        self.assertIn(r"dist\chess-brain", RUN_DEV)
        self.assertIn("main.py", RUN_DEV)
        self.assertNotIn("-m PyInstaller", RUN_DEV)

    def test_verification_and_selftest_kept(self):
        # 속도를 검증 생략으로 얻지 않는다.
        self.assertIn("--selftest", BUILD)
        self.assertIn("drive=True", BUILD)
        self.assertIn("Test-StockfishVerified", BUILD)
        self.assertIn("Test-BuildImports", BUILD)


if __name__ == "__main__":
    unittest.main()
