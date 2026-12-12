"""Exercise the PowerShell reading entry point without a registry or a real Chrome profile."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "chrome-control/scripts"
URL = "https://example.test/article?a=1&b=2#one"
DOC = "document-41"
OPEN = {"ok": True, "data": {"tabId": 41, "requestedUrl": URL, "siteShared": True, "reused": True}}
TEMP = {"ok": True, "data": {**OPEN["data"], "reused": False, "closeToken": "test-ownership"}}
CLOSED = {"ok": True, "data": {"tabId": 41, "closed": True}}
SNAP = "snapshot-41"
STUB = r"""
$ErrorActionPreference = 'Stop'
$log = Join-Path $PSScriptRoot 'calls.jsonl'
$index = [IO.File]::ReadAllLines($log).Length
$call = ConvertTo-Json -Compress -InputObject ([string[]]$args)
[IO.File]::AppendAllText($log, $call + [Environment]::NewLine)
$reply = [IO.File]::ReadAllText((Join-Path $PSScriptRoot ("reply-{0}.json" -f $index)))
Write-Output $reply
if (-not ($reply | ConvertFrom-Json).ok) { exit 1 }
exit 0
"""


def chunk(text, offset, total, next_offset, **changed):
    data = dict(url=URL, documentId=DOC, snapshotId=SNAP, title="标题", source="article", text=text,
                offset=offset, total=total, nextOffset=next_offset)
    if offset == 0:
        data["matched"] = True
    return {"ok": True, "data": {**data, **changed}}


class ReadUrlTest(unittest.TestCase):
    def test_install_guide_finds_the_bundled_extension_in_a_custom_location(self):
        with tempfile.TemporaryDirectory() as temp:
            skill = Path(temp) / "自选位置 有空格" / "chrome-control"
            shutil.copytree(SCRIPTS.parent, skill)
            for shell in ("powershell.exe", "pwsh.exe"):
                with self.subTest(shell=shell):
                    reply = subprocess.run([shell, "-NoProfile", "-File", skill / "scripts/chrome.ps1", "guide"],
                                           capture_output=True, check=True, timeout=8)
                    guide = json.loads(reply.stdout)["data"]
                    self.assertTrue(guide["bundled"])
                    self.assertEqual(Path(guide["extensionDir"]), skill / "extension")
                    self.assertTrue((Path(guide["extensionDir"]) / "manifest.json").is_file())
                    self.assertEqual(guide["extensionsPage"], "chrome://extensions")
                    self.assertEqual(Path(guide["setupScript"]), skill / "scripts/setup.ps1")
                    self.assertEqual(Path(guide["statusScript"]), skill / "scripts/chrome.ps1")
                    self.assertTrue(any(guide["extensionDir"] in step and "加载已解压" in step for step in guide["steps"]))

    def test_install_guide_detects_a_skill_copied_without_its_extension(self):
        with tempfile.TemporaryDirectory() as temp:
            scripts = Path(temp) / "scripts"
            scripts.mkdir()
            entry = scripts / "chrome.ps1"
            shutil.copyfile(SCRIPTS / "chrome.ps1", entry)
            reply = subprocess.run(["powershell.exe", "-NoProfile", "-File", entry, "guide"],
                                   capture_output=True, check=True, timeout=8)
            guide = json.loads(reply.stdout)["data"]
            self.assertFalse(guide["bundled"])
            self.assertIn("整个 chrome-control", guide["steps"][0])

    def run_reader(self, replies, arguments=(URL,), shell="powershell.exe"):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            shutil.copyfile(SCRIPTS / "read-url.ps1", path / "read-url.ps1")
            (path / "chrome.ps1").write_text(STUB, encoding="ascii")
            log = path / "calls.jsonl"
            log.touch()
            for i, reply in enumerate(replies):
                (path / f"reply-{i}.json").write_text(json.dumps(reply), encoding="utf-8")
            result = subprocess.run([shell, "-NoProfile", "-File", path / "read-url.ps1", *arguments],
                                    capture_output=True, timeout=20)
            self.assertTrue(result.stdout, result.stderr.decode(errors="replace"))
            reply = json.loads(result.stdout)
            self.assertEqual(result.returncode == 0, reply["ok"], reply)
            return reply, [json.loads(line) for line in log.read_text(encoding="utf-8-sig").splitlines()]

    def test_background_open_wait_and_pinned_pages_in_one_call(self):
        for shell in ["powershell.exe", "pwsh.exe"]:
            with self.subTest(shell=shell):
                prefix = "正" * 12000
                replies = [TEMP, chunk(prefix, 0, 12002, 12000), chunk("末段", 12000, 12002, None), CLOSED]
                result, calls = self.run_reader(replies, shell=shell)
                self.assertEqual(calls, [["open", URL, "--temporary"], ["read-start", "41"],
                                         ["read", "41", "12000", DOC, SNAP], ["close", "41", "--token", "test-ownership"]])
                self.assertTrue(result["cleanup"]["closed"])
                self.assertEqual(result["data"]["text"], prefix + "末段")
                self.assertEqual(result["data"]["url"], URL)
                self.assertEqual(result["data"]["tabId"], 41)
                self.assertIsNone(result["data"]["nextOffset"])

    def test_denials_keep_their_stage_and_stop(self):
        for replies, error, stage, tab in [
            ([{"ok": False, "error": "REGISTRY_ACCESS_DENIED"}], "REGISTRY_ACCESS_DENIED", "open", None),
            ([{"ok": True, "data": {"tabId": 41, "siteShared": False}}], "SITE_NOT_SHARED", "open", 41),
            ([OPEN, {"ok": False, "error": "WAIT_TIMEOUT"}], "WAIT_TIMEOUT", "wait", 41),
            ([OPEN, {"ok": False, "error": "CONTENT_NOT_READY", "detail": URL}], "CONTENT_NOT_READY", "wait", 41),
            ([OPEN, chunk("首", 0, 2, 1), {"ok": False, "error": "SITE_NOT_SHARED"}], "SITE_NOT_SHARED", "read", 41),
            ([OPEN, chunk("", 0, 0, None)], "NO_PAGE_TEXT", "read", 41),
        ]:
            with self.subTest(error=error, stage=stage):
                result, calls = self.run_reader(replies)
                self.assertEqual((result["error"], result["stage"], result.get("tabId")), (error, stage, tab))
                self.assertEqual(len(calls), len(replies))
                if error == "CONTENT_NOT_READY":
                    self.assertEqual(result["detail"], URL)

    def test_waits_for_expected_text_in_the_same_background_read(self):
        value = "下半段的特定文字"
        result, calls = self.run_reader([OPEN, chunk(value, 0, len(value), None, snapshotId=None)],
                                        arguments=(URL, "-WaitText", value))
        self.assertEqual(result["data"]["text"], value)
        self.assertEqual(calls, [["open", URL, "--temporary"], ["read-start", "41", value]])
        self.assertEqual(result["cleanup"]["reason"], "REUSED_TAB")
        self.assertNotIn("snapshotId", result["data"])

    def test_keep_open_and_long_wait_use_one_tab(self):
        for shell in ["powershell.exe", "pwsh.exe"]:
            with self.subTest(shell=shell):
                result, calls = self.run_reader(
                    [TEMP, {"ok": False, "error": "EXPECTED_TEXT_MISSING"}, chunk("就绪", 0, 2, None)],
                    arguments=(URL, "-WaitText", "就绪", "-KeepOpen", "-TimeoutMs", "30000"), shell=shell)
                self.assertEqual(calls, [["open", URL]] + [["read-start", "41", "就绪", "--timeout-ms", "10000"]] * 2)
                self.assertEqual(result["data"]["text"], "就绪")
                self.assertEqual(result["cleanup"]["reason"], "KEEP_OPEN")

    def test_temporary_cleanup_preserves_errors_and_successes(self):
        lost = {"ok": False, "error": "TAB_NOT_OWNED"}
        for body, close, error in [
            ([{"ok": False, "error": "WAIT_TIMEOUT"}], CLOSED, "WAIT_TIMEOUT"),
            ([chunk("首", 0, 2, 1), {"ok": False, "error": "SNAPSHOT_EXPIRED"}], lost, "SNAPSHOT_EXPIRED"),
            ([chunk("正文", 0, 2, None)], lost, None)
        ]:
            with self.subTest(error=error):
                result, calls = self.run_reader([TEMP, *body, close])
                self.assertEqual(calls[-1], ["close", "41", "--token", "test-ownership"])
                self.assertEqual(result.get("error"), error)
                if not error:
                    self.assertEqual(result["data"]["text"], "正文")
                if close is lost:
                    self.assertEqual(result["cleanup"]["reason"], "TAB_NOT_OWNED")
                else:
                    self.assertTrue(result["cleanup"]["closed"])

    def test_old_worker_and_handoffs_never_close_by_id(self):
        first = chunk("正文", 0, 2, None)
        old_open = {"ok": True, "data": {"tabId": 41, "requestedUrl": URL, "siteShared": True, "reused": False}}
        result, calls = self.run_reader([{"ok": False, "error": "EXTENSION_RELOAD_REQUIRED"}, old_open, first])
        self.assertEqual(calls, [["open", URL, "--temporary"], ["open", URL], ["read-start", "41"]])
        self.assertEqual(result["cleanup"]["reason"], "NO_CLOSE_TOKEN")
        result, calls = self.run_reader([{"ok": False, "error": "OUTCOME_UNKNOWN"}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["error"], "OUTCOME_UNKNOWN")
        result, calls = self.run_reader([TEMP, {"ok": False, "error": "PDF_VIEWER_REQUIRED"}])
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["cleanup"]["closeToken"], "test-ownership")
        self.assertFalse(result["cleanup"]["closed"])

    def test_first_read_returns_install_steps_at_the_point_of_failure(self):
        guide = {"extensionDir": "D:/tools/chrome-control/extension", "steps": ["加载已解压的扩展程序"]}
        for error in ("HOST_NOT_INSTALLED", "BRIDGE_OFFLINE", "EXTENSION_RELOAD_REQUIRED"):
            with self.subTest(error=error):
                replies = [OPEN] if error == "EXTENSION_RELOAD_REQUIRED" else []
                replies.append({"ok": False, "error": error, "guide": guide})
                result, calls = self.run_reader(replies)
                self.assertEqual(result["guide"], guide)
                self.assertEqual(result["stage"], "wait" if error == "EXTENSION_RELOAD_REQUIRED" else "open")
                self.assertEqual(len(calls), len(replies))

    def test_preserves_timestamp_text_literally(self):
        value = "2026-11-22T12:00:00Z"
        for shell in ["powershell.exe", "pwsh.exe"]:
            with self.subTest(shell=shell):
                result, _ = self.run_reader([OPEN, chunk(value, 0, len(value), None)], shell=shell)
                self.assertEqual(result["data"]["text"], value)

    def test_rejects_changed_pages_and_broken_pagination(self):
        for second, error in [(chunk("尾", 1, 2, None, url=URL + "-other"), "PAGE_CHANGED"),
                              (chunk("尾", 1, 2, None, documentId="other"), "PAGE_CHANGED"),
                              (chunk("尾", 1, 2, None, snapshotId="other"), "PAGE_CHANGED"),
                              (chunk("尾", 1, 3, 2), "PAGE_CHANGED"),
                              (chunk("", 1, 2, 1), "INVALID_PAGE_RESULT")]:
            with self.subTest(second=second):
                result, calls = self.run_reader([OPEN, chunk("首", 0, 2, 1), second])
                self.assertEqual(result["error"], error)
                self.assertEqual(result["tabId"], 41)
                self.assertNotIn("data", result)
                self.assertEqual(len(calls), 3)

    def test_arguments_cannot_add_browser_actions(self):
        for args in [(URL, "--focus"), (URL, "--focus", "x"), (URL, "-WaitText", " "), (URL, "-TimeoutMs", "120001"),
                     (URL, "-TimeoutMs", "0"), (URL, "-KeepOpen", "-KeepOpen"), ("C:/test",), ("javascript:test",), ()]:
            with self.subTest(arguments=args):
                result, calls = self.run_reader([], arguments=args)
                self.assertFalse(result["ok"])
                self.assertEqual(calls, [])

    def test_local_read_uses_an_already_open_file(self):
        url = "file:///C:/example%20article.html"
        replies = [{"ok": True, "data": {"tabId": 41, "requestedUrl": url, "siteShared": True}},
                   chunk("本地", 0, 2, None, url=url)]
        result, calls = self.run_reader(replies, arguments=(url,))
        self.assertEqual(result["data"]["text"], "本地")
        self.assertEqual(calls, [["open", url], ["read-start", "41"]])
        result, _ = self.run_reader([{"ok": False, "error": "LOCAL_TAB_NOT_OPEN"}], arguments=(url,))
        self.assertEqual(result["error"], "LOCAL_TAB_NOT_OPEN")

    def test_internal_tab_handoff_preserves_the_actual_tab_id(self):
        url = "chrome://settings/"
        result, calls = self.run_reader([{"ok": True, "data": {"tabId": 41, "route": "browser-ui", "siteShared": False}}],
                                        arguments=(url,))
        self.assertEqual((result["error"], result["tabId"]), ("BROWSER_UI_REQUIRED", 41))
        self.assertEqual(calls, [["open", url]])


if __name__ == "__main__":
    unittest.main()
