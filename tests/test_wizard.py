"""Wizard regressions use real PTYs and rendered menus; no VM or model requests."""
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import time
import unittest

import test_e2e

SKILL = Path(__file__).resolve().parents[1] / 'skills/e2e-wizard'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wizard = load('wizard_test_runner', SKILL / 'scripts/wizard-run.py')
collector = load('wizard_test_collector', SKILL / 'scripts/collect-wizard.py')

SCENARIO = {
    'prompts': [
        {'id': 'start', 'prompt': 'Choose a mode?', 'select': 'Standard setup', 'required': True},
        {'id': 'chat', 'prompt': 'Try a quick hello', 'text_from': 'challenge', 'required': True},
        {'id': 'chat-end', 'prompt': 'Another message?', 'text': '', 'require_reply': True, 'required': True},
    ],
    'completed_text': "You're ready! Chat with",
}
VALUES = {'challenge': 'Reply with only the decimal value of 23456 * 37.', 'answer': '867872'}
CLAUDE_SELECTED = {
    'label': 'Claude', 'auth_prompt': 'How would you like to connect to Claude?',
    'auth_input_key': 'auth_method', 'auth_source': 'setup/auto.ts',
    'auth_source_ref': 'HEAD', 'auth_source_commit': 'a' * 40,
}
CLAUDE_API = {
    'value': 'api', 'label': 'Paste an Anthropic API key',
    'automation': 'credential-file', 'credential_kind': 'anthropic-api-key',
    'usable_for_e2e': True,
}

FIXTURE = r'''
import fcntl, os, signal, struct, subprocess, sys, termios, time, tty
from pathlib import Path
mode = sys.argv[1]
assert os.isatty(0) and os.isatty(1)
with open('/dev/tty', 'rb') as controlling:
    assert os.isatty(controlling.fileno())
assert struct.unpack('HHHH', fcntl.ioctl(0, termios.TIOCGWINSZ, b'\0'*8))[:2] == (48, 160)
tty.setraw(0)
def out(value):
    os.write(1, value.encode())
def line():
    data = b''
    while True:
        part = os.read(0, 1)
        if part == b'\r':
            return data.decode()
        data += part
if mode == 'zero':
    sys.exit(0)
if mode == 'cancel':
    out('■ Setup cancelled.\r\n')
    sys.exit(0)
if mode == 'timeout':
    child = subprocess.Popen([sys.executable, '-c', 'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)'])
    Path('descendant.pid').write_text(str(child.pid))
    out('Spinner running\r\n')
    time.sleep(60)
if mode == 'unknown':
    out('◆ May I overwrite your existing gateway?\r\n│ ● Yes\r\n│ ○ No\r\n└\r\n')
    assert not os.read(0, 1), 'unknown prompt was answered'
    sys.exit(1)
# A submitted decoy must never trigger a keystroke while no input is active.
out('◆ Sandbox ready. (2m 11s)\r\n│\r\n◇ Choose a mode?\r\n│ Standard setup\r\n')
import select
assert not select.select([0], [], [], 0.25)[0], 'answered submitted history'
selected = 0
def menu():
    out('\x1b[2J\x1b[H◇ Old submitted prompt\r\n◆ Choose a mode?\r\n')
    for i, label in enumerate(['Advanced', 'Standard setup']):
        out('│ ' + ('●' if selected == i else '○') + ' ' + label + '\r\n')
    out('└\r\n')
menu()
while True:
    key = os.read(0, 1)
    if key == b'\x1b':
        tail = os.read(0, 2)
        assert tail == b'[B'
        selected += 1
        menu()
    elif key == b'\r':
        assert selected == 1, 'wrong option selected'
        break
    else:
        raise AssertionError(repr(key))
out('\x1b[2J\x1b[H◇ Choose a mode?\r\n│ Standard setup\r\n◆ Try a quick hello\r\n│ \r\n└\r\n')
question = line()
out('\x1b[2J\x1b[H◇ Try a quick hello\r\n│ ' + question + '\r\n')
if mode == 'pass':
    out('867872\r\n')
elif mode == 'echo':
    out(question + '\r\n')
elif mode == 'error':
    out('timeout: no reply in 120000ms\r\n')
out('◆ Another message?\r\n│ \r\n└\r\n')
assert line() == ''
out('\x1b[2J\x1b[H◇ Another message?\r\n│ \r\nYou\x27re ready! Chat with pnpm run chat hi.\r\n')
'''


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='nc-wizard-', dir='/tmp')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.fixture = self.root / 'terminal.py'
        self.fixture.write_text(textwrap.dedent(FIXTURE))

    def terminal(self, timeout=8, idle=3):
        return wizard.WizardTerminal(SCENARIO, VALUES, timeout=timeout, idle_timeout=idle)

    def run_fixture(self, terminal, mode):
        return terminal.run(self.root, [sys.executable, str(self.fixture), mode])

    def test_real_pty_redraw_selects_current_option_and_observes_real_reply(self):
        terminal = self.terminal()
        self.assertEqual(self.run_fixture(terminal, 'pass'), 0)
        self.assertTrue(terminal.reply_verified)
        self.assertEqual([choice['id'] for choice in terminal.choices], ['start', 'chat', 'chat-end'])

    def test_unicode_and_ansi_split_at_every_byte_preserve_active_prompt(self):
        terminal = self.terminal()
        data = '\x1b[2J\x1b[H◆ Choose a mode?\r\n│ ○ Advanced\r\n│ ● Standard setup\r\n└'.encode()
        for byte in data:
            terminal.feed(bytes([byte]))
        self.assertEqual(terminal.active()[0], 'Choose a mode?')
        read_fd, write_fd = os.pipe()
        try:
            self.assertTrue(terminal.answer(write_fd, terminal.active()))
            self.assertEqual(os.read(read_fd, 100), b'\r')
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_completed_spinner_diamond_does_not_own_input(self):
        terminal = self.terminal()
        terminal.feed('◆ Sandbox ready. (2m 11s)\r\n│\r\n'.encode())
        self.assertIsNone(terminal.active())
        terminal.feed('◇ OneCLI vault ready. (29s)\r\n│\r\n'.encode())
        self.assertIsNone(terminal.active())
        terminal.feed('◆ Choose a mode?\r\n│ ● Standard setup\r\n└\r\n'.encode())
        self.assertEqual(terminal.active()[0], 'Choose a mode?')
        terminal.feed('◇ Choose a mode?\r\n│ Standard setup\r\n'.encode())
        self.assertIsNone(terminal.active())

    def test_unknown_prompt_stops_without_supplying_input(self):
        with self.assertRaises(wizard.Failure) as caught:
            self.run_fixture(self.terminal(), 'unknown')
        self.assertEqual(caught.exception.phase, 'prompt')

    def test_cancel_and_zero_exit_never_pass(self):
        for mode in ['cancel', 'zero']:
            with self.subTest(mode=mode), self.assertRaises(wizard.Failure):
                self.run_fixture(self.terminal(), mode)

    def test_echo_or_chat_child_error_never_proves_reply(self):
        for mode in ['echo', 'error']:
            with self.subTest(mode=mode), self.assertRaises(wizard.Failure) as caught:
                self.run_fixture(self.terminal(), mode)
            self.assertEqual(caught.exception.phase, 'reply')

    def test_timeout_kills_foreground_descendant_even_when_it_ignores_term(self):
        with self.assertRaises(wizard.Failure) as caught:
            self.run_fixture(self.terminal(timeout=0.8), 'timeout')
        self.assertEqual(caught.exception.code, 124)
        pid = int((self.root / 'descendant.pid').read_text())
        probe = subprocess.run(['ps', '-p', str(pid), '-o', 'stat='], capture_output=True, text=True)
        self.assertTrue(probe.returncode != 0 or probe.stdout.strip().startswith('Z'), probe.stdout)

    def test_missing_earlier_required_prompt_cannot_skip_forward(self):
        terminal = self.terminal()
        terminal.feed('◆ Another message?\r\n│ \r\n└\r\n'.encode())
        with self.assertRaises(wizard.Failure) as caught:
            terminal.answer(-1, terminal.active())
        self.assertEqual(caught.exception.phase, 'proof')

    def test_inherited_product_presets_are_removed_from_child_environment(self):
        from unittest.mock import patch
        with patch.dict(os.environ, {'NANOCLAW_SKIP': 'service,verify', 'ANTHROPIC_API_KEY': 'private', 'GITHUB_TOKEN': 'private', 'NANOCLAW_DISPLAY_NAME': 'preset'}):
            env = wizard.child_environment()
        self.assertFalse(any(key.startswith('NANOCLAW_') or key in ('ANTHROPIC_API_KEY', 'GITHUB_TOKEN') for key in env))


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='nc-wizard-proof-', dir='/tmp')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.steps = self.root / 'logs/setup-steps'
        self.steps.mkdir(parents=True)
        self.scenario = json.loads((SKILL / 'scenarios/fresh-cli.json').read_text())
        self.key = self.root / 'key'
        self.secret = 'sk-ant-api03-FAKE_CREDENTIAL_abcdefghijklmnopqrstuvwxyz012345'
        self.key.write_text(self.secret)
        self.key.chmod(0o600)
        self.result = {'schema_version': 1, 'mode': 'wizard', 'run_id': 'regression123', 'commit': 'a'*40,
                       'status': 'pass', 'exit_code': 0, 'wizard_completed': True, 'retained_reply_verified': True,
                       'provider': 'claude', 'auth_method': 'api', 'auth_source_commit': 'a'*40,
                       'requested_gateway': 'onecli', 'gateway': 'onecli', 'gateway_seam': False,
                       'service': {'type': 'systemd-user', 'checkout_verified': True, 'socket_connected': True}}
        self.progress = self.root / 'logs/setup.log'
        lines = ['## today · setup:auto started', '  invocation: nanoclaw.sh']
        for index, name in enumerate(self.scenario['required_steps'], 1):
            lines += [f'=== [today] {name} [1s] → success ===', f'  raw: logs/setup-steps/{index:02d}-{name}.log', '']
            path = self.steps / f'{index:02d}-{name}.log'
            if name == 'verify':
                content = self.block('VERIFY', {**self.scenario['verify'], 'REGISTERED_GROUPS': '1'})
            elif name == 'service':
                content = self.block('SETUP_SERVICE', {'STATUS': 'success', 'SERVICE_LOADED': 'true', 'SERVICE_TYPE': 'systemd-user', 'PROJECT_PATH': str(self.root), 'SERVICE_UNIT': 'nanoclaw-test'})
            elif name == 'timezone':
                content = self.block('TIMEZONE', {'STATUS': 'success', 'RESOLVED_TZ': 'UTC'})
            else:
                content = '# onecli secrets create --value ' + self.secret + '\nSTATUS: success\n'
            path.write_text(content)
        for key, value in self.scenario['required_inputs'].items():
            lines += [f'=== [today] user-input → {key} ===', f'  value: {value}', '']
        lines.append('## today · completed (total 4m)')
        self.progress.write_text('\n'.join(lines) + '\n')
        (self.root / 'logs/nanoclaw.log').write_text('host ready\n')
        (self.root / 'logs/nanoclaw.error.log').write_text('apiToken=' + self.secret + '\n')
        (self.root / '.env').write_text('TZ=UTC\nONECLI_API_KEY=synthetic-gateway-token-12345\n')

    @staticmethod
    def block(name, fields):
        return '=== NANOCLAW SETUP: ' + name + ' ===\n' + ''.join(key + ': ' + str(value) + '\n' for key, value in fields.items()) + '=== END ===\n'

    def test_complete_progression_requires_independent_fields(self):
        verify, service = wizard.check_progress(self.root, self.scenario)
        self.assertEqual(verify['REGISTERED_GROUPS'], '1')
        self.assertEqual(service['PROJECT_PATH'], str(self.root))

    def test_zero_exit_footer_is_not_enough_when_step_skipped_or_failed(self):
        original = self.progress.read_text()
        for status in ['skipped', 'failed', 'aborted']:
            with self.subTest(status=status):
                self.progress.write_text(original.replace('service [1s] → success', 'service [1s] → ' + status))
                with self.assertRaises(wizard.Failure):
                    wizard.check_progress(self.root, self.scenario)

    def test_verification_rejects_zero_groups_wrong_image_and_unloaded_service(self):
        for name, before, after in [('verify','CONFIGURED_CHANNELS: ','CONFIGURED_CHANNELS: telegram'), ('verify','REGISTERED_GROUPS: 1','REGISTERED_GROUPS: 0'), ('verify','IMAGE_SOURCE_ACTUAL: local','IMAGE_SOURCE_ACTUAL: unknown'), ('service','SERVICE_LOADED: true','SERVICE_LOADED: false')]:
            path = next(self.steps.glob('*-' + name + '.log'))
            original = path.read_text()
            with self.subTest(name=name, after=after):
                path.write_text(original.replace(before, after))
                with self.assertRaises(wizard.Failure):
                    wizard.check_progress(self.root, self.scenario)
                path.write_text(original)

    def test_live_service_rejects_lookalike_or_later_script_arguments(self):
        from unittest.mock import patch
        expected = str(self.root/'dist/index.js')
        service = {'SERVICE_TYPE':'systemd-user','SERVICE_UNIT':'nanoclaw-test','NODE_PATH':'/usr/bin/node'}
        response = subprocess.CompletedProcess([],0,'12345\n','')
        for argv in [['/usr/bin/node',expected+'.old'], ['/usr/bin/node','elsewhere.js',expected], ['/usr/bin/python3',expected]]:
            with self.subTest(argv=argv), patch.object(wizard,'process_arguments',return_value=argv), patch.object(wizard.subprocess,'run',return_value=response):
                with self.assertRaises(wizard.Failure) as caught:
                    wizard.verify_live_service(self.root,service)
                self.assertEqual(caught.exception.phase,'service')

    def test_live_service_verifies_owned_nohup_process(self):
        entrypoint = self.root / 'dist/index.js'
        entrypoint.parent.mkdir()
        entrypoint.write_text('import time\ntime.sleep(60)\n')
        wrapper = self.root / 'start-nanoclaw.sh'
        wrapper.write_text('#!/bin/bash\n')
        wrapper.chmod(0o755)
        process = subprocess.Popen([sys.executable, str(entrypoint)])
        (self.root / 'nanoclaw.pid').write_text(str(process.pid) + '\n')
        socket_path = self.root / 'data/cli.sock'
        socket_path.parent.mkdir()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(socket_path))
        listener.listen(1)
        service = {
            'SERVICE_TYPE': 'nohup', 'SERVICE_LOADED': 'true',
            'WRAPPER_PATH': str(wrapper), 'NODE_PATH': sys.executable,
            'PROJECT_PATH': str(self.root),
        }
        try:
            service['WRAPPER_PATH'] = str(self.root / 'other-start.sh')
            with self.assertRaises(wizard.Failure):
                wizard.verify_live_service(self.root, service)
            service['WRAPPER_PATH'] = str(wrapper)
            matched_argv = None
            previous_argv = None
            for _ in range(100):
                argv = wizard.process_arguments(process.pid)
                if (argv == previous_argv and len(argv) >= 2
                        and Path(argv[1]).resolve() == entrypoint.resolve()):
                    matched_argv = argv
                    break
                previous_argv = argv
                time.sleep(0.01)
            self.assertIsNotNone(matched_argv)
            service['NODE_PATH'] = matched_argv[0]
            live = wizard.verify_live_service(self.root, service)
            self.assertEqual(live['type'], 'nohup')
            self.assertEqual(live['pid'], process.pid)
            (self.root / 'nanoclaw.pid').write_text(str(os.getpid()) + '\n')
            with self.assertRaises(wizard.Failure):
                wizard.verify_live_service(self.root, service)
        finally:
            listener.close()
            process.kill()
            process.wait(timeout=5)

    def test_forged_external_raw_log_reference_is_rejected(self):
        self.progress.write_text(self.progress.read_text().replace('logs/setup-steps/12-verify.log', '/tmp/unrelated.log'))
        with self.assertRaises(wizard.Failure):
            wizard.check_progress(self.root, self.scenario)

    def test_redaction_covers_raw_argv_wrapped_credentials_and_ansi(self):
        redactor = wizard.Redactor([self.secret, 'synthetic-gateway-token-12345'])
        text = '# onecli --value ' + self.secret + '\n' + self.secret[:25] + '\r\n' + self.secret[25:] + '\n' + '\x1b[31m'.join(self.secret) + '\napiToken=synthetic-gateway-token-12345\n'
        clean = redactor.clean(text)
        self.assertNotIn(self.secret, ''.join(clean.split()))
        self.assertNotIn('synthetic-gateway-token-12345', clean)
        self.assertNotIn('sk-ant-', clean)

    def export(self):
        destination = self.root / 'sanitized'
        wizard.export_evidence(
            self.root, destination, None, self.result, self.secret,
            'CONTAINER ID\tNAME\tIMAGE\tSTATE\tSTATUS\nfixture\tnanoclaw-host\tnanoclaw:fixture\trunning\tUp 1 minute\n',
        )
        return destination

    def archive(self, destination):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode='w') as archive:
            for path in destination.rglob('*'):
                if path.is_file():
                    archive.add(path, arcname=str(path.relative_to(destination)))
        out.seek(0)
        return out

    def test_sanitized_export_keeps_raw_product_logs_on_target(self):
        destination = self.export()
        self.assertIn(self.secret, next(self.steps.glob('*-auth.log')).read_text())
        self.assertEqual((destination / 'runtime-logs/nanoclaw.log').read_text(), 'host ready\n')
        self.assertIn('[REDACTED]', (destination / 'runtime-logs/nanoclaw.error.log').read_text())
        self.assertIn('nanoclaw-host', (destination / 'runtime-logs/docker-containers.txt').read_text())
        for path in destination.rglob('*'):
            if path.is_file():
                self.assertNotIn(self.secret, path.read_text())
                self.assertEqual(path.stat().st_mode & 0o077, 0)
        local = self.root / 'collected'
        result = self.root / 'result.json'
        collector.collect(self.archive(destination), local, result, 'a'*40, 'regression123', 0, self.key)
        self.assertEqual(json.loads(result.read_text())['status'], 'pass')

    def test_export_rejects_symlinked_raw_logs(self):
        next(self.steps.glob('*-auth.log')).unlink()
        (self.steps / '05-auth.log').symlink_to(self.key)
        with self.assertRaises(wizard.Failure):
            self.export()
        self.assertFalse((self.root / 'sanitized').exists())

    def test_export_rejects_symlinked_runtime_logs(self):
        (self.root / 'logs/nanoclaw.error.log').unlink()
        (self.root / 'logs/nanoclaw.error.log').symlink_to(self.key)
        with self.assertRaises(wizard.Failure):
            self.export()
        self.assertFalse((self.root / 'sanitized').exists())

    def test_export_rejects_broken_artifact_destination_symlink(self):
        destination = self.root / 'broken-artifacts'
        destination.symlink_to(self.root / 'missing-target')
        with self.assertRaises(wizard.Failure):
            wizard.export_evidence(self.root, destination, None, self.result, self.secret)
        self.assertTrue(destination.is_symlink())

    def test_collector_rejects_stale_run_corruption_and_unredacted_artifacts(self):
        destination = self.export()
        for mode in ['stale', 'corrupt', 'secret']:
            with self.subTest(mode=mode):
                run_id = 'oldrun123' if mode == 'stale' else 'regression123'
                if mode != 'stale':
                    (destination / 'terminal.txt').write_text('changed' if mode == 'corrupt' else self.secret)
                    if mode == 'secret':
                        import hashlib
                        manifest = json.loads((destination / 'manifest.json').read_text())
                        manifest['files']['terminal.txt'] = hashlib.sha256(self.secret.encode()).hexdigest()
                        (destination / 'manifest.json').write_text(json.dumps(manifest))
                with self.assertRaises(ValueError):
                    collector.collect(self.archive(destination), self.root/'local', self.root/'result.json', 'a'*40, run_id, 0, self.key)
                self.assertFalse((self.root/'result.json').exists())

    def test_collector_rejects_unrecognized_claude_authorization_urls(self):
        import hashlib
        destination = self.export()
        urls = [
            'https://claude.ai/oauth/authorize?state=synthetic-state&code_challenge=synthetic-challenge',
            'https://claude.com/cai/oauth/authorize?state=synthetic-state&code_challenge=synthetic-challenge',
        ]
        for url in urls:
            # No known code prompt: export validation must still reject the URL.
            for body in [url, url[:53] + '\r\n  ' + url[53:]]:
                with self.subTest(endpoint=url.split('?')[0], wrapped='\n' in body):
                    (destination / 'terminal.txt').write_text(body)
                    manifest = json.loads((destination / 'manifest.json').read_text())
                    manifest['files']['terminal.txt'] = hashlib.sha256(body.encode()).hexdigest()
                    (destination / 'manifest.json').write_text(json.dumps(manifest))
                    local, result = self.root / 'local', self.root / 'collected-result.json'
                    with self.assertRaises(collector.ValidationError) as caught:
                        collector.collect(self.archive(destination), local, result, 'a'*40, 'regression123', 0, self.key)
                    self.assertEqual(caught.exception.code, 'credential-found')
                    self.assertFalse(local.exists())
                    self.assertFalse(result.exists())

    def test_collector_rejects_archive_traversal(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w') as archive:
            item = tarfile.TarInfo('../escape'); item.size = 1
            archive.addfile(item, io.BytesIO(b'x'))
        data.seek(0)
        with self.assertRaises(ValueError):
            collector.collect(data, self.root/'local', self.root/'result.json', 'a'*40, 'regression123', 0, self.key)

    def test_collector_binds_provider_auth_and_auth_source_commit(self):
        destination = self.export()
        with self.assertRaises(collector.ValidationError) as caught:
            collector.collect(
                self.archive(destination), self.root/'identity-local',
                self.root/'identity-result.json', 'a'*40, 'regression123', 0,
                self.key, 'claude', 'api', 'b'*40,
            )
        self.assertEqual(caught.exception.code, 'provider-selection-mismatch')

    def test_collector_failed_validation_leaves_destination_retryable(self):
        destination = self.export()
        valid = self.archive(destination).getvalue()
        (destination / 'terminal.txt').write_text('changed after manifest')
        local = self.root / 'retry-local'
        result = self.root / 'retry-result.json'
        with self.assertRaises(collector.ValidationError) as caught:
            collector.collect(self.archive(destination), local, result, 'a'*40, 'regression123', 0, self.key)
        self.assertEqual(caught.exception.code, 'checksum-mismatch')
        self.assertFalse(local.exists())
        collector.collect(io.BytesIO(valid), local, result, 'a'*40, 'regression123', 0, self.key)
        self.assertEqual(json.loads(result.read_text())['status'], 'pass')

    def test_collector_rejects_broken_destination_symlink(self):
        local = self.root / 'local-link'
        local.symlink_to(self.root / 'missing-target')
        with self.assertRaises(collector.ValidationError) as caught:
            collector.collect(io.BytesIO(b''), local, self.root/'result.json', 'a'*40, 'regression123', 0, self.key)
        self.assertEqual(caught.exception.code, 'destination-exists')

    def test_container_status_does_not_echo_docker_errors(self):
        from unittest.mock import patch
        failed = subprocess.CompletedProcess([], 1, '', self.secret)
        with patch.object(wizard.subprocess, 'run', return_value=failed):
            status = wizard.collect_container_status()
        self.assertIn('exit code 1', status)
        self.assertNotIn(self.secret, status)

    def test_collector_cli_reports_safe_actionable_validation_code(self):
        destination = self.export()
        (destination / 'terminal.txt').write_text('changed after manifest')
        archive = self.archive(destination).read()
        run = subprocess.run(
            [sys.executable, str(SKILL / 'scripts/collect-wizard.py'),
             '--artifacts-dir', str(self.root / 'cli-local'),
             '--result-file', str(self.root / 'cli-result.json'),
             '--commit', 'a' * 40, '--run-id', 'regression123', '--exit-code', '0',
             '--key-file', str(self.key)],
            input=archive, capture_output=True, timeout=10,
        )
        self.assertEqual(run.returncode, 74)
        self.assertEqual(run.stderr.decode(), '[e2e-wizard] artifact validation failed: checksum-mismatch\n')

        malicious = io.BytesIO()
        with tarfile.open(fileobj=malicious, mode='w') as archive_file:
            item = tarfile.TarInfo('../' + self.secret)
            item.size = 1
            archive_file.addfile(item, io.BytesIO(b'x'))
        run = subprocess.run(
            [sys.executable, str(SKILL / 'scripts/collect-wizard.py'),
             '--artifacts-dir', str(self.root / 'malicious-local'),
             '--result-file', str(self.root / 'malicious-result.json'),
             '--commit', 'a' * 40, '--run-id', 'regression123', '--exit-code', '0',
             '--key-file', str(self.key)],
            input=malicious.getvalue(), capture_output=True, timeout=10,
        )
        self.assertEqual(run.returncode, 74)
        self.assertEqual(run.stderr.decode(), '[e2e-wizard] artifact validation failed: unsafe-archive-member\n')
        self.assertNotIn(self.secret, run.stderr.decode())

    def test_direct_result_also_redacts_generated_gateway_credentials(self):
        from unittest.mock import patch
        generated = 'synthetic-gateway-token-12345'
        self.progress.unlink()
        (self.root/'.env').unlink()
        (self.root/'nanoclaw.sh').write_text('# fixture')
        (self.root/'package.json').write_text('{"name":"nanoclaw"}')
        def wizard_failure(root):
            (root/'.env').write_text('ONECLI_API_KEY=' + generated + '\n')
            raise wizard.Failure('prompt', 'Unknown active wizard prompt: ' + generated)
        result = self.root/'direct-result.json'
        artifacts = self.root/'failure-artifacts'
        response = subprocess.CompletedProcess([], 0)
        with patch.object(wizard.os, 'getuid', return_value=1000), \
                patch.object(wizard.subprocess, 'run', return_value=response), \
                patch.object(wizard.subprocess, 'check_output', return_value='a'*40), \
                patch.object(wizard, 'selected_auth', return_value=(CLAUDE_SELECTED, CLAUDE_API)), \
                patch.object(wizard.WizardTerminal, 'run', side_effect=wizard_failure):
            rc = wizard.main(['--root',str(self.root),'--provider','claude','--auth-method','api',
                              '--credential-file',str(self.key),
                              '--result-file',str(result),'--artifacts-dir',str(artifacts)])
        self.assertNotEqual(rc, 0)
        for path in (result, artifacts/'result.json'):
            text = path.read_text()
            self.assertNotIn(generated, text)
            self.assertNotIn(self.secret, text)
            self.assertIn('[REDACTED]', json.loads(text)['error'])

    def test_preflight_invalidates_existing_pass_without_running_wizard(self):
        result = self.root / 'old-result.json'
        result.write_text('{"status":"pass"}')
        rc = wizard.main(['--root',str(self.root),'--provider','claude','--auth-method','api',
                          '--credential-file',str(self.key),'--result-file',str(result),
                          '--artifacts-dir',str(self.root/'preflight-artifacts')])
        self.assertNotEqual(rc, 0)
        self.assertEqual(json.loads(result.read_text())['status'], 'failed')


    def test_collector_binds_the_requested_gateway(self):
        self.result.update(requested_gateway='iron-proxy', gateway='iron-proxy', gateway_seam=True)
        destination = self.export()
        for gateway, expected in (('onecli', 'gateway-mismatch'), ('iron-proxy', None)):
            with self.subTest(gateway=gateway):
                local, result = self.root / ('local-' + gateway), self.root / ('result-' + gateway + '.json')
                if expected:
                    with self.assertRaises(collector.ValidationError) as caught:
                        collector.collect(self.archive(destination), local, result, 'a'*40, 'regression123', 0,
                                          self.key, gateway=gateway)
                    self.assertEqual(caught.exception.code, expected)
                    self.assertFalse(local.exists())
                else:
                    collector.collect(self.archive(destination), local, result, 'a'*40, 'regression123', 0,
                                      self.key, gateway=gateway)
                    self.assertEqual(json.loads(result.read_text())['gateway'], 'iron-proxy')
        # A pass that never proved the installed kind, or Iron without the seam, is not a pass.
        for broken in ({'gateway': None}, {'gateway_seam': False}):
            with self.subTest(broken=broken):
                self.result.update({'requested_gateway': 'iron-proxy', 'gateway': 'iron-proxy', 'gateway_seam': True, **broken})
                shutil.rmtree(self.root / 'sanitized')
                destination = self.export()
                with self.assertRaises(collector.ValidationError) as caught:
                    collector.collect(self.archive(destination), self.root / 'broken-local',
                                      self.root / 'broken-result.json', 'a'*40, 'regression123', 0,
                                      self.key, gateway='iron-proxy')
                self.assertEqual(caught.exception.code, 'gateway-mismatch')

    def test_collector_accepts_the_runner_retained_agent_receipt_for_codex(self):
        receipt = {'auth_method': 'device', 'personal_auth_absent_before_wizard': True,
                   'personal_auth_absent_after_wizard': True, 'device_handoff_observed': True,
                   'retained_agent': wizard_like_retained('codex'), 'vault': {'gateway': 'onecli'}}
        self.result.update(provider='codex', auth_method='device', codex_target_receipt=receipt,
                           provider_payload_receipt={'commit': 'a'*40, 'paths': {'setup/providers/codex.ts': 'x'},
                                                     'file_count': 1, 'combined_sha256': 'x'})
        destination = self.export()
        local, result = self.root / 'codex-local', self.root / 'codex-result.json'
        collector.collect(self.archive(destination), local, result, 'a'*40, 'regression123', 0, None,
                          'codex', 'device', 'a'*40)
        self.assertEqual(json.loads(result.read_text())['status'], 'pass')
        for broken in ({'provider': 'claude'}, {'group_count': 2}, {'effective_providers': ['claude']},
                       {'verified_via': 'guess'}):
            with self.subTest(broken=broken):
                receipt['retained_agent'] = {**wizard_like_retained('codex'), **broken}
                shutil.rmtree(self.root / 'sanitized')
                destination = self.export()
                with self.assertRaises(collector.ValidationError) as caught:
                    collector.collect(self.archive(destination), self.root / 'broken', self.root / 'broken.json',
                                      'a'*40, 'regression123', 0, None, 'codex', 'device', 'a'*40)
                self.assertEqual(caught.exception.code, 'acceptance-evidence-missing')

    def test_iron_control_environment_values_are_private(self):
        iron = self.root / 'data/session-materials/iron-control'
        iron.mkdir(parents=True)
        (iron / 'control.env').write_text('IRON_CONTROL_INITIAL_API_KEY=synthetic-iron-control-key-9876\n'
                                          'IRON_CONTROL_AR_ENCRYPTION_PRIMARY_KEY=synthetic-encryption-key-5432\n'
                                          'SECRET_KEY_BASE=synthetic-key-base-2468\nPORT=10257\n')
        values = wizard.private_values(self.root, self.secret)
        for private in ('synthetic-iron-control-key-9876', 'synthetic-encryption-key-5432', 'synthetic-key-base-2468'):
            self.assertIn(private, values)
        self.assertNotIn('10257', values)


def wizard_like_retained(provider):
    return {'group_count': 1, 'provider': provider, 'configured_provider': provider, 'session_providers': [None],
            'effective_providers': [provider], 'verified_via': 'ncl and exact installed resolveProviderName'}


class GatewaySeamTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='nc-wizard-seam-', dir='/tmp')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.scenario = json.loads((SKILL / 'scenarios/fresh-cli.json').read_text())

    def test_seam_scenario_drops_the_onecli_step_and_claude_auth_only(self):
        claude = wizard.seam_scenario(json.loads(json.dumps(self.scenario)), 'claude')
        self.assertNotIn('onecli', claude['required_steps'])
        self.assertNotIn('auth', claude['required_steps'])
        for provider in ('opencode', 'codex'):
            adapted = wizard.seam_scenario(json.loads(json.dumps(self.scenario)), provider)
            self.assertNotIn('onecli', adapted['required_steps'])
            self.assertIn('auth', adapted['required_steps'])
        self.assertIn('verify', claude['required_steps'])
        subscription = json.loads(json.dumps(self.scenario))
        subscription['required_step_statuses'] = {'auth': 'interactive'}
        self.assertEqual(wizard.seam_scenario(subscription, 'claude')['required_step_statuses'], {})

    def test_inspect_gateway_binds_the_stamp_and_reports_mismatches(self):
        self.assertEqual(wizard.inspect_gateway(self.root, 'onecli', False), ('onecli', None))
        installed, problem = wizard.inspect_gateway(self.root, 'iron-proxy', False)
        self.assertEqual(installed, 'onecli')
        self.assertTrue(problem)
        (self.root / '.env').write_text('TZ=UTC\nNANOCLAW_GATEWAY_PROVIDER="iron-proxy"\n')
        self.assertEqual(wizard.inspect_gateway(self.root, 'iron-proxy', True), ('iron-proxy', None))
        installed, problem = wizard.inspect_gateway(self.root, 'onecli', True)
        self.assertEqual(installed, 'iron-proxy')
        self.assertIn('not the requested onecli', problem)
        (self.root / '.env').write_text('TZ=UTC\n')
        installed, problem = wizard.inspect_gateway(self.root, 'iron-proxy', True)
        self.assertIsNone(installed)
        self.assertIn('none', problem)

    def test_local_bin_is_preferred_only_for_pinned_codex_pairing(self):
        from unittest.mock import patch
        local_bin = str(Path.home() / '.local/bin')
        with patch.dict(os.environ, {'PATH': '/usr/bin:/bin:' + local_bin}):
            self.assertEqual(wizard.child_environment()['PATH'], '/usr/bin:/bin:' + local_bin)
            with patch.object(wizard, 'PREFER_LOCAL_BIN', True):
                self.assertEqual(wizard.child_environment()['PATH'], local_bin + ':/usr/bin:/bin')

    def test_pinned_codex_install_checks_the_copy_the_wizard_will_run(self):
        from unittest.mock import patch
        home = self.root / 'home'
        (home / '.local/bin').mkdir(parents=True)
        (home / 'sys').mkdir()
        def fake_cli(path, version):
            path.write_text('#!/bin/sh\necho codex-cli ' + version + '\n')
            path.chmod(0o755)
        fake_cli(home / 'sys/codex', '0.146.0')
        fake_cli(home / '.local/bin/codex', '0.155.1')
        env = {'PATH': str(home / 'sys') + os.pathsep + '/usr/bin:/bin', 'HOME': str(home)}
        calls, real_run = [], subprocess.run
        def fake_run(command, **kwargs):
            if command[:3] == ['npm', 'install', '-g']:
                calls.append(command)
                fake_cli(home / '.local/bin/codex', '0.146.0')
                return subprocess.CompletedProcess(command, 0, '', '')
            return real_run(command, **kwargs)
        with patch.dict(os.environ, env, clear=False), patch.object(wizard.Path, 'home', return_value=home), \
                patch.object(wizard.subprocess, 'run', side_effect=fake_run):
            # A matching copy elsewhere on PATH does not excuse a mismatching ~/.local/bin one.
            receipt = wizard.install_host_codex_cli('0.146.0')
            self.assertTrue(receipt['installed_by_driver'])
            self.assertEqual(receipt['executable'], str(home / '.local/bin/codex'))
            self.assertEqual(len(calls), 1)
            # Once ~/.local/bin holds the pin, nothing is installed again.
            self.assertFalse(wizard.install_host_codex_cli('0.146.0')['installed_by_driver'])
            self.assertEqual(len(calls), 1)

    def test_pinned_codex_cli_comes_from_the_tested_skill(self):
        skill = self.root / '.claude/skills/add-codex'
        skill.mkdir(parents=True)
        (skill / 'SKILL.md').write_text('# Codex\n\n```nc:json-merge into:container/cli-tools.json key:name\n'
                                        '{ "name": "@openai/codex", "version": "0.146.0" }\n```\n')
        self.assertEqual(wizard.pinned_codex_cli(self.root), '0.146.0')
        (skill / 'SKILL.md').write_text('# Codex without a pin\n')
        with self.assertRaises(wizard.Failure):
            wizard.pinned_codex_cli(self.root)

    def test_seam_ref_runs_the_wizard_with_the_gateway_flag(self):
        # Discovery is mocked here; test_provider_options covers reading
        # Claude's picker from the gateway skill's scripts/auth.ts.
        from unittest.mock import patch
        (self.root / 'nanoclaw.sh').write_text('# fixture')
        (self.root / 'package.json').write_text('{"name":"nanoclaw"}')
        (self.root / 'setup/gateways').mkdir(parents=True)
        (self.root / 'setup/gateways/step.ts').write_text('// seam')
        key = self.root / 'key'
        key.write_text('sk-ant-api03-FAKE_CREDENTIAL_abcdefghijklmnopqrstuvwxyz012345')
        key.chmod(0o600)
        commands, scenarios = [], []

        class FakeTerminal:
            def __init__(self, scenario, values, *args, **kwargs):
                scenarios.append(scenario)
                self.private_values, self.choices, self.pre_auth_receipt = [], [], None
                self.handoff_nonce = 'fixture'

            def text(self):
                return ''

            def run(self, root, command=None):
                commands.append(command)
                raise wizard.Failure('wizard', 'stopped after launch', 3)

        result = self.root / 'result.json'
        response = subprocess.CompletedProcess([], 0)
        with patch.object(wizard.os, 'getuid', return_value=1000), \
                patch.object(wizard.subprocess, 'run', return_value=response), \
                patch.object(wizard.subprocess, 'check_output', return_value='a'*40), \
                patch.object(wizard, 'selected_auth', return_value=(CLAUDE_SELECTED, CLAUDE_API)), \
                patch.object(wizard, 'WizardTerminal', FakeTerminal):
            rc = wizard.main(['--root', str(self.root), '--provider', 'claude', '--auth-method', 'api',
                              '--credential-file', str(key), '--gateway', 'iron-proxy',
                              '--result-file', str(result), '--artifacts-dir', str(self.root / 'artifacts')])
        self.assertEqual(rc, 3)
        self.assertEqual(commands, [['bash', 'nanoclaw.sh', '--gateway-provider', 'iron-proxy']])
        self.assertNotIn('onecli', scenarios[0]['required_steps'])
        report = json.loads(result.read_text())
        self.assertEqual((report['requested_gateway'], report['gateway'], report['gateway_seam']),
                         ('iron-proxy', None, True))
        # Without the seam, Iron cannot be requested and OneCLI runs the plain wizard.
        (self.root / 'setup/gateways/step.ts').unlink()
        shutil.rmtree(self.root / 'artifacts')
        with patch.object(wizard.os, 'getuid', return_value=1000), \
                patch.object(wizard.subprocess, 'run', return_value=response), \
                patch.object(wizard.subprocess, 'check_output', return_value='a'*40), \
                patch.object(wizard, 'selected_auth', return_value=(CLAUDE_SELECTED, CLAUDE_API)), \
                patch.object(wizard, 'WizardTerminal', FakeTerminal):
            rc = wizard.main(['--root', str(self.root), '--provider', 'claude', '--auth-method', 'api',
                              '--credential-file', str(key), '--gateway', 'iron-proxy',
                              '--result-file', str(result), '--artifacts-dir', str(self.root / 'artifacts')])
            self.assertEqual(rc, 64)
            self.assertIn('credential-gateway seam', json.loads(result.read_text())['error'])
            shutil.rmtree(self.root / 'artifacts')
            rc = wizard.main(['--root', str(self.root), '--provider', 'claude', '--auth-method', 'api',
                              '--credential-file', str(key),
                              '--result-file', str(result), '--artifacts-dir', str(self.root / 'artifacts')])
        self.assertEqual(rc, 3)
        self.assertEqual(commands[-1], None)
        self.assertIn('onecli', scenarios[-1]['required_steps'])
        self.assertEqual(json.loads(result.read_text())['gateway_seam'], False)


class WizardDriverTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_e2e.DriverTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        providers = self.fixture.checkout/'setup/providers'
        providers.mkdir(parents=True)
        (providers/'index.ts').write_text("import './claude.js';\n")
        (providers/'claude.ts').write_text(
            "registerSetupProvider({value:'claude',label:'Claude',hint:'Anthropic',});\n")
        (self.fixture.checkout/'setup/auto.ts').write_text("""
const method = await brightSelect({message:'How would you like to connect to Claude?',options:[
{value:'api',label:'Paste an Anthropic API key',hint:'pay per use'},
{value:'skip',label:"Skip — I'll connect later",hint:'no replies'},
]});
setupLog.userInput('auth_method', method);
""")
        provider_skill = self.fixture.checkout/'.claude/skills/add-codex'
        provider_skill.mkdir(parents=True)
        (provider_skill/'SKILL.md').write_text("""---
name: add-codex
metadata:
  nanoclaw-provider: codex
  nanoclaw-provider-label: Codex
  nanoclaw-provider-hint: OpenAI account
  nanoclaw-provider-offered: 'true'
---
```nc:copy from-branch:providers
setup/providers/codex.ts
```
""")
        self.fixture.commit = self.fixture.commit_change('provider-aware wizard')
        self.fixture.git('push', 'origin', 'HEAD:main')
        self.fixture.git('switch', '-c', 'providers')
        (providers/'codex.ts').write_text("""
const method = await brightSelect({message:'How would you like to connect Codex?',options:[
{value:'device',label:'ChatGPT device pairing',hint:'URL and code'},
{value:'api',label:'Paste an OpenAI API key',hint:'pay per use'},
{value:'skip',label:"Skip — I'll connect later",hint:'no replies'},
]});
setupLog.userInput('codex_auth_method', method);
""")
        self.payload_commit = self.fixture.commit_change('codex provider payload')
        self.fixture.git('push', 'origin', 'HEAD:providers')
        self.fixture.git('switch', 'main')
        self.fixture.env['MOCK_COMMIT'] = self.fixture.commit
        scripts = self.fixture.root / 'skills/e2e-exe-dev/scripts'
        scripts.mkdir(parents=True)
        for name in ['exe-run.sh','e2e-install.sh']:
            shutil.copy2(self.fixture.skill/name, scripts/name)
        self.fixture.driver = scripts/'exe-run.sh'
        self.wizard_skill = self.fixture.root/'skills/e2e-wizard'
        shutil.copytree(SKILL, self.wizard_skill, ignore=shutil.ignore_patterns('__pycache__'))
        # Fake only the remote wizard process; actual lifecycle, SSH transport,
        # archive creation and local evidence validator remain exercised.
        (self.wizard_skill/'scripts/wizard-install.sh').write_text("""#!/usr/bin/env bash
set -euo pipefail
python3 - "$@" <<'PY'
import hashlib,json,os,pathlib,subprocess,sys
root=pathlib.Path.cwd();dest=root/'logs/e2e-wizard';dest.mkdir(parents=True)
flags=[a for a in sys.argv[1:] if a in ('--supervised-human-auth',)]
pairs=[a for a in sys.argv[1:] if a not in flags]
options=dict(zip(pairs[::2],pairs[1::2]))
rc=int(os.environ.get('MOCK_INSTALL_RC','0'))
gateway=options.get('--gateway','onecli')
observed={'gateway':gateway,'supervised':'--supervised-human-auth' in flags,'credential':options.get('--credential-file')}
(pathlib.Path.home()/'wizard-observed.json').write_text(json.dumps(observed))
if observed['supervised']:
 import time
 handoff=pathlib.Path.home()/'.nanoclaw-e2e/auth-handoffs'/options['--run-id']
 handoff.mkdir(parents=True,mode=0o700)
 (handoff/'request.json').write_text(json.dumps({'run_id':options['--run-id'],'nonce':'fixture','user_code':'ABCD-EFGH','verification_url':'https://auth.openai.com/codex/device'}))
 time.sleep(1.5)
result={'schema_version':1,'mode':'wizard','run_id':options['--run-id'],
 'commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
 'status':'failed' if rc else 'pass','exit_code':rc,'wizard_completed':True,
 'retained_reply_verified':True,'provider':options['--provider'],'auth_method':options['--auth-method'],
 'auth_source_commit':options['--expected-auth-source-commit'],
 'requested_gateway':gateway,'gateway':os.environ.get('MOCK_WRONG_GATEWAY') or gateway,'gateway_seam':gateway=='iron-proxy',
 'service':{'checkout_verified':True,'socket_connected':True}}
if result['provider']=='codex':
 result['provider_payload_receipt']={'commit':result['auth_source_commit'],'paths':{'setup/providers/codex.ts':'fixture'},'file_count':1,'combined_sha256':'fixture'}
if (result['provider'],result['auth_method'])==('codex','device'):
 result['codex_target_receipt']={'auth_method':'device','personal_auth_absent_before_wizard':True,'personal_auth_absent_after_wizard':True,'device_handoff_observed':True,'retained_agent':{'group_count':1,'provider':'codex','configured_provider':'codex','session_providers':[None],'effective_providers':['codex'],'verified_via':'ncl and exact installed resolveProviderName'},'vault':{'gateway':gateway}}
if result['provider']=='codex': result['payload_kind']='branch'; result['payload_commit']=options.get('--expected-payload-commit')
files={'terminal.txt':'sanitized output','choices.json':'[]','setup-logs/setup.log':'completed', 'result.json':json.dumps(result)}
if result['provider']=='codex': files['provider-payload-receipt.json']=json.dumps(result['provider_payload_receipt'])
if result.get('codex_target_receipt'): files['codex-target-receipt.json']=json.dumps(result['codex_target_receipt'])
manifest={'schema_version':1,'run_id':options['--run-id'],'sanitized':True,'files':{}}
for name,content in files.items():
 path=dest/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(content)
 manifest['files'][name]=hashlib.sha256(content.encode()).hexdigest()
if os.environ.get('MOCK_CORRUPT_EXPORT'): manifest['files']['terminal.txt']='bad'
(dest/'manifest.json').write_text(json.dumps(manifest))
PY
exit "${MOCK_INSTALL_RC:-0}"
""")
        self.result = self.fixture.root/'result.json'

    def run_driver(self, *args):
        return self.fixture.run_driver('--interactive','--provider','claude','--auth-method','api',
                                       '--result-file',str(self.result),*args)

    def test_success_exports_evidence_before_opt_in_removal(self):
        run=self.run_driver('--rm')
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(json.loads(self.result.read_text())['mode'],'wizard')
        self.assertTrue(Path(str(self.result)+'.artifacts/terminal.txt').is_file())
        self.assertTrue(Path(str(self.result)+'.artifacts/teardown-receipt.json').is_file())
        calls=self.fixture.calls()
        export=next(i for i,c in enumerate(calls) if c[0]!='exe.dev' and 'tar -C ~/nanoclaw/logs/e2e-wizard' in ' '.join(c))
        removal=next(i for i,c in enumerate(calls) if c[:2]==['exe.dev','rm'])
        self.assertLess(export,removal)
        self.assertFalse((self.fixture.vm/'observed.json').exists(), 'headless installer ran')

    def test_gateway_is_forwarded_to_the_wizard_and_bound_into_result(self):
        run = self.run_driver('--gateway', 'iron-proxy', '--rm')
        self.assertEqual(run.returncode, 0, run.stderr)
        observed = json.loads((self.fixture.vm / 'wizard-observed.json').read_text())
        self.assertEqual(observed['gateway'], 'iron-proxy')
        self.assertFalse(observed['supervised'])
        result = json.loads(self.result.read_text())
        self.assertEqual((result['requested_gateway'], result['gateway'], result['gateway_seam']),
                         ('iron-proxy', 'iron-proxy', True))
        self.assertIn('gateway=iron-proxy (wizard)', run.stdout)
        # Default runs still bind OneCLI without any flag.
        shutil.rmtree(str(self.result) + '.artifacts')
        shutil.rmtree(self.fixture.vm / 'nanoclaw')  # a real run gets a fresh VM
        run = self.run_driver()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(self.result.read_text())['gateway'], 'onecli')

    def test_wizard_ignores_the_environment_default_base(self):
        self.fixture.env['NANOCLAW_E2E_BASE'] = 'base-vm'
        run = self.run_driver('--rm')
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('ignoring NANOCLAW_E2E_BASE', run.stderr)
        self.assertFalse(any(call[:2] == ['exe.dev', 'cp'] for call in self.fixture.calls()))
        self.assertEqual(json.loads(self.result.read_text())['mode'], 'wizard')

    def test_wizard_gateway_mismatch_blocks_export_and_keeps_the_vm(self):
        self.fixture.env['MOCK_WRONG_GATEWAY'] = 'onecli'
        run = self.run_driver('--gateway', 'iron-proxy', '--rm')
        self.assertEqual(run.returncode, 74, run.stderr)
        self.assertEqual(json.loads(self.result.read_text())['status'], 'failed')
        self.fixture.assert_retained()

    def test_supervised_codex_device_pairing_relays_the_request_privately(self):
        run = self.fixture.run_script(
            self.fixture.driver, '--name', 'test-vm', '--interactive', '--result-file', str(self.result),
            '--provider', 'codex', '--auth-method', 'device', '--payload-ref', 'origin/providers',
            '--gateway', 'iron-proxy', '--supervised-human-auth', '--rm',
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        observed = json.loads((self.fixture.vm / 'wizard-observed.json').read_text())
        self.assertTrue(observed['supervised'])
        self.assertIsNone(observed['credential'])
        self.assertFalse((self.fixture.vm / '.nanoclaw-e2e/credential').exists())
        self.assertFalse(any('cat > ~/.nanoclaw-e2e/credential' in ' '.join(call) for call in self.fixture.calls()))
        handoff = Path(str(self.result) + '.handoff')
        self.assertTrue(handoff.is_file())
        self.assertEqual(handoff.stat().st_mode & 0o077, 0)
        self.assertEqual(json.loads(handoff.read_text())['user_code'], 'ABCD-EFGH')
        self.assertIn(str(handoff), run.stderr)
        self.assertNotIn('ABCD-EFGH', run.stdout + run.stderr)
        result = json.loads(self.result.read_text())
        self.assertEqual(result['gateway'], 'iron-proxy')
        # The branch-owned payload is pinned by the commit selected before provisioning.
        self.assertEqual(result['payload_commit'], self.payload_commit)
        self.assertIn("--expected-payload-commit '" + self.payload_commit + "'",
                      ' '.join(' '.join(call) for call in self.fixture.calls()))
        shutil.rmtree(str(self.result) + '.artifacts')
        # A credential file contradicts a human handoff; Claude's code return is Proxmox/direct only.
        for args in (('--credential-file', str(self.fixture.key)), ('--provider', 'claude', '--auth-method', 'subscription')):
            with self.subTest(args=args):
                run = self.fixture.run_script(
                    self.fixture.driver, '--name', 'test-vm', '--interactive', '--result-file', str(self.result),
                    '--provider', 'codex', '--auth-method', 'device', '--supervised-human-auth', *args,
                )
                self.assertNotEqual(run.returncode, 0)
        # Without --supervised-human-auth a handoff method never reaches a VM.
        calls_before = len(self.fixture.calls())
        run = self.fixture.run_script(
            self.fixture.driver, '--name', 'test-vm', '--interactive', '--result-file', str(self.result),
            '--provider', 'codex', '--auth-method', 'device', '--payload-ref', 'origin/providers',
        )
        self.assertEqual(run.returncode, 64, run.stderr)
        self.assertIn('supervised-human-auth', run.stderr)
        self.assertEqual(len(self.fixture.calls()), calls_before)

    def test_installable_provider_uses_exact_payload_auth_source(self):
        self.fixture.key.write_text('sk-fake-openai-private-fixture')
        run = self.run_driver('--provider', 'codex', '--auth-method', 'api',
                              '--payload-ref', 'origin/providers')
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(self.result.read_text())
        self.assertEqual(result['provider'], 'codex')
        self.assertEqual(result['auth_method'], 'api')
        self.assertEqual(result['auth_source_commit'], self.payload_commit)

    def test_failed_wizard_is_retained_with_sanitized_result(self):
        self.fixture.env['MOCK_INSTALL_RC']='2'
        run=self.run_driver('--rm')
        self.assertEqual(run.returncode,2,run.stderr)
        self.assertEqual(json.loads(self.result.read_text())['status'],'failed')
        self.fixture.assert_retained()

    def test_failed_artifact_validation_never_exports_pass_or_removes_vm(self):
        self.fixture.env['MOCK_CORRUPT_EXPORT']='1'
        run=self.run_driver('--rm')
        self.assertEqual(run.returncode,74,run.stderr)
        self.assertEqual(json.loads(self.result.read_text())['status'],'failed')
        self.fixture.assert_retained()

    def test_wizard_refuses_cached_install_or_missing_bundle_before_vm_creation(self):
        run=self.run_driver('--base','already-installed')
        self.assertNotEqual(run.returncode,0)
        self.assertEqual(self.fixture.calls(),[])
        (self.wizard_skill/'scenarios/fresh-cli.json').unlink()
        run=self.run_driver()
        self.assertNotEqual(run.returncode,0)
        self.assertEqual(self.fixture.calls(),[])


if __name__ == '__main__':
    unittest.main()
