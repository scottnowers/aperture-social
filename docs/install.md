# Installing Aperture Social

Everything needed to take an empty project to a working install, in order. It is written for an operator or an AI agent working in the installing organisation's own infrastructure repository. Steps marked **person** need a human: they involve a secret, a domain's ownership, or a change others will see.

An install is one Terraform module, two container images and three scripts. Nothing calls home, and no account with the authors is needed.

## What you get

| Piece | What it is |
|---|---|
| `app` | The pages people open, on your hostname, behind Identity-Aware Proxy |
| `api` | The API. Only `app` may call it |
| `worker` | Publishes due posts. Internal only, called every minute by Cloud Scheduler |
| `agents` (optional) | A public MCP endpoint for Claude, on its own hostname. Every call needs a token only a signed-in person can issue |
| `go` (optional) | A public redirect for measured short links and QR codes, on its own hostname |
| Database | Postgres on Cloud SQL, private address, IAM authentication, no passwords |
| Storage and secrets | A private media bucket; Secret Manager secrets for X and Meta developer-app credentials |
| Keys | Customer-managed keys for all of the above |
| Jobs | `db-bootstrap` (run once) and `db-migrate` (run each release) |

## Before you start

1. **A Google Cloud project** for the app, and optionally a second one for the database. Billing enabled.
2. **A VPC with private services access peered**, and a subnet in your region. Usually a Shared VPC. The Cloud Run service agent of the app project needs `roles/compute.networkUser` on the subnet's host project.
3. **A region that supports Cloud Run domain mappings** (for example `us-central1`, `us-east1`, `us-west1`, `europe-west1`). The module maps your hostnames directly; it creates no load balancer.
4. **Domain ownership (person).** The identity that applies Terraform must be a verified owner of the domain in Google Search Console. If Terraform runs as a service account, add that account as an owner of the verified domain. Without this the mapping fails with "Caller is not authorized to administer the domain".
5. **An Artifact Registry repository** the app project's Cloud Run service agent can read.
6. **Terraform 1.7 or later**, with the `google`, `google-beta` (6.34 or later) and `time` providers.
7. **Whoever applies** needs to create, in the app project: Cloud Run services and jobs, service accounts and their IAM, KMS keys, Secret Manager secrets, a bucket, a Cloud Tasks queue and a Cloud Scheduler job; and in the database project, a Cloud SQL instance.

### Organisation policies that matter

| Policy | Effect | What to do |
|---|---|---|
| `iam.allowedPolicyMemberDomains` (domain restricted sharing) | Blocks the `allUsers` invoker on the two public services | Lift it for the app project while applying, then restore it. A change takes about two minutes to take effect. Not needed if you set neither `agents_domain` nor `links_domain` |
| `gcp.restrictCmekCryptoKeyProjects` | Allows keys only from a central key project | Set `kms.create = false` and pass your keys (see `examples/own-keys`) |
| `gcp.restrictNonCmekServices` listing `run.googleapis.com` | Cloud Run must use a customer-managed key | Set `kms.run` |
| `gcp.restrictNonCmekServices` listing `cloudtasks.googleapis.com` | A queue needs a key set per location, which Terraform's Google provider cannot do | Set `publish_queue = false` |

## 1. Images

Both images must exist before the first apply, because Cloud Run will not create a service without one.

```sh
scripts/build-image.sh <registry>/aperture-social-api:<tag> --push
```

This builds and pushes two images: the reference you give, and the same reference with `-api` replaced by `-web`. Use a tag your organisation's rules allow. A release rolls out whatever the tag points at, so either keep one moving tag (`stable`, say) that each release re-pushes, or use a new tag each release and change `image` and `web_image` in Terraform to match.

If you were given images by someone else, copy them into your own registry instead of building.

## 2. Terraform

Add the module to your infrastructure repository, pinned to a release. Start from `examples/minimal`, or `examples/own-keys` if the policies above apply to you.

| Variable | Required | What it is |
|---|---|---|
| `project_id` | yes | The app project |
| `region` | | Default `us-central1` |
| `name` | | Prefix for every resource, default `aperture-social`. Change it to run two installs in one project |
| `network`, `subnetwork` | yes | The VPC and a subnet in `region` |
| `domain` | yes | Hostname people open, e.g. `social.example.org` |
| `access_members` | yes | Who may sign in, e.g. `["group:social@example.org"]` |
| `image`, `web_image` | yes | The two images from step 1 |
| `agents_domain` | | Hostname for Claude to connect to. Null: not offered |
| `links_domain` | | Hostname for short links. Keep it short. Null: not offered |
| `database` | | `project_id` to put it in another project; `create = false` and `instance_name` to use an existing instance; `tier`; `dba_members` |
| `kms` | | See the policy table |
| `publish_queue` | | Default true |
| `enabled_platforms` | | Default all four of `bluesky`, `mastodon`, `x`, `meta`. `x` and `meta` create secrets you must fill (step 5) |
| `platform_app_name` | | The name networks show for the app. Keep it plain |
| `deletion_protection` | | Default true |

Then plan, read the plan, and apply. **Applying is a person's decision.**

A first apply can fail in two known ways. Both are safe to retry:

- **The `allUsers` binding is refused.** The domain restriction is still in force. Lift it for the project, wait two minutes, apply again, restore it.
- **A domain mapping is refused.** The applying identity is not a verified owner of the domain (see "Before you start").

## 3. DNS

The `dns_records` output lists one record per hostname, normally a CNAME to `ghs.googlehosted.com`. Create them at your DNS provider, **not proxied**. Google issues each certificate after its record resolves; this usually takes 15 to 60 minutes and can take longer. Until then the hostname fails with a TLS error, which is expected.

## 4. Database bootstrap (once)

```sh
scripts/db-bootstrap.sh <app-project> <db-project> <instance> [region] [name]
```

`<instance>` is `database.instance` from the module's outputs. The script grants the app's identities their rights. To do so it sets a throwaway password on the built-in `postgres` user, passes it to the bootstrap job through a secret, then destroys the secret version and scrambles the password, even if a step fails. It is safe to run again. The person running it needs `cloudsql.admin` on the database project, and in the app project the rights to add a secret version and run a job.

## 5. Developer-app secrets (person)

Only if `enabled_platforms` includes `x` or `meta`. The `secrets_awaiting_values` output names them. Register each developer app with the callback URLs from the `redirect_uris` output ([what each network needs](design.md#what-each-network-needs)), then add each value from standard input so it never appears in a command line or in Terraform state:

```sh
gcloud secrets versions add <secret-name> --project=<app-project> --data-file=-
```

The app reads the newest version of each secret. Bluesky and Mastodon need nothing here.

## 6. First release

```sh
scripts/deploy.sh --no-build <app-project> <registry>/aperture-social-api:<tag> [region] [name]
```

This runs the migration job, then rolls the images out to every service the install has. Leave out `--no-build` to build and push first. Every later release is the same command.

## 7. Check it

| Check | Expected |
|---|---|
| Open `https://<domain>` | Google sign-in, then the To do page. The footer shows the build |
| Accounts page, System | A database line ending "schema installed" |
| `curl https://<agents_domain>/health` | `{"status":"ok","role":"agents",…}` |
| `curl https://<agents_domain>/mcp` without a token | 401 |
| `curl https://<links_domain>/health` | `{"status":"ok","role":"links",…}` |
| `curl -I https://<links_domain>/api/links` | 404: the public services serve nothing else |
| Connect a Bluesky account and schedule a post a few minutes ahead (person) | It goes out within a minute of its time |

## 8. Connect Claude (optional)

With `agents_domain` set, the Claude connections page shows the address. In Claude, add it as a custom connector; in Claude Code:

```sh
claude mcp add --transport http <a-name> https://<agents_domain>/mcp
```

Claude opens the install's approval page, which is behind the same sign-in as everything else. The agent then acts as the person who approved it, and everything it does is recorded under their name.

## Upgrading

1. Read the release's notes for module changes.
2. If the module changed, move your pin to the new release, plan, and apply. A plan with no changes means only the images changed.
3. Build or copy the new images, then run `scripts/deploy.sh` as in step 6. It migrates the database before rolling out, the API before the pages.

Terraform owns the infrastructure and `deploy.sh` owns which build is running. With a moving tag the image reference in Terraform never changes, so a later plan shows nothing to undo. With a new tag per release, update `image` and `web_image` in the same change, or the next apply rolls the services back to the old tag.

## Removing an install

`deletion_protection` guards the database and services. Set it to false and apply before a destroy. Key rings and keys cannot be deleted in Google Cloud; a destroy leaves them. Short links stop working when the `go` service is removed, including any already in print.

## What the install can and cannot see

- It holds what the team writes, the tokens of the accounts they connect (encrypted), and visit counts for its own short links.
- It sets no analytics, trackers or third-party scripts on its pages. The pages load their fonts and icons from Google Fonts, which is a request to Google from each visitor's browser.
- The `go` service records, per visit: the time, the referring hostname, the kind of device, and a daily-changing hash that cannot be tied back to a person. No cookie, no address. If your organisation publishes a privacy notice, short links belong in it.
