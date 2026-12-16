# Captcha and email sending

Websites send contact messages through two Platform Services and one provider.

| Term | Meaning |
| --- | --- |
| **Cap** | A self-hosted captcha. The browser solves a proof-of-work puzzle. The visitor sees no image test. |
| **Hermes** | The Relay. It receives a contact form, checks it and sends the email. |
| **Producer** | One Website declared in the Hermes settings |
| **capToken** | The one-time token that Cap gives after the puzzle |
| **Resend** | The email delivery provider |

## Captcha flow

```mermaid
sequenceDiagram
    actor Visitor
    participant Browser as Browser (Website)
    participant Cap
    participant Hermes
    Browser->>Cap: Loads the widget and gets a puzzle
    Browser->>Browser: Solves the puzzle
    Cap-->>Browser: capToken
    Visitor->>Browser: Sends the form
    Browser->>Hermes: Form and capToken
    Hermes->>Cap: Verifies the capToken
    Cap-->>Hermes: Result
```

## Email flow

```mermaid
sequenceDiagram
    participant Browser
    participant Hermes
    participant Resend
    Browser->>Hermes: POST contact (JSON)
    Hermes->>Hermes: Checks the request
    Hermes->>Resend: Sends the email
    Resend-->>Hermes: Accepted
    Hermes-->>Browser: Result
```

## Rules

- **Hermes verifies the captcha.** A Website never verifies a `capToken`.
- **One Producer per Website.** The form field names must match the Producer entry.
- **The blogs have no contact form.** Do not look for one there.
- **Other email.** FincaApp invitations and Authentik messages also use Resend. Each has its own sender.
- **ADR status.** The Hermes ADR is `proposed`.
- Limits, status codes, anti-abuse layers and setup steps are in `Personal-Vault/Constelutions/Architecture/`.
