# Set up log access, step by step

For you, the person doing the setup. At the end, Claude can read one environment's logs in Elasticsearch, and nothing else there. It takes one key per environment, and you never show the key to Claude.

The names here are examples: `<world>/<env>/logs` stands for the target, such as `edwire/qa/logs`.

## Before you start

- You can sign in to that environment's Kibana, and your own account can read its logs. A key never reads more than its creator.
- The names of the log streams are in the Vault, in `Personal-Vault/<World>/Architecture/logs.md`.

## 1. Find the address

Open that environment's Kibana and copy the start of the address, up to the first `/`. Claude needs the Elasticsearch address, which is the same except for one part:

| | Address |
| --- | --- |
| Kibana, which you open | `https://<deployment>.kb.<region>.<domain>` |
| Elasticsearch, which Claude uses | `https://<deployment>.es.<region>.<domain>` |

Copy it, do not guess it: a deployment's name can differ from what you call the environment. The Vault lists the real names. You can give Claude either address.

## 2. Ask Claude to add the target

> Onboard the logs of `<world>/<env>`. The address is `<address>`.

Claude shows a plan: the target, its tier and the streams it may read. Check the streams, then say yes. Claude writes the target to your Vault. **The target must exist before step 4**, or that command stops with an error.

## 3. Create the key in Kibana

1. Open **Stack Management > Security > API keys** and choose **Create API key**.
2. Name it `claude-logs-readonly` and choose the personal (user) type.
3. Set when it expires. Production needs a date, and 90 days is a good default. Elsewhere it is optional.
4. Turn on **Control security privileges**. Replace what is in the box with the JSON from Claude's plan. Without it, the key can do everything you can.
5. Create the key, choose the **Encoded** format and copy it. Kibana shows it only once.

## 4. Store the key

Open your own terminal, not the chat with Claude, and run this as it is, with your target at the end:

```
uv run --script "$HOME/.claude/skills/remote-env/scripts/remote_env.py" secret set <world>/<env>/logs
```

1. It asks for the API key. Paste it **at that prompt** and press Enter. Nothing appears as you paste.
2. It asks when the key expires. Type the date as `YYYY-MM-DD`, or press Enter if it never does.

It ends with `stored`. Never put the key in the command itself: your terminal keeps a history of commands. The key is now in this computer's secret store, encrypted for your account.

## 5. Check it

> Check `<world>/<env>/logs` and count the last hour of logs by service.

You should see service names and counts. For production, Claude asks for your yes first, once per session.

## Change what a key can read

You do not need a new key. In Kibana, open **API keys**, select the key, edit the `names` list under **Control security privileges**, and update it. Then ask Claude to make the same change to the target, because Claude also refuses any stream that the target does not list.

## Replace a key

Do this when a key expires or may have leaked. Create a new one (step 3), store it (step 4), then delete the old one in Kibana. The target stays as it is.

## Use another computer

The target travels with your Vault. The key does not: create another key there and store it (steps 3 and 4). Each computer remembers when its own key expires.

## When something goes wrong

| You see | What to do |
| --- | --- |
| No `environments.json`, or an unknown environment or target | The target does not exist yet: do step 2 |
| `not an encoded API key` | Nothing was stored. Copy the key again in the **Encoded** format; if Kibana no longer shows it, create a new one |
| `a production key needs an expiry date` | Nothing was stored. Run the command again and type the date |
| `AuthenticationException` (401) | The key expired, was deleted, or belongs to another environment: replace it |
| `Unknown index` | The stream's name is wrong, or the key does not list it. Compare the key and the target with the Vault note |
| `ConnectionError`, or a 404 | The address is wrong: check the deployment's name, and that it has `.es.` and not `.kb.` |

More: [API keys in Kibana](https://www.elastic.co/docs/deploy-manage/api-keys/elasticsearch-api-keys).
