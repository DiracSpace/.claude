# Helios

**Helios** is a work-in-progress platform that protects services against hostile requests. It is a control plane for the traffic that reaches the server. Its internals are private: they are in `Personal-Vault/Constelutions/Architecture/`.

## Components

| Component | Folder | Stack |
| --- | --- | --- |
| API | `backend/cmd/helios-api` | Go |
| Agent | `backend/cmd/helios-agent` | Go |
| Feature slices | `backend/internal/features/*` | Go |
| Console | `frontend/` | Flutter web |
| Specs | `specs/` | Markdown |

A **slice** is a vertical feature folder with `domain`, `app`, `infra` and `api` layers.

## Where to look

- Design decisions: `specs/0001-architecture.md` and `specs/0002-request-payload-forensics.md`.
- Console screens: `frontend/lib/ui/`. See `flutter-architecture.md`.
- Deploy files: `deploy/`.

## Pitfalls

- Helios is work in progress. The README is older than the code. Read the code.
- Helios is not an endpoint sensor.
