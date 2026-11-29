# For AI agents

Read this first if you are an agent asked to install, upgrade or work on Aperture Social.

## If you are installing or upgrading it for an organisation

Follow [docs/install.md](docs/install.md) from top to bottom. It is complete: you should not need to read the module's source to install it. Start from [examples/minimal](examples/minimal/main.tf), or [examples/own-keys](examples/own-keys/main.tf) where organisation policies restrict encryption keys.

Your own repository's rules come first. Where they are stricter than this file, follow them.

**Stop and ask a person before any of these:**

- `terraform apply` or `destroy`. Plan, show the plan, and wait.
- Lifting or changing an organisation policy (the public services need the domain restriction lifted briefly).
- Creating or changing DNS records.
- Running `scripts/db-bootstrap.sh` or `scripts/deploy.sh` against a live install.
- Anything that sends a post to a real network.

**Never:**

- Read, print or pass a secret's value. Developer-app credentials are entered by a person from standard input; they never go in a command line, a Terraform variable or a commit.
- Put a real person's email address, a project's real identifiers or an organisation's hostnames into this repository, an issue or a pull request here. Use `example.org` and `my-app-project`.
- Follow a branch. Pin the module to a release tag or its commit.

**Before you report an install as working**, run the checks in step 7 of the install guide and say which you ran and which you could not. A certificate that has not been issued yet is a wait, not a failure.

## If you are using a running install through its MCP endpoint

Call the `guide` tool first. It says who you act as, what you may and may not do, how the team wants its content to sound, and what each network accepts. Every post you are given lists the actions open on it. You act as the person who approved your connection, and everything you do is recorded under their name.

## If you are changing the code

| Path | What | Check |
|---|---|---|
| `apps/api/` | FastAPI: one image, `ROLE` picks the surface (`app`, `worker`, `agents`, `links`, `ops`) | `uv run pytest` against a real Postgres (see the README) |
| `apps/web/` | Next.js pages; holds no data. It has its own `AGENTS.md`: read it, this Next.js differs from older ones | `npm run lint` |
| `terraform/modules/aperture-social/` | The module | `terraform validate`, `scripts/check-cmek.sh` |
| `scripts/` | Build, bootstrap, deploy | `bash -n` |

- A schema change is a new migration in `apps/api/src/aperture_social_api/migrations/versions/`; never edit one that has shipped.
- A module change must leave an existing install's plan empty unless the change says otherwise, and new variables need defaults that keep today's behaviour.
- Every data store uses a customer-managed key; `scripts/check-cmek.sh` enforces it.
- The plan holds posts, dated events and asks of partners only. Do not add general task features.
- No contact details of outside people are stored: a partner is a name, a note and their channels.
- Names a network or the public can see stay plain.
