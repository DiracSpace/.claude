# Constelutions (startup) ubiquitous language

Canonical terms for the Startup world. The rules for this glossary are in `rules/terminology.md`.

- **Ambiguous terms.** When a term appears in the first table, ask which meaning the user intends.
- **New terms.** Add a term only after the user agrees.
- **Aliases** are words the user has used. Map them to the canonical term and restate it once.
- **Private terms.** Security and operations terms are in `Personal-Vault/Constelutions/Architecture/`. Role keys such as `login` name a role; the product behind each is in the Vault role map (`infrastructure.md`).

## Ambiguous terms

| Term | Context | Meaning | Where it lives | Not to be confused with | Aliases |
| --- | --- | --- | --- | --- | --- |
| **Project** | FincaApp | One operation, for example a ranch, inside an Organization | `AccessControl` module | Deployment-platform project | farm, site |
| **Project** | Deployment platform | A group of services in the deployment platform | `iac` code | FincaApp Project | |
| **Module** | FincaApp | A bounded context of the Backend | `Backend/FincaApp.<Module>.*` | Server-config role | feature, plugin |
| **Server-config role** | Infra | A unit of server configuration | `server-config` code | FincaApp Module, FincaApp Role | role |
| **Role** | FincaApp | A named set of permissions for a member | `AccessControl` | Server-config role | |
| **Producer** | Hermes | A Website declared in the Hermes settings | Hermes settings | A message-queue producer | site entry |
| **Captcha service** (`captcha`) | Captcha | The shared proof-of-work captcha service | Deployed from `infra` | A rate limit | captcha |
| **Service** | Deployment platform | One deployment made from a compose file | `iac` code | A Marketing "Servicio" | |
| **Job** | Orbit | One unit of work with a type | `SDKs/libs/Orbit` | The `FincaApp.Jobs` process | task |
| **Jobs** | FincaApp | The background process that runs Orbit workflows | `Backend/FincaApp.Jobs` | An Orbit Job | worker |
| **Reminder** | FincaApp Planning | A timed alert attached to a Calendar event | `Planning` module | Notification | |
| **Notification** | FincaApp Planning | The message a person receives | `Planning` module | Reminder | |
| **Plan** | Infrastructure-as-code | The saved list of changes from a plan run | Plan files, never printed | Feeding plan | |
| **Feeding plan** | FincaApp Livestock | Ordered stages of Diet and days for a Pen | `Livestock` module | Infrastructure plan | plan de alimentación |
| **Repository** | Websites | A typed JSON data module for a page section | `src/repositories/` | A git repository | |

## Components

| Term | Meaning | Where it lives | Not to be confused with | Aliases |
| --- | --- | --- | --- | --- |
| **Product Frontend** | A Flutter app for one product | `FincaApp/Frontend`, `Helios/frontend` | Website | app, mobile app |
| **Proxy** | The FincaApp entry point for clients | `FincaApp.Proxy` | Hermes | gateway |
| **Backend API** | The service that holds business rules | `FincaApp.Api`, `Helios/backend` | Proxy | the API, backend |
| **Website** | A static Astro site | `Constelutions.github.io`, `blogs`, `MarketingSite` | Product Frontend | site |
| **Relay** | A service that checks a request and forwards it to a third party | `Hermes` | Proxy | |
| **Platform Service** | A shared self-hosted service | Deployed from `infra` | A product | |
| **SDK** | A package family published as NuGet | `SDKs/libs` | Platform Service | library, libs |

## Platform and infra

| Term | Meaning | Where it lives | Not to be confused with | Aliases |
| --- | --- | --- | --- | --- |
| **Deployment platform** (`deploy`) | The self-hosted platform that deploys containers | On the server | GitHub Pages | PaaS |
| **Infrastructure-as-code tool** (`iac`) | The tool that declares DNS and deployment-platform resources | `infra` repository | Server configuration tool | |
| **Server configuration tool** (`server-config`) | The tool that sets up the server | `infra` repository | Infrastructure-as-code tool | |
| **Runbook** | One folder that explains one fixed problem | `docs/runbooks/` | An ADR | playbook |
| **ADR** | A record of one decision with a status | `docs/adr/` | A runbook | decision record |
| **Identity provider** (`login`) | Signs people in | Platform Service | Relay | IdP, SSO |
| **Hermes** | The contact-form relay | `Hermes` repository | A mailer inside a Website | email proxy |
| **Email provider** (`mail`) | The email delivery provider | External | Relay | |
| **Captcha token** | The one-time token from a solved captcha puzzle | Request body | A session token | |
| **Environment tier** | What a session may do in an environment: `local`, `nonprod` or `production` | `rules/remote-environments.md` | The environment's name | access level |
| **Dumps folder** | `<root>/dumps/`: database dumps and log files for debugging. The user's own files are at its top | Beside the world folders | A backup | dumps |
| **Log export** | Log rows Claude saved with `remote-env`, deleted once the issue is resolved | `<root>/dumps/remote-env/` | A dump, which is a database's content | log dump |
| **Target** | One system a session can read in an environment. The sdlc plugin calls it a *connection* | `environments.json` in the Vault | The environment | data source |
| **Private-network node** (`private-network`) | A machine joined to the private network | The Vault role map | A deployment-platform server | |

## FincaApp

| Term | Meaning | Where it lives | Not to be confused with | Aliases |
| --- | --- | --- | --- | --- |
| **Organization** | The top tenant that owns Projects | `AccessControl` | Project | |
| **Project member** | An Organization member with a Role in a Project | `AccessControl` | Collaborator | |
| **Invitation** | A single-use link that brings a new person in | `AccessControl` | Notification | |
| **Optional module** | A Module that a Project can switch off | ADR 0004 | A feature flag | |
| **`module_disabled`** | The 403 code for a call to a switched-off module | Proxy, Api | A permission denial | |
| **Pen** | A place that holds animals | `Livestock` | Barnyard | corral |
| **Diet** | One feed recipe | `Livestock` | Feeding plan | dieta |
| **Calendar event** | An item with a scope, which may repeat | `Planning` | Appointment | |
| **Occurrence** | One real instance of a Calendar event | `Planning` | Run | |
| **Orbit workflow** | A staged job run by Orbit | `FincaApp.Jobs` | Temporal workflow | |

## SDKs

| Term | Meaning | Where it lives | Not to be confused with | Aliases |
| --- | --- | --- | --- | --- |
| **Foundation** | The base package family (net8.0) | `libs/Foundation` | Orbit | |
| **Orbit** | The job scheduling and execution family (net10.0) | `libs/Orbit` | Temporal | |
| **Package family** | Packages that share one version | `Directory.Build.props` | A solution | |
| **Release candidate** | A manual build with the suffix `-rc.<n>` | `publish.yml` | A stable release | RC |
