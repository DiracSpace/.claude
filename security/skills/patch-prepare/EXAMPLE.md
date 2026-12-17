# Examples — patch-prepare

`/patch-prepare <path to spec.md>`

| Invocation | Effect |
| --- | --- |
| `/patch-prepare …/patches/constelutions/CVE-2026-139281/spec.md` | Opens the infra pull request, writes `apply.sh` and `rollback.sh` beside the spec |

**Refuses:** a spec without the approval line; any step that restarts or reconfigures Tailscale or SSH; committing the spec; merging the pull request.

## Output

```
spec check --approved …/spec.md
ok

infra: worktree .claude/worktrees/ops-vps-cve-2026-139281 from origin/main
  + docs/runbooks/disable-ipv6-on-the-public-interface/README.md
  + vps/ansible/roles/ipv6_public_mitigation/   (temporary)
  ~ vps/ansible/site.yml                         (Temporary entry)

Title: ops(vps): disable IPv6 on the public interface until a patched kernel ships
Open it, ready for review, against main?   > yes
pr#51@infra (ops(vps): disable IPv6 on the public interface until a patched kernel ships)

Wrote …/CVE-2026-139281/apply.sh and rollback.sh.
Next: patch-review on both. Open after the patch: remove the role once Debian ships the fixed kernel.
```
