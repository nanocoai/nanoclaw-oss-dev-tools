# Troubleshooting

| Symptom | Look at | Likely cause |
|---|---|---|
| `setup.sh failed` | `logs/e2e/bootstrap.log` | apt/NodeSource unreachable, or `corepack enable` needed sudo and none was passwordless |
| `docker socket still not accessible under sg docker` | `id -nG`, `ls -l /var/run/docker.sock` | daemon not started; run `sudo systemctl start docker` and re-run |
| `onecli install failed` / `could_not_resolve_api_host` | `logs/e2e/onecli.log`, `logs/setup.log` | `onecli.sh` or GitHub releases blocked; `docker compose` missing from the Docker install |
| `auth --check reported failed` | `onecli secrets list` on the VM | gateway not healthy on port 10254 |
| `container step failed` | `logs/e2e/container.log` | Docker Hub pull blocked, or the smoke test failed inside the image |
| exit `3` (no `data/cli.sock`) | `logs/nanoclaw.error.log` | host crashed at start — read the first ERROR; the upgrade tripwire is not it (`service` stamped the marker) |
| exit `2` with an auth-error reply | the reply text in `logs/e2e/ping.out` | wrong or expired key in the vault; `onecli secrets` to fix, then re-run (auth step short-circuits, so delete the bad secret first). With Iron, an OAuth token stored as an API key shows the same symptom; use `--auth-method oauth` |
| `invalid gateway` (exit `64`) | the `--gateway` value or `NANOCLAW_E2E_GATEWAY` in your shell | only `onecli` and `iron-proxy` exist; nothing was created |
| `supports claude only` / `supervised-human-auth` (exit `1`/`64`) | the `--provider`/`--auth-method` pair | headless runs drive Claude only; other providers need `--interactive`, and Codex `device` also `--supervised-human-auth`; nothing was created |
| `device pairing requested` in the driver output | `<result-file>.handoff` (private, `0600`) | Codex is waiting for you: open the link and enter the code within the wizard's 10-minute handoff window |
| `result-identity-mismatch` on export after a green install | `logs/e2e/result.json` `gateway` on the VM vs. the driver's `--gateway` | the installer ran another gateway than requested (an inherited setting on a base VM, or a stale installer copy); the VM is kept |
| exit `2`, `ping reply is NanoClaw's failure notice` | `logs/e2e/ping.out`, `logs/e2e/failure-notices.new`, `logs/nanoclaw.log` around the ping | the agent run failed and the runner sent its notice instead of a reply: usually a bad credential in the gateway (a provider error text is marked the same way), else read the container error in the log |
| exit `1`/`66`, `empty or an unfilled placeholder` / `expected sk-ant-...` | the credential file you selected (do not paste it anywhere) | the file is a template or holds something other than an Anthropic API key (`sk-ant-api…`) or OAuth token (`sk-ant-oat…`); fill it or pass the right `--credential-file`; nothing was created, except with `--base` or a remote OneCLI vault (`NANOCLAW_ONECLI_API_HOST`), where the installer rejects it after the VM exists |
| exit `2`, no reply at all | `logs/nanoclaw.log` around the ping timestamp, `bin/ncl sessions list` | container failed to spawn (OneCLI "not applied"), or the agent errored — container logs are gone after exit, so check the outbound DB: `pnpm exec tsx scripts/q.ts data/v2-sessions/<group>/<session>/outbound.db "select * from messages_out"` |
| `verify reported failed` after a green ping | the `SERVICE:` / `CREDENTIALS:` / `REGISTERED_GROUPS:` fields | agent deleted (`KEEP_AGENT=0`); or `SERVICE: not_found` on a nohup-started host — see the nohup entry in [gotchas](gotchas.md) |
| `snapshot … creation was not confirmed` / `NAME creation was not confirmed` | the lobby response right above it | name taken, malformed response, or copy source/destination mismatch — check before retrying |
