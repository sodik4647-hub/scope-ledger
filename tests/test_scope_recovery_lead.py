"""Normal local operating conditions, no external accounts or private data."""
import os
import subprocess
import sys
import unittest

from scope_qa_support import ManagedScope, ROOT, ScopeCase
from test_scope_browser import ScopeBrowserHarness, expect
from test_scope_http import BASELINE


class LocalRecovery(ScopeCase):
    @unittest.skipUnless(os.name == "posix", "Read-only permission bits are POSIX")
    def test_existing_read_only_copy_can_be_opened_without_overwrite(self):
        saved = self.apply("PUT", "/api/baseline", BASELINE)
        checkpoint = self.app.checkpoint()
        self.app.data.chmod(0o400)
        self.addCleanup(self.app.data.chmod, 0o600)
        denied = self.apply("POST", "/api/freeze", status=503)
        self.assertEqual(denied["error"], "storage")
        self.assertIn("только для чтения", denied["message"])
        self.assertEqual(self.state(), saved)
        self.assertEqual(self.app.checkpoint(), checkpoint)
        self.app.data.chmod(0o600)
        fixed = self.apply("POST", "/api/freeze")
        self.assertEqual(fixed["revision"], 2)
        self.assertTrue(fixed["baseline"]["frozen"])

    def test_copying_a_snapshot_while_other_window_is_open_never_overwrites_new_file(self):
        left = self.apply("PUT", "/api/baseline", BASELINE)
        backup = self.app.data.read_bytes()
        destination = ManagedScope(self.scratch, "Отдельный проект.json").start()
        self.addCleanup(destination.stop)
        new_values = BASELINE | {"name": "Второй рабочий проект", "currency": "USD"}
        status, right = destination.json_call("PUT", "/api/baseline", new_values | {"revision": 0})
        self.assertEqual(status, 200, right)
        right_copy = destination.data.read_bytes()
        # A manual copy/rename via Finder interrupted the left operator's active window.
        temporary = self.scratch/"Копия другого проекта.json"
        temporary.write_bytes(right_copy)
        temporary.replace(self.app.data)
        checkpoint = self.app.checkpoint()
        denied = self.apply("POST", "/api/freeze", status=503)
        self.assertEqual(denied["error"], "storage")
        self.assertIn("на диске", denied["message"])
        self.assertEqual(self.app.checkpoint(), checkpoint)
        self.assertEqual(destination.data.read_bytes(), right_copy)
        self.assertNotEqual(right_copy, backup)
        self.assertEqual(self.state(), left)
        stop = self.app.stop(graceful=True)
        if os.name == "posix":
            self.assertEqual(stop, 0)
        self.app.start()
        self.assertEqual(self.state(), right)
        self.assertEqual(self.app.checkpoint(), checkpoint)

    def test_port_already_in_use_is_actionable_and_next_start_can_reuse_workspace(self):
        target = self.scratch / "Частный тест другого проекта.json"
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT/"server.py"), "--db", str(target), "--port", str(self.app.port)],
            cwd=self.scratch, capture_output=True, encoding="utf-8", timeout=5,
        )
        self.assertEqual(result.returncode, 1, result)
        self.assertIn("другой порт", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(target.exists())
        self.assertEqual(self.state()["revision"], 0)
        alternate = ManagedScope(self.scratch, target.name).start()
        self.addCleanup(alternate.stop)
        self.assertNotEqual(alternate.port, self.app.port)
        self.assertEqual(alternate.json_call("GET", "/api/state")[1]["revision"], 0)


class WholeCentRendering(ScopeBrowserHarness):
    def test_large_but_valid_quote_keeps_individual_cent_in_summary_and_download(self):
        items = [{"label": f"Большой этап {index:02}", "unit": "hour", "quantity": "100000.00", "rate": "10000000.00"}
                 for index in range(91)]
        items.append({"label": "Ещё копейка", "unit": "item", "quantity": "1", "rate": "0,01"})
        self.apply("PUT", "/api/baseline", {"name":"Синтетическая смета", "currency":"RUB", "items":items})
        saved = self.apply("POST", "/api/freeze")
        self.assertEqual(saved["summary"]["total"], "91000000000000.01")
        checkpoint = self.app.checkpoint()
        page = self.page()
        current = page.locator("#total-current")
        expect(current).to_contain_text(",01 RUB")
        self.assertEqual(current.inner_text().replace("\u00a0", " ").replace("\u202f", " "), "91 000 000 000 000,01 RUB")
        panel = page.locator("#current-scope-panel")
        if not panel.evaluate("n => n.open"):
            panel.locator(":scope > summary").click()
        self.responds(page,"/api/scope/current","POST",page.locator("#current-scope-preview"))
        result = page.locator("#current-scope-result")
        expect(result.locator(".current-scope-row")).to_have_count(30)
        for start,count in [(31,30),(61,30),(91,2)]:
            result.get_by_role("button", name="Далее").click()
            expect(result).to_contain_text(f"{start}–{start+count-1} из 92")
            expect(result.locator(".current-scope-row")).to_have_count(count)
        expect(result).to_contain_text("Ещё копейка")
        self.fit(page)
        with page.expect_download() as downloaded:
            page.locator("#current-scope-download").click()
        contents = downloaded.value.path().read_text(encoding="utf-8")
        self.assertIn("**Итого: 91000000000000.01 RUB.**", contents)
        self.assertEqual(self.app.checkpoint(), checkpoint)


if __name__ == "__main__":
    unittest.main()
