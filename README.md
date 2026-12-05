# Aperture Social

A planner and publisher for a small team's social media, installed by Terraform into your own Google Cloud project. Posts, media and account tokens stay in your cloud, encrypted with your own keys, behind your own Google sign-in. There is no hosted service and nothing calls home.

- **Plan** in campaigns: a brief, dated events, and a shared calendar of posts coloured by network.
- **Write and send:** a post is planned, written, marked ready, scheduled, sent and then reviewed. Each person has a to-do list of what is waiting on them.
- **Already posted it yourself?** Give the link and the post in the plan is marked as out, on the right account and the day it really went. Nothing is sent, so there is no duplicate. A post that was never planned can be added the same way.
- **Accounts** are either an official channel, open to the whole team, or one person's own: anyone can draft for it, only its owner publishes.
- **Partners:** keep the organisations and people you ask to repost, quote or mention a campaign, track each ask from asked to agreed, and record the link to what they posted. A link made for a partner counts the visitors they send.
- **Measure:** short links and QR codes on your own domain that count visits without cookies.
- **Work with Claude:** other Claude clients can connect and plan, draft and comment as the person who approved them.

| Network | How posts go out |
|---|---|
| Bluesky | By the app. Proven in use |
| Mastodon | By the app; text only so far |
| X, Instagram, Facebook Pages | By the app with your own developer app (tested against stand-ins, not yet the real networks), or by hand |
| TikTok, YouTube, Reddit, Mobilizon | By hand: the post waits on its person's to-do list and its link is pasted back |
| In person (flyers, posters) | By hand: marked done, with an optional QR code counted against it |

Not built yet: reading results from the networks, and a shared file library.

## Install

**[docs/install.md](docs/install.md)** is the full guide, for an operator or an AI agent. In short:

```hcl
module "aperture_social" {
  source = "git::https://github.com/scottnowers/aperture-social.git//terraform/modules/aperture-social?ref=v0.2.0"

  project_id     = "my-app-project"
  network        = "projects/my-host-project/global/networks/shared"
  subnetwork     = "projects/my-host-project/regions/us-central1/subnetworks/apps"
  domain         = "social.example.org"
  access_members = ["group:social@example.org"]
  image          = "us-central1-docker.pkg.dev/my-build/containers/aperture-social-api:v0.2.0"
  web_image      = "us-central1-docker.pkg.dev/my-build/containers/aperture-social-web:v0.2.0"
}
```

1. `scripts/build-image.sh <api-image-ref> --push` builds and pushes both images.
2. Apply the module, then create the DNS records from its `dns_records` output.
3. `scripts/db-bootstrap.sh` once, then `scripts/deploy.sh` for the first release and every later one.

You need an existing project, a VPC with private services access, and ownership of the domain. Organisations that restrict encryption keys to a central key project are supported: see [examples/own-keys](examples/own-keys/main.tf).

## Layout

| Path | What |
|---|---|
| `terraform/modules/aperture-social/` | The Terraform module |
| `apps/api/` | The API and worker: FastAPI, one image, `ROLE` picks the surface |
| `apps/web/` | The pages: Next.js. Holds no data; it renders pages and passes `/api` and `/connect` requests to the API |
| `examples/` | Two starting points for an install |
| `docs/` | [Install guide](docs/install.md), [design and decisions](docs/design.md) |
| `scripts/` | `build-image.sh`, `deploy.sh`, `db-bootstrap.sh`, `check-cmek.sh` |
| `AGENTS.md` | What an AI agent should know before installing or changing it |

## What the module creates

- Three Cloud Run services: `app` (the pages, behind Identity-Aware Proxy), `api` (callable only by `app`; it verifies the signed-in person again from IAP's signed header) and `worker` (internal only, called by Cloud Scheduler and Cloud Tasks)
- A Postgres database: a dedicated Cloud SQL instance, or a database on an existing one. Private IP, IAM authentication, no passwords
- Customer-managed keys: its own, or yours (`kms`). A separate `tokens` key wraps connected-account tokens
- A private media bucket, Secret Manager shells for X and Meta app credentials, a one-minute scheduler job and, unless switched off, a Cloud Tasks queue
- A Cloud Run domain mapping for your hostname
- Only when `agents_domain` is set: a public service `agents` on that hostname, where other Claude clients connect (see below)
- Only when `links_domain` is set: a public service `go` on that hostname that redirects measured short links (see below)

## Letting Claude work in it

Other Claude clients (claude.ai, Desktop, Cowork, Claude Code) can connect to an install and work on campaigns and content. This is off until the install sets a hostname for it:

```hcl
  agents_domain = "agents.social.example.org"
```

That creates a public Cloud Run service on the name, serving an MCP endpoint at `https://<agents_domain>/mcp` and the sign-in for it. Create its DNS record from `dns_records`, as for the main hostname.

- **Connecting.** The Claude connections page shows the address. Add it to Claude as a custom connector (in Claude Code: `claude mcp add --transport http aperture-social <address>`). Claude opens the install's approval page, which is behind the same Google sign-in as everything else, so only someone who can already sign in can let an agent in.
- **Who it is.** A connected agent acts as the person who approved it. What it does appears in Activity under their name, marked with the connection's name.
- **What it can do.** Read campaigns, the calendar, posts, accounts and people; create and edit campaigns and dated events; plan and write posts, mark them ready, comment, record a post a person made by hand (at any step, or one that was never planned), mark a post reviewed; keep the list of partners, add and move on asks of them, and record what a partner posted. It never contacts a partner. It schedules only if its person switched that on for the connection. It cannot delete, attach images, connect accounts or change people.
- **How it knows the rules.** Its `guide` tool states them, and every post it is given says which actions are open on it and why any is not. Both are built from the code that enforces the rules.
- **How it knows your voice.** The Voice page holds one document for the whole team: how its content should sound, what to say and what to avoid. The guide hands it to every agent before it writes. Only people can change it.
- **Cutting it off.** Anyone on the team can disconnect an agent on the Claude connections page. Access tokens last an hour; the sign-in accepts only Claude's own return addresses.

The public service answers only `/mcp`, `/oauth/*`, the two `/.well-known/` documents and `/health`. Every call to `/mcp` needs a token.

## Measured links and QR codes

A link is a short address on the install's own domain that counts who follows it; a QR code is the same address drawn. This is off until the install sets a hostname for it:

```hcl
  links_domain = "go.example.org"
```

That creates a public Cloud Run service on the name that only redirects. Create its DNS record from `dns_records`. Keep the name short: it is printed and scanned.

- **Making one.** On the Assets page or a campaign's page: where it leads, what it is for, the campaign and where it will be used. The address is six generated characters, or a name you choose. An agent can make one too.
- **Its address is permanent.** It is never changed or reused, because it may be in print. Where it leads can change at any time.
- **What a visit records.** The time, the referring site's hostname, the kind of device, and a visitor hash made with a secret that is deleted after two days. No cookie is set and no address is stored. Single visits are kept 30 days, then only daily totals remain.
- **What is not counted.** Link-preview fetches from the networks and other programs are sent on to the destination and left out of the numbers.
- **Tracking parameters.** The destination gets `utm_source`, `utm_medium` and `utm_campaign` from the link's channel and campaign, unless it already carries them.
- **QR codes.** SVG for print and PNG for screens, from the link's detail row.
- **Hand several over at once.** Tick links on the list and open them as one sheet: each code with its address and where it leads, to print, save as a PDF, or download code by code. Made for passing to a designer or a partner.
- **Your mark in the middle.** On Assets, give one SVG of plain shapes and it is drawn in the centre of every code made from then on, at the highest error correction. Print such a code at least 3 cm wide and scan a printed copy before a print run. Codes already printed are not affected.

## How publishing works

- Cloud Scheduler calls the worker every minute. The worker claims posts whose time has come and queues one Cloud Task per account.
- A post is sent to a network at most once without a person's say-so. If the outcome is unknown (a timeout, a dropped connection), the worker asks the network whether the post exists; it never resends blind.
- Connected-account credentials are encrypted with a per-record key that is itself wrapped by the `tokens` KMS key.

## Develop

Tests run against a real Postgres, because the publishing loop depends on row locks and upserts:

```sh
docker run -d --name as-test-pg -e POSTGRES_PASSWORD=test \
  -e POSTGRES_DB=aperture_test -p 55432:5432 postgres:17-alpine
cd apps/api && uv run pytest
```

To run the whole app locally, start the API on port 8000 and the pages on port 3000:

```sh
cd apps/api
export DATABASE_URL=postgresql+asyncpg://postgres:test@localhost:55432/aperture_dev DB_NAME=aperture_dev \
  LOCAL_DEV_USER=dev@example.org LOCAL_TOKENS_KEY=dev-key ENABLED_PLATFORMS=bluesky PUBLIC_URL=http://localhost:3000
uv run python -m aperture_social_api.ops migrate   # after: create database aperture_dev
uv run uvicorn aperture_social_api.main:app --port 8000

cd apps/web && npm ci && npm run dev               # http://localhost:3000
```

`npm run lint` type-checks the pages. From the repo root: `scripts/check-cmek.sh` lints the module for customer-managed keys, and `scripts/build-image.sh <api-image-ref> [--push]` builds both images.

## Contact

Questions, and reports of security problems: contact@scottnowers.com. Please report a security problem by email, not in a public issue.

## Licence and name

Apache-2.0: see [LICENSE](LICENSE).

The optional "GLaDOS" theme and the product's name are a fan's nod to the Portal games. This project is not affiliated with or endorsed by Valve.
