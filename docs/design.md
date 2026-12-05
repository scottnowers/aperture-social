# Design and decisions

What Aperture Social is built to be, the choices behind it, and what each network needs from an installer. Network terms, limits and prices change often: check a number against the network's own documentation before relying on it.

## What it is

A planner and publisher for a small team's social media: campaigns, a shared calendar, posts that move from planned to written to sent to reviewed, partners asked to pass them on, measured links, and a connection for Claude. Each organisation installs its own copy into its own Google Cloud project with Terraform. There is no vendor service behind it.

## Decisions

**Each organisation runs its own install.** A hosted service would hold every organisation's posting tokens, would need Meta's App Review and Business Verification before any outside organisation could connect, and would pay and rebill X's per-post charges. With its own install an organisation registers its own developer apps, which need no review to post to its own accounts, and a breach or a suspended app affects only that organisation. The cost is that someone must run Terraform. Every table carries a workspace id, so a hosted version stays possible.

**Built for a cloud landing zone, not a single host.** The existing self-hosted tools (Postiz, Mixpost, BrightBean Studio) assume Docker Compose on one machine and local or S3 storage. This one assumes an existing project, a Shared VPC, customer-managed keys and Google sign-in, and where it can, it avoids needing an exception to an organisation's policies.

**Everything a person uses is behind Identity-Aware Proxy.** IAP sits directly on the pages' Cloud Run service with Google's managed sign-in, so only the identities the installer names get in. The API accepts calls only from the pages' service and checks IAP's signed header again. OAuth callbacks from the networks load in the signed-in person's browser, so they pass through IAP too.

**Two optional public services, each narrow.** `agents` serves the MCP endpoint other Claude clients call, and every call needs a token that only a signed-in person can issue. `go` only redirects measured links and counts the visit. Neither is created unless the installer gives it a hostname.

**A post is never sent twice without a person's say-so.** Of the networks, only Mastodon honours an idempotency key. So one attempt is made; if the outcome is unknown (a timeout, a dropped connection) the worker asks the network whether the post exists, and either confirms it or marks it failed for a person to retry.

**No passwords, and no secret values in Terraform.** The database uses IAM authentication on a private address. Developer-app credentials are Secret Manager secrets an operator fills in by hand, so their values never enter Terraform state. Connected-account tokens are encrypted with a per-record key wrapped by a KMS key before they reach the database, so a copy of the database alone is useless.

**Scheduling is a one-minute tick.** Cloud Scheduler calls the worker each minute; it claims due posts with row locks and sends one Cloud Task per account, or publishes them itself where the install has no queue.

**Media is private.** Instagram and Facebook fetch media from a URL, so the private bucket serves it through short-lived signed URLs.

**Work is content only.** The plan holds posts, dated events and asks of partners, not general tasks. A post is planned, written, sent and reviewed.

**A post made by hand is recorded, not resent.** People post outside the plan. Giving the link to such a post marks the planned one as out on the account the link is on, dated when it was posted, and takes any other accounts off it; nothing is sent. The app holds no id for that post on the network, so it never checks or deletes it there, even on an account it can post to.

**Partners are tracked, not contacted.** A partner is another organisation or person asked to pass a campaign on: a repost, a quote post, a shoutout. The app keeps their name, a note and their channels, what was asked in each campaign, and who on the team is asking. It sends nothing to a partner and keeps no contact details; the team messages them on their own channel. An ask is done only when the link to what the partner posted is recorded, and that link must be on a known network or on a server the partner has a channel on. A measured link made for an ask carries the partner's tag, so the visitors each partner sends can be told apart.

**Numbers are to be read by the app, not typed in.** Bluesky and Mastodon expose counts only, and X drops private metrics after 30 days, so the app will snapshot results on a schedule and keep its own history. This is not built yet.

**Links count visits without identifying visitors.** A visit records the time, the referring hostname, the kind of device and a hash made with a secret that is deleted after two days. No cookie is set and no address is stored. Single visits are kept 30 days, then only daily totals.

**A team's mark on its QR codes is plain shapes only.** A team may give one SVG to sit in the middle of its codes. An SVG can carry scripts and load other files, and the code is served from the app's own address, so only shapes are kept and anything else is refused with what to change. The squares under the mark are left out and the code is made at the highest error correction to make up for it, with the hole held under 15% of the code. The app carries no drawing library, so the page makes the PNG from the SVG; the API's own PNG is plain.

## What each network needs

| Network | Installer setup | Review gate | Cost | Posting |
|---|---|---|---|---|
| Bluesky | A few minutes per account: an app password | None | Free | By the app |
| Mastodon | None | None | Free | By the app (text only so far) |
| X | About 15 minutes: developer app, callback URL, credits | None | Pay per use | By the app, or by hand |
| Instagram | 1.5 to 3 hours with Facebook: Meta app, business portfolio, tester invites | None for own accounts | Free | By the app (professional accounts), or by hand |
| Facebook Pages | The same Meta app | See below | Free | By the app, or by hand |
| TikTok, YouTube, Reddit, Mobilizon | None | None | Free | By hand: the post's link is pasted back |
| In person (flyers, posters) | None | None | Free | By hand: marked done, no link |

Bluesky is proven in use. X, Instagram and Facebook are tested against stand-ins, not yet against the real networks.

### Bluesky

- **Sign-in:** an app password the person creates in Bluesky's settings. AT Protocol OAuth needs Bluesky's servers to fetch a document from the app's hostname without signing in, which IAP prevents.
- **Sessions are refreshed, not recreated:** creating one is limited to 30 per 5 minutes and 300 per day.
- **Link previews are sent with the post:** Bluesky builds no card for a link; the sender supplies the title, description and picture. The app reads them from the first link's page when the post goes out. A page or picture that cannot be read leaves a plain link and never stops the post. A post with its own image shows that image, not a card.

### Mastodon

- **Registration:** none. The app registers itself on a server the first time someone connects an account there.
- **Sign-in:** OAuth 2.0 authorization code. Tokens do not expire.
- **Limits** are per server and are read from the server.

### X

- **Registration:** by hand at console.x.com: accept the Developer Agreement, create an app, set the callback URL from the module's `redirect_uris` output, buy credits. Register it under the main account you post from.
- **Sign-in:** OAuth 2.0 with PKCE, scopes `tweet.read`, `tweet.write`, `users.read`, `media.write`, `offline.access`. Access tokens last two hours and are refreshed.
- **Cost:** X charges per post, and more for a post containing a link. The composer shows an estimate first; set a spending limit in X's console.
- **By hand instead:** an X account can be added without the developer app. Its posts wait on the to-do list with a link that opens X with the text filled in.

### Instagram and Facebook Pages

One Meta app covers both.

- **Registration:** by hand in the Meta App Dashboard, owned by a business portfolio (verification is not required). Use cases: "Manage everything on your Page" and "Manage messaging & content on Instagram". Sign-in is Facebook Login for Business with a login configuration.
- **Accounts:** Instagram professional accounts only, each linked to a Page and each having accepted an Instagram Tester invite. People who connect need a role on the app.
- **Standard Access is enough for your own accounts.** It needs no App Review and no Business Verification when everyone who authorises the app has a role on it, and it does not expire.
- **Publishing:** Instagram needs an image (JPEG) and is limited to about 100 API posts a day.
- **Open question: Facebook Page posts from an unpublished app.** Other self-hosted tools report that such posts are visible only to people with a role on the app until the app is switched to Live, and Meta's documentation disagrees with itself on whether going Live needs Business Verification. Test this on your own app before relying on Page posts: publish one, open its link signed out, and if it is hidden, try Go live and note what Meta asks for. Instagram is not known to be affected.
- **Upkeep:** Meta can deactivate an app with no activity for 90 days.

## Other tools considered

Postiz, Mixpost and BrightBean Studio were looked at as a base. None supports Cloud Storage; Postiz needs Temporal and Elasticsearch; Mixpost's free edition lacks Bluesky and Instagram; BrightBean has no X. Two of their choices were adopted: never republish automatically (BrightBean), and need no developer app for Mastodon or Bluesky.
