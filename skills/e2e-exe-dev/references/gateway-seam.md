# Refs on the gateway seam

From [nanocoai/nanoclaw#3815](https://github.com/nanocoai/nanoclaw/pull/3815)
onward the credential gateway is a seam (`setup/gateways/`): the `onecli` and
`auth` steps are gone, `--step gateway <kind>` installs or reuses the selected
gateway through its own `/add-<gateway>` skill, and `--step gateway-auth
<provider>` connects the model credential. The installer detects
`setup/gateways/step.ts` and switches to those steps; `NANOCLAW_E2E_GATEWAY`
(driver flag `--gateway`) picks `onecli` (default) or `iron-proxy`.

- **OneCLI**: the skill's auth flow has no prompt-free key path, so the
  installer seeds the vault the way that flow's `saveSecret()` does
  (`onecli secrets create --type anthropic --host-pattern api.anthropic.com`),
  after the same presence check the old `auth --check` made.
  `NANOCLAW_E2E_REQUIRE_EXISTING_AUTH` and `NANOCLAW_E2E_FORCE_AUTH` keep their
  meaning. `NANOCLAW_E2E_ONECLI_MODE` is not consulted: the skill reuses a
  healthy install, installs when absent, or uses the remote-gateway vars.
- **Iron Proxy**: the credential reaches `gateway-auth` through the
  environment of that one step. `--auth-method oauth` sets
  `NANOCLAW_CLAUDE_CODE_OAUTH_TOKEN` (and, for cores without
  [#3840](https://github.com/nanocoai/nanoclaw/pull/3840), also
  `NANOCLAW_ANTHROPIC_API_KEY`, which the fixed flow recognises by prefix);
  `api` sets only `NANOCLAW_ANTHROPIC_API_KEY`. Iron builds its proxy image
  from source on first install (about 3 minutes on a 4-CPU VM) and starts Iron
  Control on `127.0.0.1:10257`.
- Cores before #3840 return from the gateway steps without a status block;
  a zero exit is accepted there with a `note:` line, other steps need one.
- `gateway` is the kind this run proved installed (null until proven) and
  `requested_gateway` the request: after the `gateway` step the installer
  checks the block's `GATEWAY:` field when present and, on every seam core,
  the `NANOCLAW_GATEWAY_PROVIDER` stamp `installGateway` writes to `.env`;
  after the `service` step it reads the service process's environment (or
  the unit's `Environment=`, `EnvironmentFile=` and manager environment)
  for another gateway, case-insensitively; a failed inspection or any
  mismatch stops the run, recording the found kind.
  An inherited `NANOCLAW_GATEWAY_PROVIDER` is unset first, because
  `gateway-auth`, the credential store and the runtime prefer it over the
  stamp. `gateway_seam` is true only once the seam's `gateway` step starts.

The public-wizard driver takes the same `--gateway` since the second 2026-09-22
run and forwards it as `nanoclaw.sh --gateway-provider <kind>` (the product's
own flag; the Advanced screen sets the same value). That is the route for the
providers the headless installer cannot drive: OpenCode's backend picker and
Codex's login are clack prompts with no prompt-free path. OpenCode through
Iron ([nanocoai/nanoclaw#3825](https://github.com/nanocoai/nanoclaw/pull/3825))
needs an HTTPS-on-443 model host with a DNS name (Iron's front proxy refuses
plaintext and other ports) and mounts the read-only `gateway-trust` CA into
the agent container; the wizard driver records whether an agent container
carried that mount (`opencode_target_receipt.gateway_trust_mount_observed`).
Codex device pairing under Iron records the adapter's own credential proof
instead of a OneCLI listing. See [e2e-wizard](../../e2e-wizard/SKILL.md#gateway-seam)
for the seam-ref scenario and the cells C/D evidence. Still OneCLI-only:
[e2e-macos](../../e2e-macos/SKILL.md#choose-the-gateway-explicitly) and the
Proxmox wizard adapter, which refuses a gateway selection rather than
ignoring it.

Dated runs through both gateways are in
[compatibility evidence](compatibility-evidence.md#gateway-seam).
