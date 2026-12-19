# Captcha and email sending

Websites send contact messages through two Platform Services and one provider. The product behind each role is in the Vault role map.

| Term | Meaning |
| --- | --- |
| **Captcha service** (`captcha`) | A self-hosted captcha. The browser solves a proof-of-work puzzle. The visitor sees no image test. |
| **Hermes** | The Relay. It receives a contact form, checks it and sends the email. |
| **Producer** | One Website declared in the Hermes settings |
| **Captcha token** | The one-time token that the captcha service gives after the puzzle |
| **Email provider** (`mail`) | The email delivery provider |

## Captcha flow

```mermaid
sequenceDiagram
    actor Visitor
    participant Browser as Browser (Website)
    participant Captcha as Captcha service
    participant Relay
    Browser->>Captcha: Loads the widget and gets a puzzle
    Browser->>Browser: Solves the puzzle
    Captcha-->>Browser: Captcha token
    Visitor->>Browser: Sends the form
    Browser->>Relay: Form and captcha token
    Relay->>Captcha: Verifies the captcha token
    Captcha-->>Relay: Result
```

## Email flow

```mermaid
sequenceDiagram
    participant Browser
    participant Relay
    participant Mail as Email provider
    Browser->>Relay: POST contact (JSON)
    Relay->>Relay: Checks the request
    Relay->>Mail: Sends the email
    Mail-->>Relay: Accepted
    Relay-->>Browser: Result
```

## Rules

- **The Relay verifies the captcha.** A Website never verifies a captcha token.
- **One Producer per Website.** The form field names must match the Producer entry.
- **The blogs have no contact form.** Do not look for one there.
- **Other email.** FincaApp invitations and the identity provider's messages also use the email provider. Each has its own sender.
- **ADR status.** The Relay's ADR is `proposed`.
- Limits, status codes, anti-abuse layers and setup steps are in `Personal-Vault/Constelutions/Architecture/`.
