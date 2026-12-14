"""The non-interactive command boundary must not inherit the runner's stdin."""

from pathlib import Path
import subprocess
import sys
import unittest


DRIVER = Path(__file__).resolve().parents[1] / "skills/e2e-proxmox/scripts/proxmox-run.py"


class CommandInputTests(unittest.TestCase):
    def test_commands_finish_while_the_runners_input_pipe_stays_open(self):
        for data in (None, b"", b"fixture payload\n"):
            with self.subTest(data=data):
                script = f"""
import importlib.util
import sys
spec = importlib.util.spec_from_file_location("proxmox_driver", {str(DRIVER)!r})
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)
result = driver.command(
    [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"],
    data={data!r}, timeout=1,
)
sys.stdout.buffer.write(result.stdout)
"""
                with subprocess.Popen(
                    [sys.executable, "-c", script], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                ) as child:
                    try:
                        # communicate() would close stdin and hide the inherited-pipe bug.
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                        self.fail("command waited for the runner's input pipe to close")
                    out, err = child.communicate(timeout=5)
                self.assertEqual(child.returncode, 0, err.decode())
                self.assertEqual(out, data or b"")
