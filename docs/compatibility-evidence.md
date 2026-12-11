# Compatibility evidence

Dated records of live runs and validation for the skills in this repository.
The [skill catalog](skills-catalog.md) says what each skill does and needs; this
page keeps the history behind its claims. Each record is an exact-configuration
result, not a blanket compatibility claim. Skill-specific run logs also live in
[e2e-exe-dev](../skills/e2e-exe-dev/references/compatibility-evidence.md) and
[e2e-wizard](../skills/e2e-wizard/references/compatibility-evidence.md).

## Overview notes

The host-readiness fix merged in
[PR 6](https://github.com/nanocoai/nanoclaw-oss-dev-tools/pull/6) and includes the
successful SSH qualification described below.

OpenCode OpenRouter/DeepSeek and custom/self-hosted API-key wizard support
has offline coverage. On 2026-09-15, a fresh exe.dev run passed the full public
wizard through an operator-supplied OpenAI-compatible endpoint, including the
retained reply, provider, service, socket and sanitized evidence checks. An earlier
attempt exposed a harness tool-path bug and remains a retained failure. See the
[OpenCode workflow](../skills/e2e-wizard/SKILL.md#opencode) for flags and limits.

## e2e-exe-dev

- Live fresh/cached runs used the nohup fallback. A snapshot-response mismatch
  found during the fresh run was fixed in version 0.2.4 and the corrected live
  cached-copy run exited successfully. Preserve that distinction when citing
  the earlier run.

## e2e-proxmox

Run date 2026-09-11, at the shared headless baseline NanoClaw
`74224f62a6c08418acccc727114ab02f92e403bf`; the full record is in the
[Proxmox skill](../skills/e2e-proxmox/SKILL.md#compatibility-evidence).

- Live evidence: Proxmox VE 9.2.18, kernel 7.0.14-16-pve, Debian 13.6 template,
  real model reply, final verification and active `systemd-user` service in
  about four minutes.

## e2e-macos

The local run and the first SSH run below used the shared headless baseline,
NanoClaw
[`74224f62a6c08418acccc727114ab02f92e403bf`](https://github.com/nanocoai/nanoclaw/commit/74224f62a6c08418acccc727114ab02f92e403bf).

- Local evidence: macOS 26.6.1 / arm64, Docker Desktop and Node 26.8.1; real reply,
  successful verification and passing preservation checks in about 65 seconds.
  The checkout and service were retained.
- SSH evidence: Apple M4 Pro / 24 GiB, macOS 26.6.2 / arm64, Node 26.8.2 and
  Docker Desktop with local Docker Engine 29.7.2. A fresh checkout with warm
  caches passed in about 44 seconds at the same NanoClaw commit, including a
  real reply, service verification and shared-state preservation.
- The first SSH attempt exposed concurrent SQLite migrations between the
  starting host and `init-cli-agent.ts`. It failed before any model probe.
  The shared installer now waits for the CLI socket before initializing the
  agent; NanoClaw opens that socket after completing host migrations. The
  original failed installation was retained and a separate fresh installation
  passed, without changing NanoClaw source or repairing its database manually.
  That installer is now merged in **0.4.1** through
  [PR 6](https://github.com/nanocoai/nanoclaw-oss-dev-tools/pull/6). Its SHA-256 is
  `90aa14c0811c06b95c04a45471cc59a2961f57563eab68723b7794fc4e0d51a8`.

A separate SSH run on the same M4 Pro passed in about **50 seconds** against
NanoClaw [PR 3766](https://github.com/nanocoai/nanoclaw/pull/3766), exact commit
[`1d5179b28ce7b76afef6a23b7c21f981e51cfdad`](https://github.com/nanocoai/nanoclaw/commit/1d5179b28ce7b76afef6a23b7c21f981e51cfdad).
It used the original installer ordering from tools commit
[`04500814`](https://github.com/nanocoai/nanoclaw-oss-dev-tools/commit/04500814d4a650b055fc5bd2b2ed0fba3745189c),
before the readiness fix. It returned a real reply, passed verification and
preserved the three existing services and three running containers. Both
deterministic cross-process migration regressions also passed on that Mac:
a fresh database and an existing database with a pending migration. The live
  install logs do not prove migration overlap; those regressions provide the
  direct race coverage. PR 3766 has since merged with that tested commit as its
  head; the qualification used warm prerequisites and caches.

## e2e-wizard

- On 2026-09-13, Codex device pairing passed in a fresh Debian 13.6 Proxmox LXC
  using tooling `7200211d9c86592a25e66694451b6e503202f014`, NanoClaw core
  `3f9ed607b7e7a4872747295f75286f1c377d7c33`, and [PR #3792](https://github.com/nanocoai/nanoclaw/pull/3792)
  payload `b6faffcfd83ee477ed8f477724985c78cce450eb`. All 22 provider files matched,
  the pinned `@openai/codex@0.146.0` fallback ran without a host CLI, and device
  sign-in, vault registration, a retained Codex-agent reply, systemd user service
  and socket checks passed. An earlier harness timeout remains a failed,
  retained attempt. Later split-chunk and owning-remote transport fixes have
  offline coverage; they were not part of this recorded live run.
- On 2026-09-13, Claude subscription sign-in passed through a shared visible
  real PTY on a fresh Debian 13.6 Proxmox LXC at NanoClaw core
  `3f9ed607b7e7a4872747295f75286f1c377d7c33`. A human completed authorization
  directly in the terminal; one Anthropic vault entry, the retained answer to
  `350 * 193`, saved session history, service identity and the CLI socket after
  logout were independently verified. Null group and session provider fields
  resolved to Claude through the installed resolver. This qualifies the visible
  manual public-wizard flow; the unattended handoff remains unqualified after
  two retained timeouts.
- On 2026-09-15, OpenCode passed twice on fresh exe.dev VMs at NanoClaw
  `1100f83f57e0b61b60efabea3ec4f8360535b7b4` with an `openai/<model>` id
  through an operator-supplied OpenAI-compatible endpoint and an API-key file.
  The endpoint and model are the operator's choice, not a harness default. The bundled
  payload (37 files) matched the source, the saved endpoint/model defaults and
  the retained agent's effective OpenCode provider were verified, and the agent
  answered the random arithmetic challenge. The first attempt's product setup
  succeeded but the harness verifier could not find `pnpm` installed by the
  child wizard; that run remains a retained failure. The corrected verifier
  passed on the second fresh VM. OpenRouter/DeepSeek backends and the Proxmox
  and Windows launchers have offline coverage only.
- Live qualification: a fresh unprivileged Debian 13 LXC under Proxmox VE 9.2.18
  passed against an earlier candidate of NanoClaw
  [PR 3767](https://github.com/nanocoai/nanoclaw/pull/3767), exact commit
  [`705c6b9e627ac36a8b4bbc280e5804c6debf9a25`](https://github.com/nanocoai/nanoclaw/commit/705c6b9e627ac36a8b4bbc280e5804c6debf9a25).
  The tested candidate completed in about five minutes, with a retained-agent
  reply and a verified systemd user service. No product step failed or was
  repaired by the driver; a nonfatal `pkttyagent` diagnostic was recorded. Later
  registry-ref and directory-collision follow-ups in the merged PR were not part
  of that run.
- Additional live evidence: a fresh Ubuntu run exercised NanoClaw
  [PR 3768](https://github.com/nanocoai/nanoclaw/pull/3768) at exact commit
  [`8d75571abfcf2486ceeef9b302ddc21ca69955b1`](https://github.com/nanocoai/nanoclaw/commit/8d75571abfcf2486ceeef9b302ddc21ca69955b1).
  A task-only adapter verified that the nohup process survived terminal exit;
  the distributed harness now carries equivalent owned-launcher, PID, entrypoint
  and socket checks with offline coverage. The merged PR's later channel-restart
  change was not exercised by that run.

## e2e-windows

- Release requalification on **2026-09-14** used NanoClaw
  [`3f9ed607`](https://github.com/nanocoai/nanoclaw/commit/3f9ed607b7e7a4872747295f75286f1c377d7c33)
  and dev-tools candidate
  [`075f7428`](https://github.com/nanocoai/nanoclaw-oss-dev-tools/commit/075f74285d8e0cc3f54a84e7012d0d09c1e36646).
  Windows 11 Enterprise Evaluation 25H2, Ubuntu 24.04.4, WSL 2.7.14,
  Docker Desktop 4.90.0 and engine 29.7.2 passed the unchanged public wizard in
  about 10 minutes with Claude OAuth, a retained-agent reply, final verification,
  service/socket proof and an independently revalidated 20-file sanitized export.
  The same installed agent replied after the setup terminal closed. A WSL-only
  termination still left the service/socket unavailable after 60 seconds. After
  a full Windows reboot, Docker Desktop was absent at 132 seconds; launching it
  normally restored the same engine, the packaged environment qualification,
  the service/socket and a fresh retained-agent reply without a product repair.
  This qualifies manual full-reboot recovery for that exact configuration, while
  WSL-only and automatic Docker-start recovery remain unqualified.

## e2e-triage

Validation on **2026-09-12** used the retained Windows run at NanoClaw
`705c6b9e627ac36a8b4bbc280e5804c6debf9a25`, without rerunning or repairing it.
Live research found related [issue 2513](https://github.com/nanocoai/nanoclaw/issues/2513),
and [PR 3027](https://github.com/nanocoai/nanoclaw/pull/3027) describing the same WSL2
host-side `EISDIR` failure. That PR was open, unmerged and conflicting on follow-up
inspection; its candidate fix was not tested here. The recommendation is to
rebase or port the applicable change, review it, then test the resulting revision
against current `main`. [PR 2854](https://github.com/nanocoai/nanoclaw/pull/2854) was closed
without merge, so it was not treated as an available fix. The current NanoClaw
bug form and contribution rules were inspected at
`74224f62a6c08418acccc727114ab02f92e403bf`, and a local field mapping was prepared.
This is manual workflow validation with live reads, not a fresh E2E installation
or automated proof of future agent behavior. No issue or comment was posted.

## Offline suite history

Written when the suite had 205 tests; "current" below means that point in
time. The suite has grown since.

The native-Mac delivery passed 86 offline tests, including 24 Mac-specific
tests. The readiness fix brought the suite to **88 tests**, with both new
regressions failing before the fix. Its
[hosted CI run](https://github.com/nanocoai/nanoclaw-oss-dev-tools/actions/runs/34616868865)
passed on Ubuntu and macOS. These checks simulate infrastructure and exercise
parsing, transport, ownership, timeouts and result validation; the live records
above provide the model/service proof. The current suite contains **205 tests**;
it passed in
[CI on Linux and macOS](https://github.com/nanocoai/nanoclaw-oss-dev-tools/actions/runs/34792207939).
Coverage includes
real PTY redraws, cancellation and process cleanup, strict proof rejection,
archive handling, runtime evidence and repository metadata contracts.
