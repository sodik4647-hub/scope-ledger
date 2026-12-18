"""Validate documented foreground launcher and independent workspaces."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from scope_qa_support import ManagedScope, READY, ROOT
from test_scope_http import BASELINE


@unittest.skipUnless(os.name=="posix","The optional run.sh is a POSIX launcher")
class ScopeLauncherAcceptance(unittest.TestCase):
    def setUp(self):
        box=tempfile.TemporaryDirectory(prefix="scope-ledger-local-launch-")
        self.addCleanup(box.cleanup)
        self.box=Path(box.name)
        self.cwd=self.box/"Сторонняя папка"
        self.data_home=self.box/"Отдельные данные"
        self.demo=self.box/"Указанный план.json"
        self.cwd.mkdir()
        self.env={**os.environ,"HOME":str(self.box),"XDG_DATA_HOME":str(self.data_home),
                  "PYTHONDONTWRITEBYTECODE":"1","PYTHONIOENCODING":"utf-8"}

    @contextmanager
    def launch(self, shell=False, args=()):
        launcher=ROOT/"run.sh"
        command=(["sh"] if shell else [])+[str(launcher),*args]
        log=self.box/"scope-launch.log"
        with log.open("wb") as out:
            process=subprocess.Popen(command,cwd=self.cwd,env=self.env,stdin=subprocess.DEVNULL,
                                     stdout=out,stderr=subprocess.STDOUT)
        try:
            until=time.monotonic()+6
            while time.monotonic()<until and process.poll() is None:
                report=log.read_text(encoding="utf-8",errors="replace")
                if ready:=READY.search(report):
                    reference=ManagedScope(self.box); reference.port=int(ready[1])
                    yield process,reference
                    return
                time.sleep(.025)
            self.fail(log.read_text(encoding="utf-8",errors="replace"))
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    self.assertEqual(process.wait(timeout=4),0,log.read_text(encoding="utf-8"))
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(4)
                    raise

    def test_runnable_and_shell_modes_keep_default_data_out_of_unpacked_source(self):
        location=self.data_home/"scope-ledger"/"workspace.json"
        with self.launch() as (_,app):
            self.assertTrue(location.parent.is_dir())
            self.assertFalse(location.exists())
            self.assertEqual(app.json_call("GET","/api/state")[1]["revision"],0)
            self.assertFalse(location.exists())
            status,saved=app.json_call("PUT","/api/baseline",{"revision":0,**BASELINE})
            self.assertEqual(status,200,saved)
            self.assertEqual(saved["revision"],1)
            self.assertTrue(location.is_file())
            self.assertEqual(stat.S_IMODE(location.stat().st_mode),0o600)
            self.assertFalse((ROOT/"workspace.json").exists())
            self.assertEqual(list(self.cwd.iterdir()),[])
        raw=location.read_bytes(),location.stat().st_mtime_ns
        with self.launch(shell=True) as (_,app):
            self.assertEqual(app.json_call("GET","/api/state"),(200,saved))
            self.assertEqual((location.read_bytes(),location.stat().st_mtime_ns),raw)

    def test_explicit_data_path_does_not_create_a_second_default_directory(self):
        with self.launch(shell=True,args=("--db",str(self.demo))) as (_,app):
            self.assertFalse(self.data_home.exists())
            status,result=app.json_call("PUT","/api/baseline",{"revision":0,**BASELINE})
            self.assertEqual(status,200,result)
            self.assertTrue(self.demo.is_file())
        self.assertFalse(self.data_home.exists())
        self.assertEqual(json.loads(self.demo.read_bytes())["project"]["name"],BASELINE["name"])

    def test_second_real_cli_cannot_open_active_workspace_until_first_stops(self):
        cmd=[sys.executable,"-B",str(ROOT/"server.py"),"--port","0","--db",str(self.demo)]
        with self.launch(args=("--db",str(self.demo))) as (_,app):
            status,saved=app.json_call("PUT","/api/baseline",{"revision":0,**BASELINE})
            self.assertEqual(status,200,saved)
            raw=self.demo.read_bytes(),self.demo.stat().st_mtime_ns
            blocked=subprocess.run(cmd,cwd=self.cwd,env=self.env,capture_output=True,text=True,encoding="utf-8",
                                   timeout=5)
            self.assertNotEqual(blocked.returncode,0,blocked)
            self.assertNotIn("Traceback",blocked.stderr)
            self.assertEqual(app.json_call("GET","/api/state"),(200,saved))
            self.assertEqual((self.demo.read_bytes(),self.demo.stat().st_mtime_ns),raw)
        with self.launch(args=("--db",str(self.demo))) as (_,app):
            self.assertEqual(app.json_call("GET","/api/state"),(200,saved))
            self.assertEqual((self.demo.read_bytes(),self.demo.stat().st_mtime_ns),raw)


if __name__=="__main__":
    unittest.main()
