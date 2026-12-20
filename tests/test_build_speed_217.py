"""#217 빌드 속도: 캐시 재사용이 기본, 검증/셀프테스트는 그대로."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = (ROOT / "build.ps1").read_text(encoding="utf-8")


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

    def test_verification_and_selftest_kept(self):
        # 속도를 검증 생략으로 얻지 않는다.
        self.assertIn("--selftest", BUILD)
        self.assertIn("drive=True", BUILD)
        self.assertIn("Test-StockfishVerified", BUILD)
        self.assertIn("Test-BuildImports", BUILD)


if __name__ == "__main__":
    unittest.main()
