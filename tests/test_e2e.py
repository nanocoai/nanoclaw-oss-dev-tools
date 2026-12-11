"""Offline behavioral tests: real Git/shell, simulated SSH and wizard steps.

Run: python3 -m unittest discover -s tests -v
No real VMs, external network, Docker daemon or credentials are used.
"""

import json
import os
import signal
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "skills/e2e-exe-dev/scripts"
PYTHON = "#!" + sys.executable + "\n"


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="nc-e2e-", dir="/tmp")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        self.env = {
            "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
            "HOME": str(self.home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }
        self.git("init", "--initial-branch=main")
        self.git("config", "user.name", "Offline test")
        self.git("config", "user.email", "test@example.invalid")
        (self.checkout / "package.json").write_text('{"name":"nanoclaw"}\n')
        (self.checkout / "setup.sh").write_text('exit "${MOCK_BOOTSTRAP_RC:-0}"\n')
        self.commit = self.commit_change("first")

    def executable(self, name, content):
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o755)
        return path

    def git(self, *args, cwd=None):
        run = subprocess.run(
            ["git", *args], cwd=cwd or self.checkout, env=self.env,
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        return run.stdout.strip()

    def commit_change(self, value):
        (self.checkout / "version").write_text(value)
        self.git("add", ".")
        self.git("commit", "-qm", value)
        return self.git("rev-parse", "HEAD")

    def run_script(self, script, *args, cwd=None):
        return subprocess.run(
            ["bash", str(script), *args], cwd=cwd or self.checkout,
            env=self.env, text=True, capture_output=True, timeout=20,
        )


class DriverTests(Sandbox):
    def setUp(self):
        super().setUp()
        # Exercise remote-shell quoting using an actual repository path.
        self.origin = self.root / "origin with ' quote.git"
        self.git("clone", "--bare", str(self.checkout), str(self.origin))
        self.git("remote", "add", "origin", str(self.origin))
        self.vm = self.root / "vm"
        self.vm.mkdir()
        self.key = self.root / "fake-key"
        self.key.write_text("sk-ant-api03-FAKE_ANTHROPIC_TOKEN")
        self.key.chmod(0o600)
        self.skill = self.root / "installed skill"
        self.skill.mkdir()
        self.driver = self.skill / "exe-run.sh"
        shutil.copy2(SCRIPTS / "exe-run.sh", self.driver)
        shutil.copy2(SCRIPTS / "e2e-evidence.py", self.skill / "e2e-evidence.py")
        # The driver transfers this fake installer, which records actual state
        # after all remote Git commands and environment loading have run.
        (self.skill / "e2e-install.sh").write_text(
            "python3 - <<'PY'\n"
            "import json, os, subprocess\n"
            "from pathlib import Path\n"
            "observed = {'commit': subprocess.check_output(['git','rev-parse','HEAD'], text=True).strip(),\n"
            " 'env': {k: v for k, v in os.environ.items() if k.startswith('NANOCLAW_')}}\n"
            "(Path.home()/'observed.json').write_text(json.dumps(observed))\n"
            "logs = Path('logs/e2e'); logs.mkdir(parents=True, exist_ok=True)\n"
            "rc = int(os.environ.get('MOCK_INSTALL_RC', '0'))\n"
            "result = {'schema_version': 1, 'commit': observed['commit'], 'exit_code': rc,\n"
            " 'status': 'failed' if rc else 'pass',\n"
            " 'provider': observed['env'].get('NANOCLAW_E2E_PROVIDER'),\n"
            " 'auth_method': observed['env'].get('NANOCLAW_E2E_AUTH_METHOD'),\n"
            " 'auth_source_commit': observed['env'].get('NANOCLAW_E2E_AUTH_SOURCE_COMMIT'),\n"
            " 'gateway': observed['env'].get('NANOCLAW_E2E_GATEWAY'),\n"
            " 'requested_gateway': observed['env'].get('NANOCLAW_E2E_GATEWAY'),\n"
            " 'gateway_seam': observed['env'].get('NANOCLAW_E2E_GATEWAY') == 'iron-proxy'}\n"
            "if os.environ.get('MOCK_WRONG_COMMIT'): result['commit'] = 'wrong'\n"
            "if os.environ.get('MOCK_WRONG_GATEWAY'): result['gateway'] = os.environ['MOCK_WRONG_GATEWAY']\n"
            "(logs/'result.json').write_text(json.dumps(result))\n"
            "(logs/'install.log').write_text('sanitized installer evidence\\n')\n"
            "PY\n"
            'exit "${MOCK_INSTALL_RC:-0}"\n'
        )
        self.calls_file = self.root / "ssh-calls.jsonl"
        self.vm_exists = self.root / "mock-vm-exists"
        self.vm_exists.write_text("test-vm\n")
        self.result_counter = 0
        self.env.update({
            "MOCK_VM_HOME": str(self.vm),
            "MOCK_CALLS": str(self.calls_file),
            "MOCK_VM_EXISTS": str(self.vm_exists),
            "MOCK_CREATED": json.dumps({"vm_name": "test-vm", "ssh_dest": "test-vm.exe.xyz"}),
            "MOCK_SNAPSHOT": json.dumps({"vm_name": "saved-vm", "ssh_dest": "saved-vm.exe.xyz"}),
        })
        self.executable("ssh", PYTHON + r'''
import json, os, pathlib, subprocess, sys
args = sys.argv[1:]
with open(os.environ["MOCK_CALLS"], "a") as out:
    out.write(json.dumps(args) + "\n")
while args and args[0] == "-o":
    args = args[2:]
dest, args = args[0], args[1:]
if dest == "exe.dev":
    if args[0] == "new" or (args[0] == "cp" and args[2] == "test-vm"):
        print(os.environ["MOCK_CREATED"])
        sys.exit(int(os.environ.get("MOCK_CREATE_RC", "0")))
    if args[0] == "cp":
        print(os.environ["MOCK_SNAPSHOT"])
        sys.exit(int(os.environ.get("MOCK_SNAPSHOT_RC", "0")))
    if args[0] == "rm":
        if int(os.environ.get("MOCK_REMOVE_RC", "0")):
            sys.exit(int(os.environ["MOCK_REMOVE_RC"]))
        pathlib.Path(os.environ["MOCK_VM_EXISTS"]).unlink(missing_ok=True)
        print(json.dumps({"removed": args[1]}))
        sys.exit(0)
    if args[0] == "ls":
        present = pathlib.Path(os.environ["MOCK_VM_EXISTS"]).exists() or os.environ.get("MOCK_STALE_LIST")
        vms = [{"vm_name": "test-vm", "ssh_dest": "test-vm.exe.xyz"}] if present else []
        print(json.dumps({"vms": vms}))
        sys.exit(0)
    sys.exit("unexpected lobby command")
if dest not in ("test-vm.exe.xyz", "vm+test-vm@vm.exe.xyz"):
    sys.exit("unexpected VM destination")
if os.environ.get("MOCK_ACTIVE_HARNESS") and any("command -v pgrep" in arg for arg in args):
    sys.exit(1)
remote_env = {k: v for k, v in os.environ.items() if not k.startswith("NANOCLAW_")}
remote_env["HOME"] = os.environ["MOCK_VM_HOME"]
sys.exit(subprocess.run(["bash", "-c", " ".join(args)], env=remote_env).returncode)
''')
        self.executable("sleep", "#!/bin/sh\nexit 0\n")

    def run_driver(self, *args):
        args = list(args)
        if "--rm" in args and "--result-file" not in args:
            self.result_counter += 1
            args.extend(("--result-file", str(self.root / f"auto-result-{self.result_counter}.json")))
        return self.run_script(
            self.driver, "--name", "test-vm", "--provider", "claude", "--auth-method", "api",
            "--credential-file", str(self.key), *args,
        )

    def calls(self):
        if not self.calls_file.exists():
            return []
        calls = []
        for line in self.calls_file.read_text().splitlines():
            args = json.loads(line)
            while args and args[0] == "-o":
                args = args[2:]
            calls.append(args)
        return calls

    def assert_no_vm_contact(self):
        self.assertTrue(all(call[0] == "exe.dev" for call in self.calls()))
        self.assertFalse(any(call[1] in ("rm", "ls") for call in self.calls()))

    def assert_retained(self):
        self.assertFalse(any(call[:2] == ["exe.dev", "rm"] for call in self.calls()))

    def test_help_works_outside_checkout(self):
        run = self.run_script(self.driver, "--help", cwd=self.root)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("--ref", run.stdout)
        self.assertEqual(self.calls(), [])

    def test_remove_requires_a_local_evidence_destination(self):
        run = self.run_script(
            self.driver, "--name", "test-vm", "--provider", "claude",
            "--auth-method", "api", "--credential-file", str(self.key), "--rm",
        )
        self.assertEqual(run.returncode, 64, run.stderr)
        self.assertIn("validated evidence", run.stderr)
        self.assertEqual(self.calls(), [])

    def test_result_cannot_overwrite_credential_and_public_key_is_rejected(self):
        original = self.key.read_text()
        run = self.run_driver("--result-file", str(self.key))
        self.assertEqual(run.returncode, 66, run.stderr)
        self.assertEqual(self.key.read_text(), original)
        self.assertEqual(self.calls(), [])

        self.key.chmod(0o644)
        run = self.run_driver()
        self.assertEqual(run.returncode, 66, run.stderr)
        self.assertIn("private regular file", run.stderr)
        self.assertEqual(self.calls(), [])

    def test_placeholder_or_foreign_credential_allocates_nothing(self):
        cases = (
            ("PASTE_ANTHROPIC_KEY_HERE", "unfilled placeholder"),
            ("", "unfilled placeholder"),
            ("not-an-anthropic-credential-value", "expected sk-ant-"),
            ("sk-ant-api03-FAKE SECRET_VALUE", "expected sk-ant-"),
            # Valid key, then junk past the first 4096 characters.
            ("sk-ant-api03-FAKE_KEY" + "\n" * 5000 + "# old notes", "expected sk-ant-"),
        )
        for value, message in cases:
            with self.subTest(message=message):
                self.key.write_text(value + "\n")
                run = self.run_driver()
                self.assertEqual(run.returncode, 66, run.stderr)
                self.assertIn(message, run.stderr)
                if value:
                    self.assertNotIn(value, run.stdout + run.stderr)
                self.assertEqual(self.calls(), [])

    def test_invalid_input_allocates_nothing(self):
        for args in (("--ref",), ("--ref", "does-not-exist"), ("--cpu", "1; echo nope")):
            with self.subTest(args=args):
                run = self.run_driver(*args)
                self.assertNotEqual(run.returncode, 0)
                self.assertEqual(self.calls(), [])

    def test_taken_name_never_reuses_or_deletes_existing_vm(self):
        self.env["MOCK_CREATED"] = "name test-vm is not available"
        for base in ((), ("--base", "base-vm")):
            with self.subTest(base=base):
                run = self.run_driver(*base, "--rm")
                self.assertEqual(run.returncode, 69, run.stderr)
                self.assert_no_vm_contact()

    def test_invalid_creation_records_stop_before_contact(self):
        records = (
            "not JSON", "null", "[]",
            json.dumps({"vm_name": "other-vm", "ssh_dest": "test-vm.exe.xyz"}),
            json.dumps({"vm_name": "test-vm"}),
            json.dumps({"vm_name": "test-vm", "ssh_dest": "-oProxyCommand=bad"}),
        )
        for record in records:
            with self.subTest(record=record):
                self.env["MOCK_CREATED"] = record
                run = self.run_driver("--rm")
                self.assertEqual(run.returncode, 69, run.stderr)
                self.assert_no_vm_contact()

    def test_failed_create_exit_is_not_treated_as_ownership(self):
        self.env["MOCK_CREATE_RC"] = "1"
        run = self.run_driver("--rm")
        self.assertEqual(run.returncode, 69)
        self.assert_no_vm_contact()

    def test_current_copy_response_confirms_base_and_snapshot(self):
        self.env["MOCK_CREATED"] = json.dumps({
            "name": "test-vm", "source": "base-vm",
            "ssh_host": "test-vm.exe.xyz", "state": "starting",
        })
        self.env["MOCK_SNAPSHOT"] = json.dumps({
            "name": "saved-vm", "source": "test-vm",
            "ssh_host": "saved-vm.exe.xyz", "state": "starting",
        })
        run = self.run_driver("--base", "base-vm", "--snapshot", "saved-vm", "--rm")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("snapshot confirmed: saved-vm", run.stdout)
        self.assertIn(["exe.dev", "rm", "test-vm", "--json"], self.calls())

    def test_copy_response_requires_matching_source_and_name(self):
        for metadata in (
            {"name": "test-vm", "source": "other-base"},
            {"name": "test-vm"},
            {"name": "other-vm", "source": "base-vm"},
            {"vm_name": "test-vm", "source": "other-base"},
        ):
            with self.subTest(metadata=metadata):
                self.env["MOCK_CREATED"] = json.dumps({**metadata, "ssh_host": "test-vm.exe.xyz"})
                run = self.run_driver("--base", "base-vm", "--rm")
                self.assertEqual(run.returncode, 69, run.stderr)
                self.assert_no_vm_contact()

    def test_copy_response_is_not_accepted_for_new(self):
        self.env["MOCK_CREATED"] = json.dumps({
            "name": "test-vm", "source": "base-vm", "ssh_host": "test-vm.exe.xyz",
        })
        run = self.run_driver("--rm")
        self.assertEqual(run.returncode, 69, run.stderr)
        self.assert_no_vm_contact()

    def test_snapshot_response_requires_matching_source(self):
        self.env["MOCK_SNAPSHOT"] = json.dumps({
            "name": "saved-vm", "source": "other-vm", "ssh_host": "saved-vm.exe.xyz",
        })
        run = self.run_driver("--snapshot", "saved-vm", "--rm")
        self.assertEqual(run.returncode, 70, run.stderr)
        self.assertIn('"source": "other-vm"', run.stderr)
        self.assert_retained()

    def test_creation_validation_survives_python_optimization(self):
        self.env["PYTHONOPTIMIZE"] = "1"
        self.env["MOCK_CREATED"] = json.dumps({
            "vm_name": "other-vm", "ssh_dest": "test-vm.exe.xyz",
        })
        run = self.run_driver("--rm")
        self.assertEqual(run.returncode, 69, run.stderr)
        self.assert_no_vm_contact()

    def test_success_checks_out_requested_commit_and_deletes_owned_vm(self):
        run = self.run_driver("--rm")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads((self.vm / "observed.json").read_text())["commit"], self.commit)
        self.assertIn(["exe.dev", "rm", "test-vm", "--json"], self.calls())
        self.assertIn("commit=" + self.commit, run.stdout)
        self.assertFalse((self.vm / ".nanoclaw-e2e/credential").exists())

    def test_legacy_ssh_destination_is_preserved(self):
        self.env["MOCK_CREATED"] = json.dumps({
            "vm_name": "test-vm", "ssh_dest": "vm+test-vm@vm.exe.xyz",
        })
        run = self.run_driver()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue(any(call[0] == "vm+test-vm@vm.exe.xyz" for call in self.calls()))

    def test_cached_branch_moves_to_local_requested_commit(self):
        self.git("clone", str(self.origin), str(self.vm / "nanoclaw"))
        latest = self.commit_change("second")
        self.git("push", "origin", "main")
        run = self.run_driver("--base", "base-vm", "--ref", "main")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.vm / "nanoclaw"), latest)
        self.assertEqual(json.loads((self.vm / "observed.json").read_text())["commit"], latest)

    def test_base_leaves_the_credential_check_to_the_installer(self):
        # A base VM's vault may already hold the secret; the installer checks
        # the file only if it reads it.
        self.git("clone", str(self.origin), str(self.vm / "nanoclaw"))
        self.key.write_text("PASTE_ANTHROPIC_KEY_HERE\n")
        run = self.run_driver("--base", "base-vm")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue((self.vm / "observed.json").exists())

    def test_environment_default_base_is_cloned_and_labelled(self):
        self.git("clone", str(self.origin), str(self.vm / "nanoclaw"))
        self.env["NANOCLAW_E2E_BASE"] = "base-vm"
        result_file = self.root / "result.json"
        run = self.run_driver("--result-file", str(result_file))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("base=base-vm", run.stdout)
        self.assertTrue(any(call[:4] == ["exe.dev", "cp", "base-vm", "test-vm"] for call in self.calls()))
        self.assertFalse(any(call[:2] == ["exe.dev", "new"] for call in self.calls()))
        self.assertEqual(json.loads(result_file.read_text())["base_vm"], "base-vm")

    def test_fresh_overrides_the_environment_default_base(self):
        self.env["NANOCLAW_E2E_BASE"] = "base-vm"
        result_file = self.root / "result.json"
        run = self.run_driver("--fresh", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("base=(none)", run.stdout)
        self.assertTrue(any(call[:2] == ["exe.dev", "new"] for call in self.calls()))
        self.assertFalse(any(call[:2] == ["exe.dev", "cp"] for call in self.calls()))
        result = json.loads(result_file.read_text())
        self.assertIn("base_vm", result)
        self.assertIsNone(result["base_vm"])

    def test_base_flag_overrides_the_environment_default(self):
        self.git("clone", str(self.origin), str(self.vm / "nanoclaw"))
        self.env["NANOCLAW_E2E_BASE"] = "env-base"
        result_file = self.root / "result.json"
        run = self.run_driver("--base", "base-vm", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue(any(call[:3] == ["exe.dev", "cp", "base-vm"] for call in self.calls()))
        self.assertEqual(json.loads(result_file.read_text())["base_vm"], "base-vm")

    def test_fresh_and_base_together_stop_before_any_vm_work(self):
        result_file = self.root / "result.json"
        result_file.write_text(json.dumps({"status": "pass", "exit_code": 0}))
        run = self.run_driver("--fresh", "--base", "base-vm", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 64, run.stderr)
        self.assertIn("--fresh cannot be combined with --base", run.stderr)
        self.assertEqual(self.calls(), [])
        result = json.loads(result_file.read_text())
        self.assertEqual((result["status"], result["exit_code"]), ("failed", 64))
        self.assertIsNone(result["requested_base_vm"])

    def test_invalid_environment_base_name_stops_before_any_vm_work(self):
        self.env["NANOCLAW_E2E_BASE"] = "bad name;rm"
        result_file = self.root / "result.json"
        run = self.run_driver("--result-file", str(result_file))
        self.assertEqual(run.returncode, 64, run.stderr)
        self.assertEqual(self.calls(), [])
        self.assertNotIn("bad name", result_file.read_text())

    def test_unconfirmed_copy_is_reported_as_requested_not_cloned(self):
        self.env["NANOCLAW_E2E_BASE"] = "base-vm"
        self.env["MOCK_CREATED"] = "name test-vm is not available"
        result_file = self.root / "result.json"
        run = self.run_driver("--result-file", str(result_file))
        self.assertEqual(run.returncode, 69, run.stderr)
        result = json.loads(result_file.read_text())
        self.assertEqual(result["requested_base_vm"], "base-vm")
        self.assertIsNone(result["base_vm"])

    def test_confirmed_clone_is_named_in_a_later_driver_failure(self):
        self.git("clone", str(self.origin), str(self.vm / "nanoclaw"))
        self.env["NANOCLAW_E2E_BASE"] = "base-vm"
        self.env["MOCK_WRONG_COMMIT"] = "1"
        result_file = self.root / "result.json"
        run = self.run_driver("--result-file", str(result_file))
        self.assertEqual(run.returncode, 74, run.stderr)
        result = json.loads(result_file.read_text())
        self.assertEqual(result["status"], "failed")
        self.assertEqual((result["requested_base_vm"], result["base_vm"]), ("base-vm", "base-vm"))

    def test_early_failure_report_keeps_the_requested_base(self):
        self.env["NANOCLAW_E2E_BASE"] = "base-vm"
        result_file = self.root / "result.json"
        run = self.run_driver("--key-file", str(self.root / "missing-key"), "--result-file", str(result_file))
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(self.calls(), [])
        result = json.loads(result_file.read_text())
        self.assertEqual(result["requested_base_vm"], "base-vm")
        self.assertIsNone(result["base_vm"])

    def test_base_uses_requested_repository(self):
        self.git("clone", str(self.origin), str(self.vm / "nanoclaw"))
        latest = self.commit_change("fork-only")
        fork = self.root / "fork.git"
        self.git("clone", "--bare", str(self.checkout), str(fork))
        run = self.run_driver("--base", "base-vm", "--repo", str(fork))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.git("remote", "get-url", "origin", cwd=self.vm / "nanoclaw"), str(fork))
        self.assertEqual(json.loads((self.vm / "observed.json").read_text())["commit"], latest)

    def test_unfetchable_commit_does_not_run_installer(self):
        self.commit_change("not-pushed")
        run = self.run_driver("--rm")
        self.assertNotEqual(run.returncode, 0)
        self.assertFalse((self.vm / "observed.json").exists())
        self.assert_retained()

    def test_dirty_base_is_preserved_and_rejected(self):
        base = self.vm / "nanoclaw"
        self.git("clone", str(self.origin), str(base))
        (base / "version").write_text("preserve this edit")
        run = self.run_driver("--base", "base-vm", "--rm")
        self.assertEqual(run.returncode, 65, run.stderr)
        self.assertEqual((base / "version").read_text(), "preserve this edit")
        self.assertFalse((self.vm / "observed.json").exists())
        self.assert_retained()

    def test_installer_failure_keeps_vm_and_skips_snapshot(self):
        self.env["MOCK_INSTALL_RC"] = "2"
        run = self.run_driver("--snapshot", "saved-vm", "--rm")
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertFalse(any(call[:2] == ["exe.dev", "cp"] for call in self.calls()))
        self.assert_retained()

    def test_failed_snapshot_is_not_confirmed_by_existing_name(self):
        self.env["MOCK_SNAPSHOT"] = "name saved-vm is not available"
        run = self.run_driver("--snapshot", "saved-vm", "--rm")
        self.assertEqual(run.returncode, 70, run.stderr)
        self.assert_retained()

    def test_confirmed_snapshot_allows_requested_removal(self):
        run = self.run_driver("--snapshot", "saved-vm", "--rm")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn(["exe.dev", "cp", "test-vm", "saved-vm", "--json"], self.calls())
        self.assertIn(["exe.dev", "rm", "test-vm", "--json"], self.calls())

    def test_result_export_survives_requested_removal(self):
        result_file = self.root / "saved result.json"
        run = self.run_driver("--rm", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(result_file.read_text())
        self.assertEqual(result["commit"], self.commit)
        self.assertEqual(result["provider"], "claude")
        self.assertEqual(result["auth_method"], "api")
        self.assertEqual(result["auth_source_commit"], self.commit)
        artifacts = Path(result["artifacts"])
        self.assertTrue((artifacts / "manifest.json").is_file())
        receipt = json.loads((artifacts / "teardown-receipt.json").read_text())
        self.assertEqual(receipt["vm_name"], "test-vm")
        self.assertTrue(receipt["verification"]["vm_absent"])
        self.assertIn(["exe.dev", "rm", "test-vm", "--json"], self.calls())
        self.assertIn(["exe.dev", "ls", "--json"], self.calls())

    def test_active_harness_prevents_removal_after_evidence_export(self):
        self.env["MOCK_ACTIVE_HARNESS"] = "1"
        result_file = self.root / "active-result.json"
        run = self.run_driver("--rm", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 70, run.stderr)
        self.assertEqual(json.loads(result_file.read_text())["status"], "pass")
        self.assertTrue(Path(str(result_file) + ".artifacts").is_dir())
        self.assert_retained()

    def test_stale_inventory_never_confirms_removal(self):
        self.env["MOCK_STALE_LIST"] = "1"
        result_file = self.root / "stale-result.json"
        run = self.run_driver("--rm", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 70, run.stderr)
        self.assertIn("absence was not verified", run.stderr)
        self.assertIn(["exe.dev", "rm", "test-vm", "--json"], self.calls())
        self.assertEqual(self.calls().count(["exe.dev", "ls", "--json"]), 10)
        self.assertFalse((Path(str(result_file) + ".artifacts") / "teardown-receipt.json").exists())

    def test_mismatched_result_prevents_removal(self):
        self.env["MOCK_WRONG_COMMIT"] = "1"
        result_file = self.root / "result.json"
        run = self.run_driver("--rm", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 74, run.stderr)
        result = json.loads(result_file.read_text())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["exit_code"], 74)
        self.assertEqual(result["phase"], "export")
        self.assertIsNone(result["commit"])
        self.assertEqual(result["requested_commit"], self.commit)
        self.assert_retained()

    def test_reused_local_result_cannot_keep_pass_after_failed_checkout(self):
        result_file = self.root / "result.json"
        first = self.run_driver("--result-file", str(result_file))
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(json.loads(result_file.read_text())["status"], "pass")
        latest = self.commit_change("not-pushed")
        fresh_vm = self.root / "fresh-vm"
        fresh_vm.mkdir()
        self.env["MOCK_VM_HOME"] = str(fresh_vm)
        second = self.run_driver(
            "--rm", "--result-file", str(result_file),
            "--artifacts-dir", str(self.root / "second-result-artifacts"),
        )
        self.assertEqual(second.returncode, 128, second.stderr)
        result = json.loads(result_file.read_text())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["phase"], "checkout")
        self.assertEqual(result["exit_code"], second.returncode)
        self.assertEqual(result["requested_commit"], latest)
        self.assertIsNone(result["commit"])
        self.assertFalse((fresh_vm / "observed.json").exists())
        self.assert_retained()

    def test_early_failures_replace_old_local_pass(self):
        result_file = self.root / "result.json"
        self.env["MOCK_CREATED"] = "name test-vm is not available"
        for args, rc, phase, requested in (
            (("--ref", "missing-ref"), 65, "preflight", None),
            (("--key-file", str(self.root / "missing-key")), 66, "preflight", self.commit),
            ((), 69, "create", self.commit),
        ):
            with self.subTest(args=args):
                result_file.write_text('{"schema_version":1,"status":"pass","commit":"old"}')
                run = self.run_driver(*args, "--rm", "--result-file", str(result_file))
                self.assertEqual(run.returncode, rc, run.stderr)
                result = json.loads(result_file.read_text())
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["phase"], phase)
                self.assertEqual(result["exit_code"], rc)
                self.assertEqual(result["requested_commit"], requested)
                self.assertIsNone(result["commit"])
                self.assert_no_vm_contact()

    def test_local_result_is_invalidated_before_vm_creation(self):
        result_file = self.root / "result.json"
        result_file.write_text('{"status":"pass","commit":"old"}')
        ssh = self.bin / "ssh"
        ssh.write_text(PYTHON + "import json, sys\n"
                       + "result = json.load(open(" + repr(str(result_file)) + "))\n"
                       + "sys.exit(0 if result['status'] == 'running' else 98)\n")
        run = self.run_driver("--result-file", str(result_file))
        self.assertEqual(run.returncode, 69, run.stderr)
        self.assertIn("creation was not confirmed", run.stderr)

    def test_failed_installer_result_preserves_probe_details(self):
        self.env["MOCK_INSTALL_RC"] = "2"
        result_file = self.root / "result.json"
        run = self.run_driver("--rm", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 2, run.stderr)
        result = json.loads(result_file.read_text())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["exit_code"], 2)
        self.assertEqual(result["commit"], self.commit)
        self.assert_retained()

    def test_snapshot_failure_preserves_completed_test_result(self):
        self.env["MOCK_SNAPSHOT_RC"] = "1"
        result_file = self.root / "result.json"
        run = self.run_driver("--rm", "--snapshot", "saved-vm", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 70, run.stderr)
        result = json.loads(result_file.read_text())
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["commit"], self.commit)
        self.assert_retained()

    def test_checkout_failure_invalidates_base_result(self):
        base = self.vm / "nanoclaw"
        self.git("clone", str(self.origin), str(base))
        logs = base / "logs/e2e"
        logs.mkdir(parents=True)
        (logs / "result.json").write_text('{"schema_version":1,"status":"pass"}')
        (base / "version").write_text("preserve this edit")
        result_file = self.root / "result.json"
        run = self.run_driver("--base", "base-vm", "--rm", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 65, run.stderr)
        result = json.loads(result_file.read_text())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["phase"], "checkout")
        self.assertEqual(result["exit_code"], 65)
        self.assertEqual(result["requested_commit"], self.commit)
        self.assert_retained()

    def test_invalid_gateway_stops_before_vm_creation(self):
        for args, env in ((("--gateway", "vault-of-doom"), {}), ((), {"NANOCLAW_E2E_GATEWAY": "nope"})):
            with self.subTest(args=args, env=env):
                self.env.pop("NANOCLAW_E2E_GATEWAY", None)
                self.env.update(env)
                run = self.run_driver(*args)
                self.assertEqual(run.returncode, 64, run.stderr)
                self.assertIn("invalid gateway", run.stderr)
                self.assertEqual(self.calls(), [])

    def test_driver_report_never_labels_the_request_as_installed(self):
        self.key.chmod(0o644)
        result_file = self.root / "early.json"
        run = self.run_driver("--gateway", "iron-proxy", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 66, run.stderr)
        result = json.loads(result_file.read_text())
        self.assertIsNone(result["gateway"])
        self.assertEqual(result["requested_gateway"], "iron-proxy")

    def test_gateway_is_forwarded_and_bound_into_result_and_evidence(self):
        result_file = self.root / "iron.json"
        run = self.run_driver("--gateway", "iron-proxy", "--result-file", str(result_file))
        self.assertEqual(run.returncode, 0, run.stderr)
        observed = json.loads((self.vm / "observed.json").read_text())["env"]
        self.assertEqual(observed["NANOCLAW_E2E_GATEWAY"], "iron-proxy")
        result = json.loads(result_file.read_text())
        self.assertEqual(result["gateway"], "iron-proxy")
        self.assertIs(result["gateway_seam"], True)
        state = json.loads((Path(result["artifacts"]) / "runtime-state.json").read_text())
        self.assertEqual(state["gateway"], "iron-proxy")
        # Default runs record OneCLI without any flag.
        default_file = self.root / "default.json"
        run = self.run_driver("--result-file", str(default_file))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(default_file.read_text())["gateway"], "onecli")

    def test_installer_gateway_mismatch_blocks_evidence_export(self):
        self.env["MOCK_WRONG_GATEWAY"] = "onecli"
        result_file = self.root / "mismatch.json"
        run = self.run_driver("--gateway", "iron-proxy", "--result-file", str(result_file), "--rm")
        self.assertEqual(run.returncode, 74, run.stderr)
        self.assertEqual(json.loads(result_file.read_text())["status"], "failed")
        self.assert_retained()

    def test_settings_arrive_without_secrets_in_ssh_arguments(self):
        settings = {
            "NANOCLAW_E2E_FORCE_AUTH": "1",
            "NANOCLAW_E2E_TZ": "Europe/Madrid",
            "NANOCLAW_DISPLAY_NAME": "Test's name with spaces",
            "NANOCLAW_ONECLI_API_TOKEN": "FAKE_REMOTE_TOKEN_'\"$()\nsecond line",
            "NANOCLAW_E2E_GATEWAY": "iron-proxy",
        }
        self.env.update(settings)
        run = self.run_driver("--gateway", "iron-proxy")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("gateway=iron-proxy", run.stdout)
        observed = json.loads((self.vm / "observed.json").read_text())["env"]
        for name, value in settings.items():
            self.assertEqual(observed[name], value)
        self.assertFalse((self.vm / ".nanoclaw-e2e/run-env.sh").exists())
        exposed = run.stdout + run.stderr + self.calls_file.read_text()
        self.assertNotIn("FAKE_REMOTE_TOKEN", exposed)
        self.assertNotIn("FAKE_ANTHROPIC_TOKEN", exposed)


class InstallerTests(Sandbox):
    def setUp(self):
        super().setUp()
        (self.checkout / "data").mkdir()
        self.sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(self.sock.close)
        self.sock.bind(str(self.checkout / "data/cli.sock"))
        self.executable("docker", "#!/bin/sh\nexit 0\n")
        self.executable("uname", "#!/bin/sh\necho Linux\n")
        self.executable("timeout", '#!/bin/sh\nshift\nexec "$@"\n')
        self.executable("pnpm", PYTHON + r'''
import os, sys
args = sys.argv[1:]
if os.environ.get("MOCK_STEP_CALLS"):
    with open(os.environ["MOCK_STEP_CALLS"], "a") as calls:
        calls.write(repr(args) + "\n")
        present = sorted(k for k in os.environ if k in ("NANOCLAW_ANTHROPIC_API_KEY", "NANOCLAW_CLAUDE_CODE_OAUTH_TOKEN", "NANOCLAW_GATEWAY_PROVIDER"))
        calls.write("env:" + ",".join(present) + "\n")
if os.environ.get("MOCK_PATH_FILE"):
    with open(os.environ["MOCK_PATH_FILE"], "w") as seen:
        seen.write(os.environ.get("PATH", ""))
if "--step" in args:
    name = args[args.index("--step") + 1]
    installed = None
    if name == "gateway":
        # installGateway stamps .env on every seam core, with or without a block.
        installed = os.environ.get("MOCK_INSTALLED_GATEWAY", args[args.index("--step") + 2])
        with open(".env", "a") as env_file:
            env_file.write("NANOCLAW_GATEWAY_PROVIDER=" + installed + "\n")
    if os.environ.get("MOCK_NO_BLOCK") == name:
        print("step returned without a status")
        sys.exit(0)
    status = "success"
    if name == "auth" and "--create" in args and os.environ.get("MOCK_ONECLI_VAULT"):
        import subprocess
        subprocess.run(["onecli", "secrets", "create", "--type", "anthropic", "--value",
                        args[args.index("--value") + 1], "--host-pattern", "api.anthropic.com"], check=True)
    if name == "auth" and "--check" in args:
        status = os.environ.get("MOCK_AUTH_STATUS", "success")
    if os.environ.get("MOCK_FAIL_STEP") == name:
        status = "failed"
    if name == "mounts":
        status = "skipped"
    print("=== NANOCLAW SETUP: " + name.upper() + " ===")
    print("STATUS: " + status)
    if name == "service":
        print("SERVICE_TYPE: systemd-user")
        print("SERVICE_UNIT: nanoclaw-test.service")
    if installed and not os.environ.get("MOCK_GATEWAY_BLOCK_UNNAMED"):
        print("GATEWAY: " + installed)
    print("=== END ===")
    sys.exit(int(os.environ.get("MOCK_STEP_RC", "0")))
if "chat" in args and os.environ.get("MOCK_STALE_CONTAINER_STOPPED"):
    from pathlib import Path
    if not Path(os.environ["MOCK_STALE_CONTAINER_STOPPED"]).exists():
        print("Invalid API key")
        sys.exit(0)
if "chat" in args:
    if os.environ.get("MOCK_OUTBOUND"):
        import json, sqlite3
        from pathlib import Path
        session = Path("data/v2-sessions") / os.environ.get("MOCK_OUTBOUND_GROUP", "ag-e2e") / "sess-e2e"
        session.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(session / "outbound.db")
        db.execute("CREATE TABLE IF NOT EXISTS messages_out"
                   " (id TEXT PRIMARY KEY, channel_type TEXT, platform_id TEXT, content TEXT NOT NULL)")
        for row in json.loads(os.environ["MOCK_OUTBOUND"]):
            row_id, content, channel, platform = (row + ["cli", "local"][len(row) - 2:])[:4]
            db.execute("INSERT INTO messages_out VALUES (?, ?, ?, ?)",
                       (row_id, channel, platform, json.dumps(content)))
        db.commit()
        db.close()
    print(os.environ.get("MOCK_PING", "pong"))
    print(os.environ.get("MOCK_PING_ERR", ""), file=sys.stderr)
    sys.exit(int(os.environ.get("MOCK_PING_RC", "0")))
if "scripts/init-cli-agent.ts" in args and os.environ.get("MOCK_INIT_OUT"):
    print(os.environ["MOCK_INIT_OUT"])
if "scripts/init-cli-agent.ts" in args and os.environ.get("MOCK_MIGRATIONS_READY"):
    from pathlib import Path
    if not Path(os.environ["MOCK_MIGRATIONS_READY"]).exists():
        print("host migrations are still running", file=sys.stderr)
        sys.exit(73)
sys.exit(0)
''')

    def run_installer(self):
        return self.run_script(SCRIPTS / "e2e-install.sh")

    def result(self):
        return json.loads((self.checkout / "logs/e2e/result.json").read_text())

    def test_pass_records_tested_commit_and_probe(self):
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        result = self.result()
        self.assertEqual(result["gateway"], "onecli")
        self.assertIs(result["gateway_seam"], False)
        self.assertIn("GATEWAY: onecli", run.stdout)
        self.assertEqual(result["commit"], self.commit)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["phase"], "complete")
        self.assertEqual(result["ping"], "ok")
        self.assertEqual(result["exit_code"], 0)
        self.assertFalse(result["tracked_changes_at_start"])
        self.assertIn("COMMIT: " + self.commit, run.stdout)

    def test_system_sh_on_path_runs_without_a_note(self):
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn("not the system shell", run.stdout + run.stderr)

    def test_foreign_sh_is_dropped_from_path_before_any_step(self):
        # exe.dev images put /exe.dev/bin first on PATH with their own `sh`
        # (builtin lsof always exits 0, so OneCLI's port probe fails). The
        # installer must run every step with the system shell as `sh`.
        foreign = self.root / "foreign-bin"
        foreign.mkdir()
        shim = foreign / "sh"
        shim.write_text("#!/bin/bash\necho foreign-sh >&2\nexit 0\n")
        shim.chmod(0o755)
        self.env["PATH"] = str(foreign) + os.pathsep + self.env["PATH"]
        seen = self.root / "seen-path"
        self.env["MOCK_PATH_FILE"] = str(seen)
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("not the system shell", run.stdout)
        self.assertIn(str(foreign), run.stdout)
        self.assertEqual(self.result()["status"], "pass")
        step_path = seen.read_text().split(os.pathsep)
        self.assertNotIn(str(foreign), step_path)
        self.assertIn(str(self.bin), step_path)
        self.assertNotIn("foreign-sh", run.stdout + run.stderr)

    def test_bootstrap_failure_replaces_old_pass(self):
        logs = self.checkout / "logs/e2e"
        logs.mkdir(parents=True)
        (logs / "result.json").write_text('{"status":"pass"}')
        self.env["MOCK_BOOTSTRAP_RC"] = "1"
        run = self.run_installer()
        self.assertEqual(run.returncode, 1)
        self.assertEqual(self.result()["status"], "failed")
        self.assertEqual(self.result()["phase"], "bootstrap")
        self.assertEqual(self.result()["ping"], "not_run")

    def test_zero_exit_failed_status_cannot_pass(self):
        self.env["MOCK_FAIL_STEP"] = "verify"
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(self.result()["phase"], "verify")
        self.assertEqual(self.result()["status"], "failed")
        self.assertEqual(self.result()["ping"], "ok")
        self.assertNotIn("STATUS: pass", run.stdout)

    def test_missing_status_block_fails(self):
        self.env["MOCK_NO_BLOCK"] = "container"
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(self.result()["phase"], "container")
        self.assertEqual(self.result()["status"], "failed")

    def test_ping_failures_never_pass(self):
        cases = [
            ({"MOCK_PING": " \t "}, 2, "no_reply"),
            ({"MOCK_PING": "Invalid API key"}, 2, "auth_error"),
            ({"MOCK_PING_ERR": "authentication_error"}, 2, "auth_error"),
            ({"MOCK_PING_RC": "2"}, 3, "socket_error"),
            ({"MOCK_PING_RC": "3"}, 2, "no_reply"),
            ({"MOCK_PING": "The agent run failed.", "MOCK_PING_RC": "4"}, 2, "agent_failure"),
        ]
        for settings, rc, ping in cases:
            with self.subTest(settings=settings):
                for name in ("MOCK_PING", "MOCK_PING_ERR", "MOCK_PING_RC"):
                    self.env.pop(name, None)
                self.env.update(settings)
                run = self.run_installer()
                self.assertEqual(run.returncode, rc, run.stderr)
                self.assertEqual(self.result()["ping"], ping)
                self.assertEqual(self.result()["status"], "failed")

    def test_failure_notice_reply_never_passes(self):
        notice = [["n1", {"text": "Your credit balance is too low.", "failureNotice": True}]]
        cases = [
            ({"MOCK_PING": "The agent run failed. Check the logs for details."}, "notice text"),
            ({"MOCK_PING": "Sent before failure.\nThe agent run failed. Check the logs for details."}, "late notice"),
            ({"MOCK_PING": "\nError: Query failed: 401"}, "pre-#3746 error reply"),
            ({"MOCK_PING": "Your credit balance is too low.", "MOCK_OUTBOUND": json.dumps(notice)}, "marker"),
        ]
        for settings, label in cases:
            with self.subTest(label):
                shutil.rmtree(self.checkout / "data/v2-sessions", ignore_errors=True)
                for name in ("MOCK_PING", "MOCK_OUTBOUND"):
                    self.env.pop(name, None)
                self.env.update(settings)
                run = self.run_installer()
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertIn("failure notice", run.stderr)
                self.assertEqual(self.result()["ping"], "agent_failure")
                self.assertEqual(self.result()["status"], "failed")
                self.assertNotIn("PING: ok", run.stdout)

    def marker_core(self):
        runner = self.checkout / "container/agent-runner/src"
        runner.mkdir(parents=True)
        (runner / "formatter.ts").write_text("export const FAILURE_NOTICE_FIELD = 'failureNotice';\n")

    def test_real_reply_passes_beside_earlier_and_other_channel_notices(self):
        # A notice left by an earlier run on a reused checkout, or sent to
        # another channel by another agent during the ping, is not its reply.
        session = self.checkout / "data/v2-sessions/ag-e2e/sess-e2e"
        session.mkdir(parents=True)
        db = sqlite3.connect(session / "outbound.db")
        db.execute("CREATE TABLE messages_out"
                   " (id TEXT PRIMARY KEY, channel_type TEXT, platform_id TEXT, content TEXT NOT NULL)")
        db.execute("INSERT INTO messages_out VALUES ('old', 'cli', 'local', ?)",
                   (json.dumps({"text": "The agent run failed.", "failureNotice": True}),))
        db.commit()
        db.close()
        notice = {"text": "The agent run failed.", "failureNotice": True}
        self.env["MOCK_OUTBOUND"] = json.dumps([["r1", {"text": "pong"}], ["other", notice, "slack", "C1"],
                                                ["dm", notice, "cli", "discord:@me:1"]])
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.result()["ping"], "ok")
        self.assertIn("PING: ok", run.stdout)

    def test_marker_core_trusts_the_marker_over_reply_text(self):
        self.marker_core()
        quoted = "pong. Earlier you saw: The agent run failed. Check the logs for details."
        for text in (quoted, "Error: codes are fine, pong"):
            with self.subTest(text=text):
                shutil.rmtree(self.checkout / "data/v2-sessions", ignore_errors=True)
                self.env.update(MOCK_PING=text, MOCK_OUTBOUND=json.dumps([["r1", {"text": text}]]))
                run = self.run_installer()
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(self.result()["ping"], "ok")

    def test_marker_core_counts_any_agents_notice_on_cli_local(self):
        # chat.ts prints every agent's cli/local text, so another agent's
        # notice is part of what the ping received.
        self.marker_core()
        self.env.update(MOCK_PING="pong", MOCK_OUTBOUND_GROUP="ag-other",
                        MOCK_OUTBOUND=json.dumps([["n1", {"text": "failed", "failureNotice": True}]]))
        run = self.run_installer()
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertEqual(self.result()["ping"], "agent_failure")

    def test_hardened_image_keeps_the_text_fallback(self):
        # A pulled runner image can predate the marker the checkout has.
        self.marker_core()
        text = "The agent run failed. Check the logs for details."
        for setting in ({"env_file": "NANOCLAW_HARDENED_IMAGE=TRUE\n"}, {"NANOCLAW_HARDENED_IMAGE": "True"}):
            with self.subTest(setting=setting):
                shutil.rmtree(self.checkout / "data/v2-sessions", ignore_errors=True)
                (self.checkout / ".env").write_text(setting.pop("env_file", ""))
                self.env.pop("NANOCLAW_HARDENED_IMAGE", None)
                self.env.update(setting, MOCK_PING=text, MOCK_OUTBOUND=json.dumps([["r1", {"text": text}]]))
                run = self.run_installer()
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertEqual(self.result()["ping"], "agent_failure")

    def test_marker_core_without_readable_db_falls_back_to_text(self):
        self.marker_core()
        self.env["MOCK_PING"] = "The agent run failed. Check the logs for details."
        run = self.run_installer()
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertEqual(self.result()["ping"], "agent_failure")

    def test_placeholder_or_foreign_credential_is_never_seeded(self):
        key = self.root / "credential"
        calls = self.root / "step-calls"
        self.env.update(NANOCLAW_E2E_KEY_FILE=str(key), MOCK_AUTH_STATUS="missing", MOCK_STEP_CALLS=str(calls))
        cases = (
            ("PASTE_ANTHROPIC_KEY_HERE", "unfilled placeholder"),
            ("not-an-anthropic-credential-value", "expected sk-ant-"),
            ("sk-ant-api03-FAKE SECRET_VALUE", "expected sk-ant-"),
            # Valid key, then junk past the first 4096 characters.
            ("sk-ant-api03-FAKE_KEY" + "\n" * 5000 + "# old notes", "expected sk-ant-"),
        )
        for value, message in cases:
            with self.subTest(message=message, value_index=cases.index((value, message))):
                calls.unlink(missing_ok=True)
                key.write_text(value + "\n")
                run = self.run_installer()
                self.assertEqual(run.returncode, 1, run.stderr)
                self.assertIn(message, run.stderr)
                self.assertNotIn(value, run.stdout + run.stderr)
                self.assertEqual(self.result()["ping"], "not_run")
                self.assertNotIn("--create", calls.read_text())
                self.assertNotIn("'container'", calls.read_text())

    def test_reused_vault_never_reads_a_placeholder_key_file(self):
        key = self.root / "credential"
        key.write_text("PASTE_ANTHROPIC_KEY_HERE\n")
        self.env["NANOCLAW_E2E_KEY_FILE"] = str(key)
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.result()["ping"], "ok")

    def test_large_auth_error_output_never_passes(self):
        for stream in ("MOCK_PING", "MOCK_PING_ERR"):
            with self.subTest(stream=stream):
                self.env.pop("MOCK_PING", None)
                self.env.pop("MOCK_PING_ERR", None)
                self.env[stream] = "Invalid API key\n" + "x" * 100000
                run = self.run_installer()
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertEqual(self.result()["ping"], "auth_error")
                self.assertEqual(self.result()["status"], "failed")
                self.assertNotIn("STATUS: pass", run.stdout)

    def test_large_successful_reply_still_passes(self):
        self.env["MOCK_PING"] = "pong\n" + "x" * 100000
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.result()["status"], "pass")
        self.assertEqual(self.result()["ping"], "ok")

    def test_auth_create_redacts_key_and_accepts_missing_check(self):
        key = self.root / "fake-key"
        key.write_text("sk-ant-api03-FAKE_SECRET_DO_NOT_LOG")
        self.env.update({"MOCK_AUTH_STATUS": "missing", "NANOCLAW_E2E_KEY_FILE": str(key)})
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("<redacted>", run.stdout)
        self.assertNotIn("FAKE_SECRET_DO_NOT_LOG", run.stdout + run.stderr)
        self.assertEqual(self.result()["status"], "pass")

    def test_records_tracked_modifications_for_standalone_run(self):
        (self.checkout / "version").write_text("local edit")
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue(self.result()["tracked_changes_at_start"])

    def macos(self):
        self.executable("uname", "#!/bin/sh\necho Darwin\n")
        helper = self.root / "macos-service.py"
        helper.write_text('print("native service started")\n')
        self.env["NANOCLAW_E2E_MACOS_SERVICE_HELPER"] = str(helper)
        calls = self.root / "step-calls"
        self.env["MOCK_STEP_CALLS"] = str(calls)
        return helper, calls

    def test_mac_uses_owned_service_helper_and_no_gnu_timeout(self):
        _, calls = self.macos()
        self.executable("timeout", "#!/bin/sh\nexit 99\n")
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.result()["service_type"], "launchd")
        self.assertNotIn("'--step', 'service'", calls.read_text())
        self.assertIn("native service started", run.stdout)

    def test_mac_refuses_unready_docker_without_linux_repair_commands(self):
        self.macos()
        self.executable("docker", "#!/bin/sh\nexit 1\n")
        sentinel = self.root / "linux-repair"
        self.executable("sudo", '#!/bin/sh\ntouch "' + str(sentinel) + '"\nexit 1\n')
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(self.result()["phase"], "docker")
        self.assertFalse(sentinel.exists())

    def test_mac_service_failure_cannot_reach_ping_or_pass(self):
        helper, calls = self.macos()
        helper.write_text('import sys\nsys.exit(8)\n')
        run = self.run_installer()
        self.assertEqual(run.returncode, 8)
        self.assertEqual(self.result()["phase"], "service")
        self.assertEqual(self.result()["ping"], "not_run")
        self.assertNotIn("'chat'", calls.read_text())

    def test_agent_initialization_waits_for_host_migrations(self):
        self.macos()
        self.sock.close()
        (self.checkout / "data/cli.sock").unlink()
        ready = self.root / "migrations-ready"
        self.env["MOCK_MIGRATIONS_READY"] = str(ready)
        # NanoClaw opens its CLI socket only after host migrations complete.
        # Advance that simulated startup during the installer's first wait.
        self.executable("sleep", PYTHON + '''
import os, socket
from pathlib import Path
Path(os.environ["MOCK_MIGRATIONS_READY"]).touch()
with socket.socket(socket.AF_UNIX) as sock:
    sock.bind("data/cli.sock")
''')
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue(ready.exists())
        self.assertEqual(self.result()["ping"], "ok")

    def test_unready_host_cannot_initialize_agent_or_send_ping(self):
        _, calls = self.macos()
        self.sock.close()
        (self.checkout / "data/cli.sock").unlink()
        self.executable("sleep", "#!/bin/sh\nexit 0\n")
        run = self.run_installer()
        self.assertEqual(run.returncode, 3, run.stderr)
        self.assertEqual(self.result()["phase"], "socket")
        self.assertEqual(self.result()["ping"], "not_run")
        self.assertNotIn("scripts/init-cli-agent.ts", calls.read_text())
        self.assertNotIn("'chat'", calls.read_text())

    def test_explicit_gateway_reuse_never_falls_back_to_install(self):
        _, calls = self.macos()
        self.env["NANOCLAW_E2E_ONECLI_MODE"] = "reuse"
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("'--step', 'onecli', '--reuse'", calls.read_text())

    def test_shared_gateway_missing_credential_is_never_seeded(self):
        _, calls = self.macos()
        key = self.root / "credential"
        key.write_text("MUST_NOT_IMPORT")
        self.env.update(NANOCLAW_E2E_REQUIRE_EXISTING_AUTH="1", MOCK_AUTH_STATUS="missing",
                        NANOCLAW_E2E_KEY_FILE=str(key))
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertNotIn("--create", calls.read_text())
        self.assertNotIn("MUST_NOT_IMPORT", run.stdout + run.stderr)

    def test_shared_gateway_force_auth_is_refused(self):
        _, calls = self.macos()
        self.env.update(NANOCLAW_E2E_REQUIRE_EXISTING_AUTH="1", NANOCLAW_E2E_FORCE_AUTH="1")
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertNotIn("--create", calls.read_text())

    # OneCLI vault: `secrets create` appends a new id, `secrets delete --id`
    # removes one; MOCK_ONECLI_CREATE_NOOP / MOCK_ONECLI_DELETE_NOOP make them
    # exit 0 without changing the vault.
    def fake_onecli(self, secrets):
        onecli_calls = self.root / "onecli-calls"
        vault = self.root / "onecli-vault.json"
        vault.write_text(json.dumps(secrets))
        self.executable("onecli", PYTHON + r'''
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ["MOCK_ONECLI_CALLS"], "a") as calls:
    calls.write(repr(args) + "\n")
vault = Path(os.environ["MOCK_ONECLI_VAULT"])
data = json.loads(vault.read_text())
if args[:2] == ["secrets", "list"]:
    print(json.dumps({"data": data}))
elif args[:2] == ["secrets", "create"] and not os.environ.get("MOCK_ONECLI_CREATE_NOOP"):
    value = args[args.index("--value") + 1] if "--value" in args else os.environ.get("MOCK_AUTH_VALUE")
    data.append({"id": "new%d" % len(data), "name": "Anthropic", "type": "anthropic",
                 "hostPattern": args[args.index("--host-pattern") + 1], "value": value})
elif args[:2] == ["secrets", "delete"] and not os.environ.get("MOCK_ONECLI_DELETE_NOOP"):
    data = [s for s in data if s["id"] != args[args.index("--id") + 1]]
vault.write_text(json.dumps(data))
sys.exit(0)
''')
        self.env.update(MOCK_ONECLI_CALLS=str(onecli_calls), MOCK_ONECLI_VAULT=str(vault))
        return onecli_calls

    def vault(self):
        return json.loads((self.root / "onecli-vault.json").read_text())

    # Two running agent containers: c0ffee (left by an earlier run of this
    # checkout, so its session holds the old credential) and beef (not this
    # checkout's agent). The ping fails until c0ffee stops.
    def fake_docker(self):
        docker_calls = self.root / "docker-calls"
        stopped = self.root / "stale-container-stopped"
        self.executable("docker", PYTHON + r'''
import os, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ["MOCK_DOCKER_CALLS"], "a") as calls:
    calls.write(repr(args) + "\n")
# The bind source as the host passed it: MOCK_AGENT_SOURCE, else the resolved path.
group = os.environ.get("MOCK_AGENT_SOURCE") or os.path.realpath(os.environ["MOCK_CHECKOUT"] + "/groups/e2e-agent")
# beef is a backup job reading this checkout's group folder, not an agent.
mounts = {"c0ffee": [group + " -> /workspace/agent", "/elsewhere/data -> /workspace"],
          "beef": [group + " -> /backup", "/other/install/groups/e2e-agent -> /workspace/agent"]}
if args[:2] == ["ps", "-q"]:
    print("c0ffee\nbeef")
elif args[:1] == ["inspect"]:
    print("\n".join(mounts[args[-1]]))
elif args[:1] == ["stop"] and "c0ffee" in args:
    Path(os.environ["MOCK_STALE_CONTAINER_STOPPED"]).write_text("")
sys.exit(0)
''')
        self.env.update(MOCK_DOCKER_CALLS=str(docker_calls), MOCK_CHECKOUT=str(self.checkout),
                        MOCK_STALE_CONTAINER_STOPPED=str(stopped))
        return docker_calls

    # ── Gateway seam (nanocoai/nanoclaw#3815 onward): setup/gateways/ replaces the
    # onecli and auth steps with `gateway <kind>` and `gateway-auth <provider>`.
    def gateway_seam(self, vault_has_secret=False):
        (self.checkout / "setup/gateways").mkdir(parents=True)
        (self.checkout / "setup/gateways/step.ts").write_text("export async function run() {}\n")
        calls = self.root / "step-calls"
        self.env["MOCK_STEP_CALLS"] = str(calls)
        onecli_calls = self.fake_onecli(
            [{"id": "s1", "name": "Anthropic", "type": "anthropic"}] if vault_has_secret else [])
        # A host with a real systemctl but no user manager (CI) must not turn
        # the service-environment inspection into a failure of every seam test.
        self.executable("systemctl", PYTHON + r'''
import sys
args = sys.argv[1:]
if "MainPID" in args:
    print("0")
elif "show-environment" in args:
    print("PATH=/usr/bin")
elif "show" in args:
    print("Environment=")
sys.exit(0)
''')
        key = self.root / "credential"
        key.write_text("sk-ant-api03-FAKE_SECRET_DO_NOT_LOG")
        self.env["NANOCLAW_E2E_KEY_FILE"] = str(key)
        return calls, onecli_calls

    def test_gateway_seam_uses_gateway_steps_and_seeds_the_onecli_vault(self):
        calls, onecli_calls = self.gateway_seam()
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        steps = calls.read_text()
        self.assertIn("'--step', 'gateway', 'onecli'", steps)
        self.assertIn("'--step', 'gateway-auth', 'claude'", steps)
        self.assertNotIn("'--step', 'onecli'", steps)
        self.assertNotIn("'--step', 'auth'", steps)
        self.assertIn("'secrets', 'create'", onecli_calls.read_text())
        self.assertIn("<redacted>", run.stdout)
        self.assertNotIn("FAKE_SECRET_DO_NOT_LOG", run.stdout + run.stderr)
        self.assertEqual(self.result()["status"], "pass")
        self.assertEqual(self.result()["gateway"], "onecli")
        self.assertIs(self.result()["gateway_seam"], True)

    def test_gateway_seam_keeps_an_existing_onecli_secret(self):
        calls, onecli_calls = self.gateway_seam(vault_has_secret=True)
        self.env["NANOCLAW_E2E_REQUIRE_EXISTING_AUTH"] = "1"
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn("'secrets', 'create'", onecli_calls.read_text())
        self.assertIn("'--step', 'gateway-auth', 'claude'", calls.read_text())

    def test_gateway_seam_shared_vault_missing_credential_is_never_seeded(self):
        _, onecli_calls = self.gateway_seam()
        self.env.update(NANOCLAW_E2E_REQUIRE_EXISTING_AUTH="1")
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertNotIn("'secrets', 'create'", onecli_calls.read_text())
        self.assertNotIn("FAKE_SECRET_DO_NOT_LOG", run.stdout + run.stderr)

    def test_gateway_seam_iron_proxy_hands_the_credential_over_by_environment(self):
        calls, onecli_calls = self.gateway_seam()
        self.env.update(NANOCLAW_E2E_GATEWAY="iron-proxy", NANOCLAW_E2E_AUTH_METHOD="oauth")
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        steps = calls.read_text()
        self.assertIn("'--step', 'gateway', 'iron-proxy'", steps)
        self.assertIn("'--step', 'gateway-auth', 'claude']\nenv:NANOCLAW_ANTHROPIC_API_KEY,NANOCLAW_CLAUDE_CODE_OAUTH_TOKEN", steps)
        self.assertNotIn("'secrets'", onecli_calls.read_text() if onecli_calls.exists() else "")
        self.assertNotIn("FAKE_SECRET_DO_NOT_LOG", run.stdout + run.stderr + steps)
        self.assertEqual(self.result()["gateway"], "iron-proxy")
        self.assertIs(self.result()["gateway_seam"], True)
        self.assertIn("GATEWAY: iron-proxy", run.stdout)

    # Duplicates from earlier FORCE_AUTH runs, plus secrets that are not ours.
    STALE_VAULT = [
        {"id": "old1", "name": "Anthropic", "type": "anthropic", "hostPattern": "api.anthropic.com"},
        {"id": "old2", "name": "Anthropic", "type": "anthropic", "hostPattern": "api.anthropic.com"},
        {"id": "proxy", "name": "Anthropic proxy", "type": "anthropic", "hostPattern": "llm.example.invalid"},
        {"id": "gh", "name": "GitHub", "type": "generic", "hostPattern": "api.github.com"},
    ]

    def test_gateway_seam_force_auth_replaces_every_old_anthropic_secret(self):
        _, onecli_calls = self.gateway_seam()
        self.fake_onecli(self.STALE_VAULT)
        docker_calls = self.fake_docker()
        self.env["NANOCLAW_E2E_FORCE_AUTH"] = "1"
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(sorted(s["id"] for s in self.vault()), ["gh", "new4", "proxy"])
        self.assertEqual(next(s["value"] for s in self.vault() if s["id"] == "new4"), "sk-ant-api03-FAKE_SECRET_DO_NOT_LOG")
        calls = onecli_calls.read_text()
        self.assertLess(calls.index("'secrets', 'create'"), calls.index("'secrets', 'delete'"))
        self.assertIn("['stop', 'c0ffee']", docker_calls.read_text())
        self.assertNotIn("beef", "".join(l for l in docker_calls.read_text().splitlines() if "'stop'" in l))
        self.assertNotIn("FAKE_SECRET_DO_NOT_LOG", run.stdout + run.stderr)
        self.assertEqual(self.result()["status"], "pass")
        self.assertEqual(self.result()["ping"], "ok")

    def test_gateway_seam_force_auth_keeps_the_old_secret_when_the_key_file_has_a_junk_tail(self):
        _, onecli_calls = self.gateway_seam()
        self.fake_onecli(self.STALE_VAULT[:1])
        (self.root / "credential").write_text("sk-ant-api03-FAKE_SECRET_DO_NOT_LOG" + "\n" * 5000 + "# old notes\n")
        self.env["NANOCLAW_E2E_FORCE_AUTH"] = "1"
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("expected sk-ant-", run.stderr)
        self.assertNotIn("'secrets', 'create'", onecli_calls.read_text() if onecli_calls.exists() else "")
        self.assertEqual([s["id"] for s in self.vault()], ["old1"])
        self.assertNotIn("FAKE_SECRET_DO_NOT_LOG", run.stdout + run.stderr)

    def test_oversized_key_file_is_refused(self):
        key = self.root / "credential"
        self.env.update(NANOCLAW_E2E_KEY_FILE=str(key), MOCK_AUTH_STATUS="missing")
        # The bound counts bytes, so CRLF padding cannot halve the file's size.
        for padding in (b"\n" * 70000, b"\r\n" * 35000):
            with self.subTest(crlf=padding.startswith(b"\r")):
                key.write_bytes(b"sk-ant-api03-FAKE_SECRET_DO_NOT_LOG" + padding)
                run = self.run_installer()
                self.assertEqual(run.returncode, 1, run.stderr)
                self.assertIn("expected sk-ant-", run.stderr)
                self.assertNotIn("FAKE_SECRET_DO_NOT_LOG", run.stdout + run.stderr)

    def test_gateway_seam_force_auth_keeps_the_old_secret_when_create_adds_none(self):
        self.gateway_seam()
        self.fake_onecli(self.STALE_VAULT[:1])
        self.env.update(NANOCLAW_E2E_FORCE_AUTH="1", MOCK_ONECLI_CREATE_NOOP="1")
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("no new anthropic secret is listed", run.stderr)
        self.assertEqual([s["id"] for s in self.vault()], ["old1"])

    def test_gateway_seam_without_force_auth_deletes_nothing_and_stops_nothing(self):
        _, onecli_calls = self.gateway_seam()
        self.fake_onecli(self.STALE_VAULT)
        docker_calls = self.fake_docker()
        del self.env["MOCK_STALE_CONTAINER_STOPPED"]
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn("'secrets', 'delete'", onecli_calls.read_text())
        self.assertEqual(len(self.vault()), len(self.STALE_VAULT))
        self.assertNotIn("'stop'", docker_calls.read_text() if docker_calls.exists() else "")

    def test_gateway_seam_force_auth_fails_when_an_old_secret_survives_delete(self):
        self.gateway_seam()
        self.fake_onecli(self.STALE_VAULT[:1])
        self.env.update(NANOCLAW_E2E_FORCE_AUTH="1", MOCK_ONECLI_DELETE_NOOP="1")
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("old1 exited 0 but the secret is still listed", run.stderr)

    def test_force_auth_finds_the_stale_container_through_a_symlinked_group_folder(self):
        self.gateway_seam()
        self.fake_onecli(self.STALE_VAULT[:1])
        docker_calls = self.fake_docker()
        state = self.root / "agent-state"
        state.mkdir()
        (self.checkout / "groups").mkdir()
        (self.checkout / "groups/e2e-agent").symlink_to(state)
        self.env["NANOCLAW_E2E_FORCE_AUTH"] = "1"
        # The installer runs through an alias of the checkout; the host started
        # the container through the physical checkout path, which matches
        # neither the alias nor the fully resolved group folder.
        alias = self.root / "alias"
        alias.symlink_to(self.checkout)
        self.env["NANOCLAW_E2E_ROOT"] = str(alias)
        self.env["MOCK_AGENT_SOURCE"] = os.path.realpath(self.checkout) + "/groups/e2e-agent"
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("['stop', 'c0ffee']", docker_calls.read_text())

    def test_legacy_force_auth_replaces_the_old_anthropic_secret(self):
        self.fake_onecli(self.STALE_VAULT[:2])
        docker_calls = self.fake_docker()
        key = self.root / "credential"
        key.write_text("sk-ant-api03-FAKE_SECRET_DO_NOT_LOG")
        self.env.update(NANOCLAW_E2E_FORCE_AUTH="1", NANOCLAW_E2E_KEY_FILE=str(key))
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual([(s["id"], s["value"]) for s in self.vault()], [("new2", "sk-ant-api03-FAKE_SECRET_DO_NOT_LOG")])
        self.assertIn("['stop', 'c0ffee']", docker_calls.read_text())
        self.assertEqual(self.result()["ping"], "ok")
        self.assertIs(self.result()["gateway_seam"], False)

    def test_gateway_seam_api_key_uses_only_the_api_key_variable(self):
        calls, _ = self.gateway_seam()
        self.env.update(NANOCLAW_E2E_GATEWAY="iron-proxy", NANOCLAW_E2E_AUTH_METHOD="api")
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("'--step', 'gateway-auth', 'claude']\nenv:NANOCLAW_ANTHROPIC_API_KEY\n", calls.read_text())

    def test_gateway_seam_accepts_a_missing_status_block_from_gateway_steps_only(self):
        self.gateway_seam()
        self.env["MOCK_NO_BLOCK"] = "gateway"
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("emitted no status block", run.stdout)
        self.env["MOCK_NO_BLOCK"] = "container"
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)

    def test_gateway_seam_records_the_installed_gateway_not_the_request(self):
        calls, _ = self.gateway_seam()
        self.env.update(NANOCLAW_E2E_GATEWAY="iron-proxy", MOCK_INSTALLED_GATEWAY="onecli")
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("installed 'onecli', not the requested 'iron-proxy'", run.stderr)
        self.assertNotIn("'--step', 'gateway-auth'", calls.read_text())
        self.assertEqual(self.result()["status"], "failed")
        self.assertIs(self.result()["gateway_seam"], True)
        # The failed result names what was installed and keeps the request separately.
        self.assertEqual(self.result()["gateway"], "onecli")
        self.assertEqual(self.result()["requested_gateway"], "iron-proxy")
        # Pre-#3840 cores name nothing in the block; the .env stamp still decides.
        self.env["MOCK_GATEWAY_BLOCK_UNNAMED"] = "1"
        (self.checkout / ".env").unlink()
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("stamps NANOCLAW_GATEWAY_PROVIDER='onecli'", run.stderr)

    def test_gateway_seam_drops_an_inherited_gateway_selector(self):
        calls, _ = self.gateway_seam()
        self.env.update(NANOCLAW_E2E_GATEWAY="iron-proxy", NANOCLAW_GATEWAY_PROVIDER="onecli")
        self.executable("env-probe", "#!/bin/sh\nexit 0\n")
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("'--step', 'gateway', 'iron-proxy'", calls.read_text())
        # The mock records which credential variables reached gateway-auth; the
        # selector must not be among the environment the steps inherit.
        self.assertNotIn("NANOCLAW_GATEWAY_PROVIDER", calls.read_text())

    def test_gateway_seam_refuses_a_service_environment_that_selects_another_gateway(self):
        self.gateway_seam()
        self.env["NANOCLAW_E2E_GATEWAY"] = "iron-proxy"
        self.executable("systemctl", PYTHON + r'''
import os, sys
args = sys.argv[1:]
if "show-environment" in args:
    print("PATH=/usr/bin")
    if os.environ.get("MOCK_MANAGER_GATEWAY"):
        print("NANOCLAW_GATEWAY_PROVIDER=" + os.environ["MOCK_MANAGER_GATEWAY"])
elif "MainPID" in args:
    print("0")
if os.environ.get("MOCK_SYSTEMCTL_BROKEN"):
    sys.exit(1)
elif "EnvironmentFiles" in args:
    print("EnvironmentFiles=" + (os.environ["MOCK_UNIT_ENV_FILE"] + " (ignore_errors=no)" if os.environ.get("MOCK_UNIT_ENV_FILE") else ""))
elif "show" in args:
    print("Environment=" + ("NANOCLAW_GATEWAY_PROVIDER=" + os.environ["MOCK_UNIT_GATEWAY"] if os.environ.get("MOCK_UNIT_GATEWAY") else ""))
sys.exit(0)
''')
        env_file = self.root / "nanoclaw-override.conf"
        env_file.write_text("OTHER=1\n  NANOCLAW_GATEWAY_PROVIDER='onecli'\n")
        run = self.run_installer()
        self.assertEqual(run.returncode, 0, run.stderr)
        # The product lowercases the kind, so an uppercase selector of the same gateway is fine.
        self.env["MOCK_MANAGER_GATEWAY"] = "IRON-PROXY"
        run = self.run_installer()
        del self.env["MOCK_MANAGER_GATEWAY"]
        self.assertEqual(run.returncode, 0, run.stderr)
        # An inspection that cannot read the service environment is not a pass.
        self.env["MOCK_SYSTEMCTL_BROKEN"] = "1"
        run = self.run_installer()
        del self.env["MOCK_SYSTEMCTL_BROKEN"]
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("could not inspect the service environment", run.stderr)
        for variable, value in (("MOCK_MANAGER_GATEWAY", "onecli"), ("MOCK_UNIT_GATEWAY", "onecli"),
                                ("MOCK_UNIT_ENV_FILE", str(env_file))):
            with self.subTest(variable=variable):
                self.env[variable] = value
                run = self.run_installer()
                del self.env[variable]
                self.assertNotEqual(run.returncode, 0)
                self.assertIn("service environment selects gateway 'onecli'", run.stderr)
                self.assertEqual(self.result()["phase"], "service")
                self.assertEqual(self.result()["gateway"], "onecli")
                self.assertEqual(self.result()["requested_gateway"], "iron-proxy")
                self.assertEqual(self.result()["status"], "failed")

    def test_gateway_seam_failure_before_the_gateway_step_records_no_seam_run(self):
        self.gateway_seam()
        self.env["MOCK_BOOTSTRAP_RC"] = "1"
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertIs(self.result()["gateway_seam"], False)
        self.assertIsNone(self.result()["gateway"])
        self.assertEqual(self.result()["requested_gateway"], "onecli")

    def test_iron_proxy_needs_the_gateway_seam(self):
        self.env["NANOCLAW_E2E_GATEWAY"] = "iron-proxy"
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("needs the gateway seam", run.stderr)
        self.assertEqual(self.result()["status"], "failed")
        self.assertIsNone(self.result()["gateway"])
        self.assertEqual(self.result()["requested_gateway"], "iron-proxy")
        self.assertIs(self.result()["gateway_seam"], False)

    def test_invalid_gateway_is_rejected_before_any_step(self):
        self.env["NANOCLAW_E2E_GATEWAY"] = "vault-of-doom"
        run = self.run_installer()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("invalid NANOCLAW_E2E_GATEWAY", run.stderr)

    def test_probe_timeout_kills_children_that_keep_output_open(self):
        source = (SCRIPTS / "e2e-install.sh").read_text()
        start = source.index("run_bounded() {")
        end = source.index("\n}\n", start) + 3
        function = self.root / "bounded.sh"
        function.write_text(source[start:end] + '\nrun_bounded "$@"\n')
        child_pid = self.root / "child-pid"
        child = self.root / "child.py"
        child.write_text('import os,signal,time\nfrom pathlib import Path\n'
                         'signal.signal(signal.SIGTERM,signal.SIG_IGN)\n'
                         + 'Path(' + repr(str(child_pid)) + ').write_text(str(os.getpid()))\ntime.sleep(30)\n')
        parent = self.root / "parent.py"
        parent.write_text('import subprocess,sys,time\n'
                          + 'subprocess.Popen([sys.executable,' + repr(str(child)) + '])\ntime.sleep(30)\n')
        try:
            run = subprocess.run(["bash", str(function), "1", sys.executable, str(parent)],
                                 env=self.env, capture_output=True, text=True, timeout=7)
            self.assertEqual(run.returncode, 124, run.stderr)
        finally:
            if child_pid.exists():
                try:
                    os.kill(int(child_pid.read_text()), signal.SIGKILL)
                except ProcessLookupError:
                    pass


if __name__ == "__main__":
    unittest.main()
