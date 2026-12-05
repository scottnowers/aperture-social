"""The publishing loop.

  tick      claims posts whose time has come and queues one task per account;
            also re-queues tasks that never arrived and reconciles unknowns
  publish   one target: claim it, call the network, record the outcome

A target is only ever sent while it is `queued`, and it leaves that state
before the network is called. Whatever happens next, it is not sent again
without either a person or an idempotency key making that safe.
"""

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from . import appsecrets, crypto, db, media
from .config import Settings
from .models import Account, Activity, Ask, Campaign, Media, PlanItem, Post, PostTarget
from .platforms import ADAPTERS, net
from .platforms.base import (
    AccountContext,
    AmbiguousError,
    Content,
    Image,
    PublishError,
    ReauthRequired,
)

log = logging.getLogger("uvicorn.error")

REQUEUE_AFTER = timedelta(minutes=3)  # queued, but the task never reached the worker
STUCK_AFTER = timedelta(minutes=5)  # publishing, but the worker never reported back
ORPHAN_AFTER = timedelta(days=1)  # an uploaded image that never became a post
BATCH = 50


def account_context_key(account: Account) -> str:
    return f"account:{account.workspace_id}:{account.platform}:{account.remote_id}"


def now() -> datetime:
    return datetime.now(UTC)


# --- tick ---------------------------------------------------------------------


async def tick(settings: Settings) -> dict[str, int]:
    queued = await claim_due(settings)
    queued += await requeue_lost(settings)
    for target_id in queued:
        await enqueue(settings, target_id)
    reconciled = await reconcile_unknown(settings)
    await purge_orphan_media(settings)
    return {"queued": len(queued), "reconciled": reconciled}


async def claim_due(settings: Settings) -> list[uuid.UUID]:
    """Move due posts to `publishing` and their targets to `queued`."""
    async with db.session(settings) as s:
        posts = (
            await s.scalars(
                select(Post)
                .where(Post.status == "scheduled", Post.scheduled_at <= now())
                .order_by(Post.scheduled_at)
                .limit(BATCH)
                .with_for_update(skip_locked=True)
                .options(selectinload(Post.targets))
            )
        ).all()
        target_ids = []
        for post in posts:
            post.status = "publishing"
            for target in post.targets:
                if target.status == "pending":
                    target.status, target.queued_at = "queued", now()
                    target_ids.append(target.id)
        await s.flush()
        for post in posts:
            # Nothing for the worker to send (every target is posted by hand
            # and already done): give the post its outcome now.
            await _settle_post(s, post.id)
        return target_ids


async def requeue_lost(settings: Settings) -> list[uuid.UUID]:
    """Targets queued a while ago whose task never arrived. Safe to queue
    again: publish() only acts on a target that is still `queued`."""
    async with db.session(settings) as s:
        targets = (
            await s.scalars(
                select(PostTarget)
                .where(PostTarget.status == "queued", PostTarget.queued_at < now() - REQUEUE_AFTER)
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for target in targets:
            target.queued_at = now()
        return [t.id for t in targets]


async def enqueue(settings: Settings, target_id: uuid.UUID) -> None:
    if not settings.tasks_queue:
        await publish(settings, target_id)  # local development and tests
        return
    from google.cloud import tasks_v2

    global _tasks
    if _tasks is None:
        _tasks = tasks_v2.CloudTasksAsyncClient()
    try:
        await _tasks.create_task(
            parent=settings.tasks_queue,
            task={
                "http_request": {
                    "http_method": tasks_v2.HttpMethod.POST,
                    "url": f"{settings.worker_url}/internal/publish",
                    "headers": {"Content-Type": "application/json"},
                    "body": json.dumps({"target_id": str(target_id)}).encode(),
                    "oidc_token": {
                        "service_account_email": settings.tasks_invoker,
                        "audience": settings.worker_url,
                    },
                }
            },
        )
    except Exception:  # noqa: BLE001 - the target stays queued; the next tick retries
        log.exception("could not enqueue target %s", target_id)


_tasks = None


# --- publish ------------------------------------------------------------------


async def publish(settings: Settings, target_id: uuid.UUID) -> str:
    """Publish one target. Returns its resulting status."""
    # 1. Claim it. After this commit it can never be sent a second time by a
    #    duplicate task, a retry or a concurrent worker.
    async with db.session(settings) as s:
        target = await s.scalar(
            select(PostTarget)
            .where(PostTarget.id == target_id)
            .with_for_update()
            .options(
                selectinload(PostTarget.post).selectinload(Post.media),
                selectinload(PostTarget.account),
            )
        )
        if target is None or target.status != "queued":
            return target.status if target else "missing"
        target.status, target.attempted_at = "publishing", now()
        account, key = target.account, target.idempotency_key
        content = _content(settings, target.post)

    # 2. Call the network, outside any transaction.
    adapter = ADAPTERS[account.platform]
    context = await _context(settings, account)
    outcome: dict = {}
    try:
        async with net.client() as http:
            context = await refresh(settings, account, context, http)
            published = await adapter.publish(http, context, content, key)
        outcome = {
            "status": "published",
            "remote_id": published.remote_id,
            "remote_url": published.remote_url,
            "published_at": now(),
            "error": None,
        }
    except AmbiguousError as exc:
        outcome = {"status": "needs_reconcile", "error": str(exc)}
    except ReauthRequired as exc:
        outcome = {"status": "failed", "error": str(exc), "reauth": True}
    except PublishError as exc:
        outcome = {"status": "failed", "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - unknown failure: do not assume it was not sent
        log.exception("publishing target %s", target_id)
        outcome = {"status": "needs_reconcile", "error": f"{type(exc).__name__}: {exc}"}

    # 3. Record the outcome.
    await _record(settings, target_id, account, context, outcome)
    return outcome["status"]


def _content(settings: Settings, post: Post) -> Content:
    """What an adapter is given to publish. The image is fetched only if asked for."""
    if post.media is None:
        return Content(text=post.text)
    store, name = media.storage(settings), post.media.object_name
    return Content(
        text=post.text,
        image=Image(
            content_type=post.media.content_type,
            size=post.media.size,
            alt=post.media_alt,
            url=lambda: store.signed_url(name),
            load=lambda: store.get(name),
        ),
    )


async def _context(settings: Settings, account: Account) -> AccountContext:
    credentials = await crypto.unseal(settings, account.credentials_enc, account_context_key(account))
    return AccountContext(
        service_url=account.service_url,
        remote_id=account.remote_id,
        handle=account.handle,
        credentials=credentials,
    )


async def refresh(
    settings: Settings, account: Account, context: AccountContext, http
) -> AccountContext:
    """Make sure the account's tokens are current, for networks whose tokens
    expire and whose refresh token works only once (X).

    The refresh happens while holding a lock on the account row and the new
    tokens are stored before the lock is released, so two publishes can never
    spend the same refresh token and a crash cannot lose the new one.
    Raises ReauthRequired, after marking the account, if the network refuses."""
    adapter = ADAPTERS[account.platform]
    if not hasattr(adapter, "refresh") or not adapter.stale(context.credentials):
        return context
    try:
        app = {name: await appsecrets.read(settings, name) for name in adapter.app_secrets}
    except appsecrets.MissingSecret as exc:
        raise PublishError(f"The developer app secret {exc} has no value") from exc
    reauth: ReauthRequired | None = None
    async with db.session(settings) as s:
        row = await s.get(Account, account.id, with_for_update=True, populate_existing=True)
        current = await _context(settings, row)  # another worker may have refreshed already
        current.app = app
        if adapter.stale(current.credentials):
            try:
                await adapter.refresh(http, current)
            except ReauthRequired as exc:
                row.status, reauth = "needs_reauth", exc
            else:
                row.credentials_enc = await crypto.seal(
                    settings, current.credentials, account_context_key(row)
                )
                current.credentials_changed = False  # already stored
    if reauth:
        raise reauth
    return current


async def _record(
    settings: Settings,
    target_id: uuid.UUID,
    account: Account,
    context: AccountContext,
    outcome: dict,
) -> None:
    reauth = outcome.pop("reauth", False)
    sealed = (
        await crypto.seal(settings, context.credentials, account_context_key(account))
        if context.credentials_changed
        else None
    )
    async with db.session(settings) as s:
        target = await s.get(PostTarget, target_id, with_for_update=True)
        for field, value in outcome.items():
            setattr(target, field, value)
        if sealed or reauth:
            values: dict = {}
            if sealed:
                values["credentials_enc"] = sealed
            if reauth:
                values["status"] = "needs_reauth"
            await s.execute(update(Account).where(Account.id == account.id).values(**values))
        await _settle_post(s, target.post_id)


def note(s: AsyncSession, subject, action: str, summary: str, *, actor=None) -> None:
    """Add a line to the activity log. `actor` is the person (a User), or None
    when the app acted by itself."""
    kind = {Campaign: "campaign", PlanItem: "item", Post: "post", Ask: "ask"}[type(subject)]
    s.add(
        Activity(
            workspace_id=subject.workspace_id,
            actor_id=actor.id if actor else None,
            via=getattr(actor, "via", None),
            campaign_id=subject.id if kind == "campaign" else subject.campaign_id,
            subject_type=kind,
            subject_id=subject.id,
            action=action,
            summary=summary[:400],
        )
    )


async def _complete_linked_items(s: AsyncSession, post: Post) -> None:
    """A plan item that was waiting on this post is done now that it is out."""
    items = await s.scalars(
        select(PlanItem)
        .where(PlanItem.post_id == post.id, PlanItem.status.not_in(("done", "cancelled")))
        .with_for_update()
    )
    for item in items:
        item.status, item.completed_at, item.completed_via = "done", now(), "published"
        note(s, item, "status", f"“{item.title}” completed: its post was published")


async def _settle_post(s: AsyncSession, post_id: uuid.UUID) -> None:
    """Once every target has a final state, give the post its overall status.
    A post with nothing left on any network is archived."""
    post = await s.get(Post, post_id, options=[selectinload(Post.targets)], populate_existing=True)
    states = {t.status for t in post.targets}
    # `manual`: waiting for its person to post it by hand.
    if states & {"pending", "queued", "publishing", "needs_reconcile", "manual"}:
        return
    was = post.status
    live = states - {"deleted"}  # deleted: was published, no longer on the network
    if not live or ("deleted" in states and "published" not in live):
        post.status = "archived"
    elif live == {"published"}:
        post.status = "published"
    elif "published" in live:
        post.status = "partial"
    else:
        post.status = "failed"
    if post.status != was and post.status in ("published", "partial", "failed"):
        text = " ".join((post.text or post.brief).split())
        outcome = {
            "published": "published",
            "partial": "published on some networks only",
            "failed": "failed to publish",
        }[post.status]
        note(s, post, post.status, f"Post “{text[:60]}{'…' if len(text) > 60 else ''}” {outcome}")
    if post.status == "published" and was != "published":
        await _complete_linked_items(s, post)


# --- reconcile ----------------------------------------------------------------


async def reconcile_unknown(settings: Settings) -> int:
    """Resolve targets whose outcome is unknown by asking the network."""
    async with db.session(settings) as s:
        # A worker that died mid-publish leaves `publishing` behind.
        await s.execute(
            update(PostTarget)
            .where(PostTarget.status == "publishing", PostTarget.attempted_at < now() - STUCK_AFTER)
            .values(status="needs_reconcile", error="The worker stopped before reporting a result")
        )
        targets = (
            await s.scalars(
                select(PostTarget)
                .where(PostTarget.status == "needs_reconcile")
                .limit(BATCH)
                .with_for_update(skip_locked=True)
                .options(
                    selectinload(PostTarget.post).selectinload(Post.media),
                    selectinload(PostTarget.account),
                )
            )
        ).all()
        work = [
            (t.id, t.account, _content(settings, t.post), t.idempotency_key, t.attempted_at)
            for t in targets
        ]

    resolved = 0
    for target_id, account, content, key, attempted_at in work:
        adapter = ADAPTERS[account.platform]
        context = await _context(settings, account)
        try:
            async with net.client() as http:
                context = await refresh(settings, account, context, http)
                found = await adapter.reconcile(http, context, content, key, attempted_at)
        except (AmbiguousError, ReauthRequired):
            continue  # still unknown; ask again next tick, or once reconnected
        except PublishError as exc:
            outcome = {"status": "failed", "error": str(exc)}
        except Exception:  # noqa: BLE001
            log.exception("reconciling target %s", target_id)
            continue
        else:
            outcome = (
                {
                    "status": "published",
                    "remote_id": found.remote_id,
                    "remote_url": found.remote_url,
                    "published_at": now(),
                    "error": None,
                }
                if found
                else {"status": "failed", "error": "The network confirms this was not posted"}
            )
        await _record(settings, target_id, account, context, outcome)
        resolved += 1
    return resolved


# --- sync and delete ------------------------------------------------------------


class PostBusy(Exception):
    """The post is still being published; wait for it to finish."""


async def _published_targets(settings: Settings, post_id: uuid.UUID, workspace_id: uuid.UUID):
    """The post's status and its targets that are on a network, or None if no such post."""
    async with db.session(settings) as s:
        post = await s.get(
            Post,
            post_id,
            options=[selectinload(Post.targets).selectinload(PostTarget.account)],
            populate_existing=True,
        )
        if post is None or post.workspace_id != workspace_id:
            return None
        return post.status, [t for t in post.targets if t.status == "published"]


async def sync_post(settings: Settings, post_id: uuid.UUID, workspace_id: uuid.UUID) -> dict | None:
    """Ask each network whether the post is still there. A post removed on the
    network is marked deleted here; one removed everywhere becomes archived.
    Returns counts, or None if there is no such post."""
    found = await _published_targets(settings, post_id, workspace_id)
    if found is None:
        return None
    _, targets = found
    result = {"checked": 0, "deleted": 0, "unknown": 0}
    for target in targets:
        if target.account.manual or target.by_hand:
            continue  # posted by hand: the app cannot ask the network about it
        context = await _context(settings, target.account)
        try:
            async with net.client() as http:
                context = await refresh(settings, target.account, context, http)
                present = await ADAPTERS[target.account.platform].exists(
                    http, context, target.remote_id or "", target.idempotency_key
                )
        except (AmbiguousError, PublishError):
            result["unknown"] += 1  # could not tell: leave it as it is
            continue
        result["checked"] += 1
        if not present:
            result["deleted"] += 1
            await _record(
                settings, target.id, target.account, context, {"status": "deleted", "error": None}
            )
    return result


async def delete_post(settings: Settings, post_id: uuid.UUID, workspace_id: uuid.UUID) -> str | None:
    """Delete a post. What that means depends on where it is:

      scheduled            cancelled and removed
      on a network         removed from every network, then kept here as archived
      archived or failed   nothing is on any network: removed from the app

    Returns "cancelled", "archived" or "removed"; None if there is no such post.
    Raises PostBusy while publishing, and PublishError or AmbiguousError if a
    network would not delete (the post is then left as it was there).
    """
    found = await _published_targets(settings, post_id, workspace_id)
    if found is None:
        return None
    status, targets = found
    if status == "publishing":
        # Waiting only on someone to post by hand is not busy: give that up.
        async with db.session(settings) as s:
            post = await s.get(
                Post, post_id, options=[selectinload(Post.targets)], with_for_update=True
            )
            if {t.status for t in post.targets} & {"pending", "queued", "publishing", "needs_reconcile"}:
                raise PostBusy()
            for target in post.targets:
                if target.status == "manual":
                    target.status, target.error = "failed", "Not posted: the post was removed"
            await s.flush()
            await _settle_post(s, post_id)
        status, targets = await _published_targets(settings, post_id, workspace_id)

    if status == "scheduled" or not targets:
        async with db.session(settings) as s:
            post = await s.get(Post, post_id, with_for_update=True)
            if post.status == "publishing" or (status == "scheduled" and post.status != "scheduled"):
                raise PostBusy()  # the tick claimed it while we were looking
            media_id = post.media_id
            await s.delete(post)
        if media_id:
            await drop_media(settings, media_id)
        return "cancelled" if status == "scheduled" else "removed"

    for target in targets:
        if target.account.manual or target.by_hand:
            # Posted by hand, so only its person can take it down on the network.
            async with db.session(settings) as s:
                row = await s.get(PostTarget, target.id, with_for_update=True)
                row.status, row.error = "deleted", None
                await s.flush()
                await _settle_post(s, post_id)
            continue
        context = await _context(settings, target.account)
        async with net.client() as http:
            context = await refresh(settings, target.account, context, http)
            await ADAPTERS[target.account.platform].delete(
                http, context, target.remote_id or "", target.idempotency_key
            )
        await _record(settings, target.id, target.account, context, {"status": "deleted", "error": None})
    return "archived"


# --- media ----------------------------------------------------------------------


async def drop_media(settings: Settings, media_id: uuid.UUID) -> None:
    """Remove an image that no post uses any more, from the table and the bucket."""
    async with db.session(settings) as s:
        item = await s.get(Media, media_id, with_for_update=True)
        if item is None or await s.scalar(select(Post.id).where(Post.media_id == media_id).limit(1)):
            return
        name = item.object_name
        await s.delete(item)
    try:
        await media.storage(settings).delete(name)
    except Exception:  # noqa: BLE001 - the row is gone; a stray object is harmless and private
        log.exception("could not delete media object %s", name)


async def purge_orphan_media(settings: Settings) -> None:
    """Images uploaded in the composer and then abandoned."""
    async with db.session(settings) as s:
        ids = (
            await s.scalars(
                select(Media.id)
                .where(
                    Media.created_at < now() - ORPHAN_AFTER,
                    ~select(Post.id).where(Post.media_id == Media.id).exists(),
                )
                .limit(BATCH)
            )
        ).all()
    for media_id in ids:
        await drop_media(settings, media_id)
