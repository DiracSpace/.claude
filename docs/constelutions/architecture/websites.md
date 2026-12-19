# Websites and wording

Two repositories hold public sites: `Constelutions.github.io` (marketing) and `blogs`. Both use Astro 7, TypeScript, pnpm and Node 22.

## Comparison

| Item | Marketing site | Blogs |
| --- | --- | --- |
| Folder of the app | `src/site/` | `src/src/` |
| Pages | index, services, portfolio, about | index, catalog, post pages, RSS |
| Languages | Spanish and English | English only |
| Contact form and captcha | Yes. See `captcha-and-email.md`. | No |
| Deploy | GitHub Pages and a container image | Container image |
| CI | GitHub Actions `deploy.yml` | None. Dependabot only. |
| Tests | None verified | Playwright end-to-end tests |

## Marketing site design

- Pages read data from JSON **repositories** in `src/repositories/`. Each has a typed `*Repository.ts` file. Do not confuse them with git repositories.
- Each text field has a sibling key with the suffix `_i18n`.
- The page contains Spanish text. English replaces it when the visitor toggles the language. The choice is stored under `cl_lang`.
- The dictionary `i18nDict.ts` has about 234 keys. It loads as its own chunk.
- Config choices: `trailingSlash: always`, assets under `_static`, inline CSS.

## Blogs design

- Posts are Markdown files in `content/blog/`.
- Required fields: `title`, `description`, `pubDate`. Optional: `updatedDate`, `cover`. Defaults: `author` is "Constelutions", `draft` is false.
- A draft builds but never appears in the list or the RSS feed.
- To publish, add a Markdown file and push.

## Language rule

- Code, identifiers, keys, URLs, files and commits use English.
- User-visible text is Spanish first. English is the translation.

## Wording guide for the marketing site

| Rule | Example |
| --- | --- |
| Use informal "tú" and the second person | "Cuéntanos qué necesitas" |
| Lead with the benefit | "Construimos el software que impulsa tu negocio" |
| Mark the key word of a heading with `<em>` | `impulsa` |
| Use the verb "construir" in mission text | "Construir… Ser el socio técnico de referencia en LATAM" |
| Use short imperative call-to-action text | See the table below |
| Write errors with care and give the next step | "No pudimos enviar tu mensaje. Inténtalo de nuevo…" |
| Add a hidden note for links that open a new tab | "(se abre en una pestaña nueva)" |

| Key | Spanish | English |
| --- | --- | --- |
| `cta_book` | Agenda una consulta | Book a consultation |
| `cta_start` | Iniciar proyecto | Start a project |
| `cta_talk` | Hablemos | Let's talk |
| `svc_more` | Conocer más | Learn more |
| Submit | Enviar mensaje | Send message |

Service names: Desarrollo de Software, Diseño UI/UX, Integración de APIs y Sistemas, Servicios de Consultoría. A product card shows a status badge, for example "En producción".

Blog voice: first person plural, plain and practical. Example tagline: "Insights on software, cloud, and building for the long run."

## Specs

| Spec | Subject |
| --- | --- |
| `specs/contact-form-anti-spam.md` | The first design used a local mailer. An amendment moves the work to the captcha service and the Relay. |

The README of the marketing site has drifted. The first section is current. The closing captcha section is old.
