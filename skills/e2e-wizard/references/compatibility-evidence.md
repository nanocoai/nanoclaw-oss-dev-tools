# e2e-wizard compatibility evidence

Dated live runs of the public-wizard harness. Read this when checking which
NanoClaw refs, providers and gateways passed live, or when a failure looks
like one already seen. It is a record, not a procedure.

## Wizard runs

On **2026-09-11**, the fresh public wizard passed on a new unprivileged Debian 13
LXC under Proxmox VE 9.2.18, testing an earlier candidate of PR 3767 at exact
commit `705c6b9e627ac36a8b4bbc280e5804c6debf9a25` (see Source contracts in
[SKILL.md](../SKILL.md#source-contracts)).
The wizard built the local image, configured Claude through its OAuth prompt,
completed setup and left one retained terminal agent. That agent answered a
random arithmetic question correctly. Final verification reported success;
the driver independently matched the systemd user service process to the tested
checkout and connected to its CLI socket. The lifecycle and sanitized export
took about 4 minutes 22 seconds, including OS bootstrap.

Merged [PR 3767](https://github.com/nanocoai/nanoclaw/pull/3767) later added
explicit registry tracking refs and directory-collision handling. Those follow-up
paths were outside this run and require their own focused and live evidence.

No product step failed in that run. The service startup printed a nonfatal
missing-`pkttyagent` diagnostic; service identity, inference and final verification
still passed. The test did not supply a product repair. An earlier run stopped
on a driver bug involving a stale spinner diamond; the corrected parser has a
regression and that attempt remained a failure with retained evidence.

On **2026-09-12**, another fresh Ubuntu wizard run exercised NanoClaw
[PR 3768](https://github.com/nanocoai/nanoclaw/pull/3768) at commit
[`8d75571abfcf2486ceeef9b302ddc21ca69955b1`](https://github.com/nanocoai/nanoclaw/commit/8d75571abfcf2486ceeef9b302ddc21ca69955b1).
The retained agent returned the expected computed answer, and the nohup host
kept the same PID and served an admin request after the wizard terminal exited.
That run used a task-only adapter for nohup proof. This harness now performs the
same owned launcher, PID, exact-entrypoint and socket checks directly, with
offline regression coverage. The merged PR later added post-install restart
handling for channel skills; that separate path was not part of the live run.

On **2026-09-22** the gateway-forwarding route ran cells C and D of the
gateway-stack e2e on fresh exe.dev VMs against nanoclaw
`290aa68358f7813e2505d48bcc132f50720f2cca` (#3825) with `--gateway iron-proxy`:

- **C, OpenCode `custom` (`--opencode-provider anthropic`,
  `https://api.anthropic.com/v1`, `anthropic/claude-haiku-4-5-20251001`)**:
  the seam scenario held (`bootstrap → environment → container → auth → mounts
  → service → cli-agent → cleanup-cli-agent → create-terminal-agent` all
  `success`, `.env` stamped `NANOCLAW_GATEWAY_PROVIDER=iron-proxy`, the agent
  container carried `data/gateway-trust/iron-proxy/ca.crt` read-only), Iron's
  audit shows the secrets transform swapping `header:X-Api-Key` on
  `POST /v1/messages`, and Anthropic answered `401 API key is invalid`: the
  shared credential file is a Claude Code OAuth token, not an API key. The
  wizard's own ping accepted the "agent run failed" reply; the retained-agent
  arithmetic check caught it (`phase: reply`, exit 2). Failed, VM
  `nc-stack-c-iron-opencode` retained, sanitized evidence collected.
- **C, second attempt: OpenCode `custom` on an OpenAI-compatible endpoint
  (`https://api.nan.builders/v1`, `openai/glm5.3`, API key file)**: all
  eleven steps `success` in 8 min 15 s on a fresh VM, `gateway: iron-proxy`
  bound from the `.env` stamp, `gateway_trust_mount_observed: true`, the
  retained OpenCode agent answered the arithmetic challenge, the collector
  accepted the archive and `--rm` deleted the VM with a teardown receipt.
  **Pass**: OpenCode through Iron's front proxy to an HTTPS-on-443 model host
  ([nanocoai/nanoclaw#3825](https://github.com/nanocoai/nanoclaw/pull/3825)).
- **D, Codex `device` with `--supervised-human-auth`**: Iron installed, the
  Codex payload (19 files from `providers` @ `a1148a8f`, 3 bundled) installed
  and the image rebuilt, the login reached the device prompt and the driver
  relayed the request privately; nobody was at the browser and the runner
  stopped after its 10-minute handoff window (`phase: timeout`, exit 124).
  exe.dev images already ship a Codex CLI (`/usr/local/bin/codex` 0.155.1),
  so the pinned-CLI install did not run. Failed, VM retained.
- **D, second and third attempts, paired**: the code was entered in time
  (host Codex 0.155.1, then the driver-installed 0.146.0 pin), Codex printed
  `Successfully logged in`, and the payload's `store.save('codex')` failed
  before any Iron Control request ("Couldn't save your Codex credentials to
  the vault"). Root cause, reproduced in one process on the VM: the wizard
  loads `src/provider-contracts` before the Codex payload appends
  `import './codex.js'` to that barrel, so the ESM-cached registry never
  gains Codex's `modelEndpoints` and Iron's adapter throws `Provider codex
  does not declare its subscription endpoint` (the payload swallows the
  message). The same adapter saved both a synthetic and the real 0.146.0
  login file from a fresh process. This is a nanoclaw defect at `290aa683`
  for "install Codex and pair under Iron in one public-wizard run"; OneCLI
  stores the login verbatim and never asks for the endpoint, which is why
  the 09-13 Proxmox pass did not see it. **Failed, product**, VM
  `nc-stack-d-iron-codex` retained. The runner now always pairs with the
  skill's pinned CLI so the login file matches the payload.

Both drivers' SSH sessions stayed open after the guest wizard had exited,
with nothing on the VM holding them; the driver now stops waiting once the
guest's terminal result exists (see `wait_for_wizard` in `exe-run.sh`).

The offline suite runs on Linux and macOS. Those checks qualify
terminal behavior, acceptance rules and simulated lifecycle boundaries. The
distributed interactive exe.dev path has the OpenCode custom-endpoint pass
below. A native macOS wizard install remains unqualified. Headless installation
evidence remains with its own skills.

On **2026-10-01** Claude `oauth` passed the gateway-seam route on fresh exe.dev VMs
against nanoclaw `1778edc0c3a1d3fd3578e24564eac3a4f4407e8d` with both
`--gateway onecli` and `--gateway iron-proxy`; see
[Gateway seam](../SKILL.md#gateway-seam).

## OpenCode custom endpoint

On **2026-09-15**, a fresh exe.dev VM at NanoClaw
[`1100f83f57e0b61b60efabea3ec4f8360535b7b4`](https://github.com/nanocoai/nanoclaw/commit/1100f83f57e0b61b60efabea3ec4f8360535b7b4)
completed the public wizard with an `openai/<model>` id served by a private,
operator-supplied OpenAI-compatible endpoint. All 37 installed provider files
matched the source;
the retained agent answered `11438 * 71` with `812098`, and final product
verification succeeded. The original E2E result remains **failed** because
its provider verifier could not find `pnpm`: bootstrap installed Node and pnpm
under `~/.local/bin` inside the wizard's child shell.

The verifier now restores that tool search path, including npm's global-prefix
fallback, for its own CLI checks. A separate read-only recheck passed against
the retained installation: unchanged payload, selected endpoint/model, effective
OpenCode provider, live nohup process and connected CLI socket. No NanoClaw
repair or original-result rewrite was performed.

A **second fresh exe.dev VM passed the complete corrected harness** at that
same NanoClaw commit on 2026-09-15. Public wizard completion, OneCLI API-key
authentication, all 37 payload files, saved endpoint/model, the retained agent's
effective OpenCode provider, final product verification, the exact nohup process
and CLI socket all passed. The retained agent answered `15832 * 47` with
`744104`. The wizard took about 5 minutes 57 seconds; 20 sanitized artifacts
passed checksum, run-identity and credential checks. Both attempts were retained.
This qualifies custom OpenAI-compatible OpenCode on exe.dev; other OpenCode
backends and the Proxmox/Windows launchers still have offline-only coverage.
