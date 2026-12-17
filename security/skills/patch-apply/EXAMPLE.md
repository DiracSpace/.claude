# Examples — patch-apply

`/patch-apply <path to apply.sh> [<world>/<env>] [--step]`

| Invocation | Effect |
| --- | --- |
| `/patch-apply …/CVE-2026-139281/apply.sh constelutions/production` | Shows the script and its review, asks, copies and runs it, then proves the result |
| `/patch-apply …/apply.sh constelutions/production --step` | Same, one marked section at a time, checking Tailscale and SSH between sections |

**Refuses:** a spec without approval; a script whose review is missing, stale or Blocked; production unless the user's message asks for it by name; rebooting; running `rollback.sh` unasked.

## Output

```
spec check --approved …/spec.md                 ok
review: Needs attention, downtime: none for IPv4 traffic

Apply apply.sh on constelutions/production (production)? Disables IPv6 on the public interface.   > yes, apply it

remote_env push … --dest CVE-2026-139281/apply.sh --approved
{ "path": "~/patches/CVE-2026-139281/apply.sh", "sha256": "…", "method": "scp" }
remote_env run-script … --approved
[apply] step: sysctl drop-in … ok
[apply] tailscale: Running

After: net.ipv6.conf.eth0.disable_ipv6 = 1; tailnet and SSH answer.
Result: mitigated. Fixed kernel still pending from Debian; reboot not required.
Wrote …/CVE-2026-139281/result.md
```
