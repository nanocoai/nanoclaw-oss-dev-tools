# e2e-exe-dev compatibility evidence

Dated live runs of the headless installer and driver. Read this when a run
fails on a ref older or newer than the ones below, or before claiming a
NanoClaw ref is covered. It is a record, not a procedure.

## Headless installs

On **2026-09-12** a fresh exe.dev VM failed at the `onecli` step against
NanoClaw `fd767d381fe5a1fea51373e4e8cb411da79880ec` with `Port 5432 is already
in use` and nothing listening: the image had started shipping `/exe.dev/bin/sh`
first on PATH (see [gotchas](gotchas.md)). With the installer's system-shell
preflight, a new fresh VM passed end to end against
[`d96dde93db7a766531ca288190ca202ad473547e`](https://github.com/nanocoai/nanoclaw/tree/d96dde93db7a766531ca288190ca202ad473547e):
the note line reported `/exe.dev/bin` removed from PATH, every step from
`environment` to `verify` succeeded, `SERVICE_TYPE: nohup`, `PING: ok`, exit 0,
about 3 minutes 20 seconds including OS bootstrap, and the VM was removed with
`--rm`. NanoClaw itself pins `/bin/sh` in those steps from
[nanocoai/nanoclaw#3776](https://github.com/nanocoai/nanoclaw/pull/3776), so
later refs no longer depend on this preflight.

Fresh and cached VM installations passed on **2026-09-10** against NanoClaw
[`74224f62a6c08418acccc727114ab02f92e403bf`](https://github.com/nanocoai/nanoclaw/tree/74224f62a6c08418acccc727114ab02f92e403bf).
Both produced real model replies, `SERVICE: running`, and successful final
verification using the nohup fallback. The cached run reused OneCLI, the
vault credential, Docker build layers and the existing agent wiring.

The fresh install passed with skill version `0.2.3`, but its subsequent
snapshot returned driver exit `70`: exe.dev created the copy using a response
shape that the driver did not recognize. Version `0.2.4` accepts that shape
only when its source and destination names match the request. The corrected
driver's live cached-copy run completed with exit `0`; offline regressions
also cover snapshot confirmation and mismatched copy responses.

Older NanoClaw refs, including `2c754a2234390fcc597273cef6344d99e8ac03d0`,
could fail verification after a successful ping when systemd's user bus was
unavailable. The live-tested ref fixes this by consulting the nohup PID file
when no service is found. Check the selected ref before assuming compatibility.

## Gateway seam

Verified on **2026-09-16** against the stack tip
`7b5eb18544aabb7dcfa3c6a09a7c1c2dfe232af3`: OneCLI + Claude and Iron Proxy +
Claude both passed on one fresh exe.dev VM with real replies and
`verify: success`. The Iron pass used an OAuth token; on that pre-#3840 core it
had to be stored as `CLAUDE_CODE_OAUTH_TOKEN` by hand, which is what the
`--auth-method oauth` handling above now does. A second fresh VM
(`nc-gw3840-iron-oauth`) then passed this driver end to end with
`--gateway iron-proxy --auth-method oauth` against a core with #3840
(`44bfc117884232a6d1092024bc0a9f6e59bcb728`): status blocks from both gateway
steps, `PING: ok`, `verify: success`, exit 0, sanitized evidence retained.
Those runs predate the `gateway` result field. On **2026-09-22** both gateways
passed the headless driver with Claude on nanoclaw
`eaf071c567cebc25a2c9bb758fa73c3c1c3c4708` (#3818 head, cells A and B of the
gateway-stack e2e), on fresh VMs, with real replies and `verify: success`.
