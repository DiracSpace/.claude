# Examples — patch-review

`/patch-review <path to apply.sh | rollback.sh>`

| Invocation | Effect |
| --- | --- |
| `/patch-review …/CVE-2026-139281/apply.sh` | Scans, weighs against the architecture, writes `apply.sh.review.md` |
| `/patch-review …/CVE-2026-139281/rollback.sh` | Same for the rollback script |

**Refuses:** to run the script; to write a verdict below what the scan allows; to review a file that is not a script.

## Output

```
script_review scan apply.sh --protected tailscaled ssh udp/41641 tcp/22 tailscale0
Findings:
  9  network    medium  sysctl change at run time
  12 unrecognised info   no rule for 'frobnicate'
  15 protected  low      looks at 'tailscale' (read-only)

Verdict: Needs attention
Downtime: none for IPv4 traffic; IPv6 clients on the public interface lose connectivity
Review: …/CVE-2026-139281/apply.sh.review.md  (sha256 recorded)

Edit the script and this review no longer matches; run it again.
```
