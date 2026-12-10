# Get a Banxico API token

For a user who has no token. The skill cannot do this for them: the token page asks for a security image challenge, which only a person can solve.

Official page: <https://www.banxico.org.mx/SieAPIRest/service/v1/token>

## Steps

1. Open the page above in a browser.
2. Solve the **security image challenge** shown there.
3. Click **Generar token**.
4. Copy the token. It is 64 letters and digits.

The page says the token is generated once and reused as many times as needed, and that its status can be checked on the same page. It does not say whether an account is needed, and no page states a price. Treat both as unconfirmed.

## Where to put it

Save the token alone in a file, with no quotes and no other text:

```
~/.finance/.credentials/banxico.token
```

Or set it as the `SIE_API_TOKEN` environment variable. The environment variable wins when both exist.

- Never paste the token into the chat. The skill never asks for it and never prints it.
- Never copy it into this repository. `~/.finance/` lives outside every repository.
- If a request is refused with HTTP 403, the token was rejected: generate a new one on the same page.

The API is documented in [`API-REFERENCE.md`](./API-REFERENCE.md).
