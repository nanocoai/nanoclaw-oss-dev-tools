# Gotchas (each one cost a wrong assumption)

- **`sh` on PATH may not be the system shell.** exe.dev images since
  2026-09-09 put `/exe.dev/bin` first on PATH with their own `sh`, whose
  builtin `lsof` always exits 0. NanoClaw's setup pipes downloaded installers
  into `sh` (`setup/onecli.ts`, `setup/install-docker.sh`), so the OneCLI
  installer's port probe reported every port as busy — `Port 5432 is already
  in use (probably a local PostgreSQL)` with nothing listening, and the same
  for `POSTGRES_PORT=5433`. The installer now drops the directory holding a
  foreign `sh` from PATH before the first step (it prints a `note:` line) and
  stops when no system shell exists at `/bin/sh` or `/usr/bin/sh`. The
  product-side fix pins `/bin/sh` in those steps.
- **The wizard is not headless.** `pnpm run setup:auto` prompts for start
  mode, existing-install action and OneCLI reuse with no env bypass, and
  `nanoclaw.sh` reads its root warning from `/dev/tty`. Only the step runner
  (`setup/index.ts --step`) is prompt-free — that's why the installer is
  built on it and never touches `nanoclaw.sh`/`setup:auto`.
- **No user systemd ⇒ nothing starts.** `setupNohupFallback` writes
  `start-nanoclaw.sh` and reports `SERVICE_LOADED: false`; it does not run
  it. The installer starts it. exe.dev VMs are exactly this shape: systemd
  is PID 1 but `systemctl --user` fails ("Failed to connect to bus"), so
  `service` falls back to nohup. `verify.ts` used to check `nanoclaw.pid`
  only when there was no systemd at all and reported `SERVICE: not_found`
  here. The live-tested SHA in [compatibility evidence](compatibility-evidence.md) fixes this by checking the PID file whenever
  no service is found; older NanoClaw refs may still have the limitation.
- **A non-interactive SSH shell has no `~/.local/bin` on PATH** — `pnpm`,
  `node`, `onecli` all live there. Prefix ad-hoc commands on the VM with
  `export PATH="$HOME/.local/bin:$PATH"`; the installer does this itself.
- **Treat the token as exposed once it has been in any log.** The installer
  redacts `--value` in its own output, but the OAuth token is long-lived:
  rotate it (revoke, `claude setup-token`) after a run whose logs left the
  machine, and re-seed base VMs with `NANOCLAW_E2E_FORCE_AUTH=1`.
- **Keep the agent, or `verify` fails.** The wizard deletes its `ping_test`
  group after the ping (`scripts/delete-cli-agent.ts`) *before* running
  `verify`, which then relies on a channel deferring its wiring. With no
  channel configured that's `registeredGroups: 0` → `failed`. The installer
  keeps `e2e-agent` (set `NANOCLAW_E2E_KEEP_AGENT=0` to delete it after the
  ping; expect `verify` to fail then).
- **The vault is not optional.** Spawn refuses without a gateway
  contribution (`src/gateway-providers/onecli.ts`: "refusing to spawn
  container without credentials"), and `onecli` is the only provider in
  trunk. There is no API-key-in-env shortcut.
- **Docker is the only driver.** `src/drivers/index.ts` ships `docker` alone;
  `NANOCLAW_RUNTIME_DRIVER` set to anything else throws at startup.
- **First container boot is 30–60 s** after the ping is sent; `chat.ts`
  waits up to 120 s and the installer wraps it in `timeout 150`.
- **`GITHUB_TOKEN` in the environment counts as a configured channel** in
  `verify.ts` (`has()` reads `process.env`). The installer unsets it so the
  report describes the install, not the shell.
- **Egress the VM must have:** `deb.nodesource.com`, `get.docker.com`,
  `onecli.sh`, `github.com` (OneCLI CLI release tarball), Docker Hub (base
  image), `api.anthropic.com`. exe.dev VMs have a full network stack; locked-
  down runners do not.
- **The key is on argv for one process.** `auth --create --value` is how
  `setup/auth.ts` accepts it (it then `execFileSync`s `onecli`, no shell), so
  it is visible to `ps` on the VM for that step. Fine for a disposable VM;
  use `NANOCLAW_ONECLI_API_HOST` with a pre-seeded remote vault if not.
- **Don't synthesize the VM hostname.** `new --json` returns `vm_name` and
  `ssh_dest`; the current `cp --json` response uses `name`, `source` and
  `ssh_host`. The driver checks the requested destination name and, for that
  copy format, the source name too. It also accepts the older `vm_name`
  response shape. Modern destinations look like `<name>.exe.xyz`, legacy
  ones like `vm+<name>@vm.exe.xyz`; the driver passes the returned destination
  to SSH. It never falls back to `ls --json` to infer creation success.
- **First contact blocks on the host-key prompt** in a non-interactive
  shell with nothing visible. Every VM connection in the driver carries
  `-o StrictHostKeyChecking=accept-new`.
- **The lobby is not a shell.** `scp`/`sftp`/commands against `exe.dev`
  fail; files go to the VM destination, and the driver uses
  `ssh <vm> 'cat > file' < local` (exe.dev's documented scp-less path).
- **exe.dev `--setup-script` is capped at 10 KiB** and runs at first boot,
  before you can hand it a secret safely. The driver therefore SSHes in after
  boot instead — no size limit, secrets over stdin.
