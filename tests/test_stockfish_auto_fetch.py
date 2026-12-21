import hashlib
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from core import engine


class StockfishAutoFetchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / "engines" / "stockfish"
        self.folder.mkdir(parents=True)
        self.exe = self.folder / engine.PINNED_BUNDLED_EXE
        self.exe.write_bytes(b"old-stub")
        # 구버전 빈 마커 (해시 기록 없음)
        self.marker = self.folder / (
            f".verified-{engine.PINNED_BUNDLED_TAG}-"
            f"{engine.PINNED_BUNDLED_ZIP_SHA256}")
        self.marker.write_text("", encoding="ascii")
        engine._ensure_failed_at.clear()
        engine._ensure_failure_message.clear()
        engine._verified_bundled_cache.clear()

    def tearDown(self):
        self.temp.cleanup()

    def _fake_zip(self, exe_bytes=b"new-engine"):
        zip_path = self.root / "latest.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr(f"stockfish/{engine.PINNED_BUNDLED_EXE}", exe_bytes)
            zf.writestr("stockfish/Copying.txt", "GPL")
        return zip_path, hashlib.sha256(zip_path.read_bytes()).hexdigest()

    def _fake_fetch(self, zip_path, zip_hash, tag="sf_99"):
        def fake_fetch(dest):
            Path(dest).write_bytes(zip_path.read_bytes())
            return tag, zip_hash
        return fake_fetch

    def test_empty_marker_auto_fetches_latest_and_verifies(self):
        zip_path, zip_hash = self._fake_zip()
        with patch.object(engine, "_fetch_bundled_zip",
                          self._fake_fetch(zip_path, zip_hash)):
            self.assertIsNone(engine.ensure_bundled_engine(str(self.exe)))
        self.assertEqual(self.exe.read_bytes(), b"new-engine")
        self.assertIsNone(engine.verify_bundled_engine(str(self.exe)))
        markers = [p.name for p in self.folder.iterdir()
                   if p.name.startswith(".verified-")]
        self.assertEqual(markers, [f".verified-sf_99-{zip_hash}"])

    def test_resolve_empty_config_auto_fetches_bundled(self):
        zip_path, zip_hash = self._fake_zip()
        with patch.object(engine, "_fetch_bundled_zip",
                          self._fake_fetch(zip_path, zip_hash)), \
                patch.object(engine, "find_stockfish", return_value=None), \
                patch("core.utils.project_root", return_value=self.root):
            self.assertEqual(engine.resolve_engine_path(""), str(self.exe))

    def test_hash_mismatch_does_not_auto_fetch(self):
        self.marker.write_text("exe_sha256=" + "0" * 64, encoding="ascii")
        with patch.object(engine, "_fetch_bundled_zip") as fetch:
            self.assertIsNotNone(engine.ensure_bundled_engine(str(self.exe)))
            fetch.assert_not_called()
        self.assertEqual(self.exe.read_bytes(), b"old-stub")

    def test_parse_expanded_assets_digest(self):
        digest = "a" * 64
        other = "b" * 64
        html = (
            '<li class="Box-row"><a href="/official-stockfish/Stockfish/'
            'releases/download/sf_99/stockfish-ubuntu.zip">ubuntu</a>'
            f'<span>sha256:{other}</span></li>'
            '<li class="Box-row"><a href="/official-stockfish/Stockfish/'
            'releases/download/sf_99/'
            'stockfish-windows-x86-64-universal.zip">windows</a>'
            f'<span>sha256:{digest}</span></li>')
        self.assertEqual(
            engine._parse_expanded_assets_digest(
                html, "stockfish-windows-x86-64-universal.zip"),
            digest)
        self.assertIsNone(engine._parse_expanded_assets_digest(
            html, "stockfish-missing.zip"))

    def test_latest_resolution_avoids_github_api(self):
        # api.github.com 무인증 호출은 rate limit 403에 걸린다(실측).
        # latest 리다이렉트 + expanded_assets 페이지로 태그/해시를 얻는다.
        digest = "c" * 64
        seen = []

        class FakeResponse:
            def __init__(self, url, body=b""):
                self._url = url
                self._body = body

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def geturl(self):
                return self._url

            def read(self, _size=-1):
                return self._body

        def fake_urlopen(req, timeout=None):
            seen.append(req.full_url)
            if req.full_url.endswith("/releases/latest"):
                return FakeResponse(
                    "https://github.com/official-stockfish/Stockfish/"
                    "releases/tag/sf_99")
            body = (
                '<li><a>stockfish-windows-x86-64-universal.zip</a>'
                f'<span>sha256:{digest}</span></li>').encode()
            return FakeResponse(req.full_url, body)

        with patch("core.engine.urllib.request.urlopen", fake_urlopen):
            tag, found = engine._resolve_latest_release()
        self.assertEqual((tag, found), ("sf_99", digest))
        self.assertTrue(all("api.github.com" not in url for url in seen))
        self.assertIn("/releases/expanded_assets/sf_99", seen[1])

    def test_fetch_falls_back_to_pinned_when_latest_fails(self):
        seen = {}

        def fake_download(dest, url):
            seen["url"] = url
            Path(dest).write_bytes(b"pinned")

        with patch.object(engine, "_resolve_latest_release",
                          side_effect=OSError("boom")), \
                patch.object(engine, "_download_zip_to", fake_download):
            tag, digest = engine._fetch_bundled_zip(
                str(self.root / "out.zip"))
        self.assertEqual(tag, engine.PINNED_BUNDLED_TAG)
        self.assertEqual(digest, engine.PINNED_BUNDLED_ZIP_SHA256)
        self.assertIn(f"/download/{engine.PINNED_BUNDLED_TAG}/", seen["url"])

    def test_failure_reason_survives_retry_cooldown(self):
        # 경로 확인에서 실패한 뒤 분석 시작에서 다시 부르면 쿨다운에
        # 걸리는데, 이때도 첫 실패의 원본 오류가 보여야 한다.
        def failing_fetch(_dest):
            raise OSError("HTTP Error 403: rate limit exceeded")

        with patch.object(engine, "_fetch_bundled_zip", failing_fetch):
            first = engine.ensure_bundled_engine(str(self.exe))
            second = engine.ensure_bundled_engine(str(self.exe))
        self.assertIn("403", first)
        self.assertEqual(second, first)

    def test_bad_zip_checksum_blocks_install(self):
        zip_path, _ = self._fake_zip()
        # 공식 해시와 다른 zip이면 고정 버전 재시도까지 실패해 차단된다.
        with patch.object(engine, "_fetch_bundled_zip",
                          self._fake_fetch(zip_path, "0" * 64)), \
                patch.object(engine, "_download_pinned_zip_to",
                             lambda dest: Path(dest).write_bytes(
                                 zip_path.read_bytes())):
            problem = engine.ensure_bundled_engine(str(self.exe))
        self.assertIsNotNone(problem)
        self.assertEqual(self.exe.read_bytes(), b"old-stub")

    def test_locked_running_exe_is_renamed_aside_and_replaced(self):
        # Windows에서는 실행 중인 exe를 덮어쓸 수 없어 Errno 13이
        # 나지만 이름 바꾸기는 된다. 직접 교체가 막히는 상황을
        # 흉내 내도 옆으로 옮긴 뒤 새 엔진이 제자리에 들어가야 한다.
        zip_path, zip_hash = self._fake_zip()
        real_replace = os.replace
        attempts = {"exe": 0}

        def locked_replace(src, dest):
            if str(dest) == str(self.exe):
                attempts["exe"] += 1
                if attempts["exe"] <= 2:
                    raise PermissionError(
                        13, "Permission denied", str(dest))
            return real_replace(src, dest)

        with patch.object(engine, "_fetch_bundled_zip",
                          self._fake_fetch(zip_path, zip_hash)), \
                patch("core.engine.os.replace", locked_replace):
            self.assertIsNone(engine.ensure_bundled_engine(str(self.exe)))
        self.assertEqual(self.exe.read_bytes(), b"new-engine")
        self.assertIsNone(engine.verify_bundled_engine(str(self.exe)))
        leftovers = [p.name for p in self.folder.iterdir()
                     if ".old-" in p.name or p.name.startswith(".install-")]
        self.assertEqual(leftovers, [])

    def test_stale_old_backup_cleaned_on_install(self):
        stale = self.folder / (engine.PINNED_BUNDLED_EXE + ".old-1-2")
        stale.write_bytes(b"stale")
        zip_path, zip_hash = self._fake_zip()
        with patch.object(engine, "_fetch_bundled_zip",
                          self._fake_fetch(zip_path, zip_hash)):
            self.assertIsNone(engine.ensure_bundled_engine(str(self.exe)))
        self.assertFalse(stale.exists())

    def test_permission_error_message_guides_to_close_engine(self):
        zip_path, zip_hash = self._fake_zip()
        with patch.object(engine, "_fetch_bundled_zip",
                          self._fake_fetch(zip_path, zip_hash)), \
                patch.object(engine, "_install_bundled_zip",
                             side_effect=PermissionError(
                                 13, "Permission denied", str(self.exe))):
            problem = engine.ensure_bundled_engine(str(self.exe))
        self.assertIn("닫고", problem)
        self.assertIn("Permission denied", problem)
        self.assertNotIn("인터넷", problem)


if __name__ == "__main__":
    unittest.main()
