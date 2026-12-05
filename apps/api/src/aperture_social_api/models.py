"""Tables. Every row carries a workspace id: an install has one workspace today,
and a hosted version could have many without a rewrite."""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

DEFAULT_WORKSPACE = uuid.UUID("00000000-0000-0000-0000-000000000001")


class Base(DeclarativeBase):
    pass


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def _workspace() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("workspaces.id"), default=DEFAULT_WORKSPACE)


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = _created()
    # How the team's content should sound, and anything else a writer should
    # know: standing guidance for people and for connected agents.
    voice: Mapped[str] = mapped_column(Text, default="", server_default="")
    voice_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voice_updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    # The team's own mark for the middle of its QR codes: an SVG of plain
    # shapes, already cleaned (see qr.py). Empty: codes are plain.
    qr_mark: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Its longer side as a share of the code's, and the white around it.
    qr_mark_size: Mapped[float] = mapped_column(Float, default=0.24, server_default="0.24")
    qr_mark_pad: Mapped[str] = mapped_column(String(10), default="round", server_default="round")


class User(Base):
    """A person who has signed in through IAP. Created on first sight."""

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("workspace_id", "email"),)

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    email: Mapped[str] = mapped_column(String(320))
    # What teammates see. Empty until the person sets it; the email stands in.
    display_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    # Set when this is an extra sign-in of someone who already has a profile
    # (a shared mailbox they also sign in with). Everything done through it
    # belongs to that person. Null: this row is the person.
    person_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    # True on at most one row: the organisation's own identity (its shared
    # sign-in), which the official channels belong to. It is not a teammate.
    official: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[datetime] = _created()
    last_seen_at: Mapped[datetime] = _created()


class MastodonApp(Base):
    """The OAuth client this install registered on one Mastodon instance."""

    __tablename__ = "mastodon_apps"
    __table_args__ = (UniqueConstraint("workspace_id", "instance_url"),)

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    instance_url: Mapped[str] = mapped_column(String(300))
    client_id: Mapped[str] = mapped_column(String(300))
    client_secret_enc: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = _created()


class OAuthState(Base):
    """A sign-in round trip in progress; consumed by the callback."""

    __tablename__ = "oauth_states"

    state: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = _workspace()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    platform: Mapped[str] = mapped_column(String(20))
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _created()


class Account(Base):
    """A connected social account. Credentials are envelope-encrypted."""

    __tablename__ = "accounts"
    __table_args__ = (UniqueConstraint("workspace_id", "platform", "service_url", "remote_id"),)

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    platform: Mapped[str] = mapped_column(String(20))
    # The server the account lives on: a Mastodon instance or a Bluesky PDS.
    service_url: Mapped[str] = mapped_column(String(300))
    remote_id: Mapped[str] = mapped_column(String(300))
    handle: Mapped[str] = mapped_column(String(300))
    display_name: Mapped[str] = mapped_column(String(300), default="")
    credentials_enc: Mapped[bytes] = mapped_column(LargeBinary)
    # True: the app holds no credentials. Its person posts on the network
    # itself and pastes the post's link back here.
    manual: Mapped[bool] = mapped_column(default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | needs_reauth
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    # Null: an official channel of the organisation, open to the whole team.
    # Set: that person's own account. Others may draft for it; only they publish.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Media(Base):
    """An uploaded image. The bytes live in the media bucket under `object_name`."""

    __tablename__ = "media"

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    object_name: Mapped[str] = mapped_column(String(300))
    content_type: Mapped[str] = mapped_column(String(50))
    size: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()


class Post(Base):
    __tablename__ = "posts"
    __table_args__ = (Index("ix_posts_due", "status", "scheduled_at"),)

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    text: Mapped[str] = mapped_column(Text)
    media_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("media.id"))
    media_alt: Mapped[str] = mapped_column(String(1000), default="")
    # Null only on a draft that has no time yet. On a stub or a draft it is
    # when the post should be ready to go out.
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # stub -> draft -> scheduled -> publishing -> published | failed | partial; archived
    # A stub is a place held on the plan for a post nobody has written yet.
    status: Mapped[str] = mapped_column(String(20), default="scheduled")
    # What the post is for, in a line. All a stub has; optional afterwards.
    brief: Mapped[str] = mapped_column(String(500), default="", server_default="")
    # Who is responsible for getting it written. Null: its author.
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    # Set when the person responsible says a draft is ready to be scheduled.
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when its person has looked at how a post did after it went out.
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created()

    media: Mapped[Media | None] = relationship()
    author: Mapped[User] = relationship(foreign_keys=[author_id])
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    campaign: Mapped["Campaign | None"] = relationship()
    targets: Mapped[list["PostTarget"]] = relationship(
        back_populates="post", cascade="all, delete-orphan", order_by="PostTarget.created_at"
    )
    # Measured links made for this post: the QR code on a flyer, say.
    links: Mapped[list["Link"]] = relationship(viewonly=True, order_by="Link.created_at")


class PostTarget(Base):
    """One post going to one account.

    pending -> queued -> publishing -> published | failed | needs_reconcile
    manual -> published: on an account posted to by hand, it waits for its
    person to post it on the network and paste the link.
    Nothing is republished automatically: needs_reconcile is checked against
    the platform, which either confirms the post or marks it failed.
    """

    __tablename__ = "post_targets"
    __table_args__ = (
        UniqueConstraint("post_id", "account_id"),
        Index("ix_post_targets_status", "status", "attempted_at"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    post_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"))
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    # Chosen before the first attempt, so a repeat can never create a second post.
    idempotency_key: Mapped[str] = mapped_column(String(64))
    remote_id: Mapped[str | None] = mapped_column(String(300))
    remote_url: Mapped[str | None] = mapped_column(String(600))
    error: Mapped[str | None] = mapped_column(Text)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Recorded from a link to a post a person made themselves, so the app holds
    # no id for it on the network and can neither check nor remove it there.
    by_hand: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = _created()

    post: Mapped[Post] = relationship(back_populates="targets")
    account: Mapped[Account] = relationship()


# --- planning -------------------------------------------------------------------


class Campaign(Base):
    """A push with a goal: the thing posts, tasks, events and assets belong to.

    planning -> active -> completed; archived hides it without losing anything.
    """

    __tablename__ = "campaigns"
    __table_args__ = (UniqueConstraint("workspace_id", "slug"),)

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    name: Mapped[str] = mapped_column(String(200))
    # Lower case, hyphenated; becomes utm_campaign on measured links.
    slug: Mapped[str] = mapped_column(String(80))
    color: Mapped[str] = mapped_column(String(7), default="#4EB3E8")
    status: Mapped[str] = mapped_column(String(20), default="planning")
    starts_on: Mapped[date | None] = mapped_column(Date)
    ends_on: Mapped[date | None] = mapped_column(Date)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    brief: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()

    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])


class PlanItem(Base):
    """Work on the plan that is not itself a post: a task or a real-world event.

    idea -> todo -> doing -> done | cancelled. An item linked to a post is
    completed by the app when that post is published.
    """

    __tablename__ = "plan_items"
    __table_args__ = (Index("ix_plan_items_when", "workspace_id", "starts_at"),)

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL")
    )
    kind: Mapped[str] = mapped_column(String(20), default="task")  # task | event
    title: Mapped[str] = mapped_column(String(300))
    notes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="todo")
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    # A task's due time, or an event's start. ends_at is for events.
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    place: Mapped[str] = mapped_column(String(300), default="")
    post_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("posts.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who closed it, or null with completed_via "published" when the app did.
    completed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    completed_via: Mapped[str | None] = mapped_column(String(20))

    campaign: Mapped[Campaign | None] = relationship()
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])


class Comment(Base):
    """A note from one teammate to the rest, on a campaign, item or post."""

    __tablename__ = "comments"
    __table_args__ = (Index("ix_comments_subject", "subject_type", "subject_id", "created_at"),)

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    subject_type: Mapped[str] = mapped_column(String(20))  # campaign | item | post
    subject_id: Mapped[uuid.UUID] = mapped_column()
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    body: Mapped[str] = mapped_column(Text)
    mentions: Mapped[list[str]] = mapped_column(JSONB, default=list)  # user ids
    created_at: Mapped[datetime] = _created()

    author: Mapped[User] = relationship()


class Activity(Base):
    """What happened, for the team to read back. actor_id is null when the app
    acted by itself (a post went out, a task closed because it did)."""

    __tablename__ = "activity"
    __table_args__ = (Index("ix_activity_recent", "workspace_id", "created_at"),)

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL")
    )
    subject_type: Mapped[str] = mapped_column(String(20))
    subject_id: Mapped[uuid.UUID] = mapped_column()
    action: Mapped[str] = mapped_column(String(40))
    summary: Mapped[str] = mapped_column(String(400))
    # The sign-in used, when it was not the person's own (see User.person_id).
    via: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[datetime] = _created()

    actor: Mapped[User | None] = relationship()


# --- agents ---------------------------------------------------------------------
# Another Claude connects by URL and acts as the person who approved it.


class AgentClient(Base):
    """An MCP client that registered itself (its id is the OAuth client id)."""

    __tablename__ = "agent_clients"

    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(String(200), default="")
    redirect_uris: Mapped[list[str]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = _created()


class AgentConnection(Base):
    """One approved connection: this client acts as this person until revoked."""

    __tablename__ = "agent_connections"

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_clients.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(200))
    # Off: the agent plans, writes and marks ready; a person schedules.
    may_schedule: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[datetime] = _created()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship()


class AgentRequest(Base):
    """A connection being asked for: waits for a signed-in person to approve it,
    then carries the one-time code the client exchanges for its tokens."""

    __tablename__ = "agent_requests"

    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_clients.id"))
    redirect_uri: Mapped[str] = mapped_column(String(600))
    state: Mapped[str | None] = mapped_column(Text)
    code_challenge: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Set on approval.
    code_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_connections.id", ondelete="CASCADE")
    )
    # Approved, denied or exchanged: it cannot be answered or used again.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    client: Mapped[AgentClient] = relationship()


class AgentToken(Base):
    """An access or refresh token, kept only as its SHA-256."""

    __tablename__ = "agent_tokens"

    hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_connections.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(10))  # access | refresh
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # A refresh token is used once; a second use means it leaked.
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


# --- partners ---------------------------------------------------------------------
# Other organisations and people a campaign asks to pass its content on.


class Partner(Base):
    """Someone outside the team with channels of their own. No contact details
    are kept: a partner is reached through their channels."""

    __tablename__ = "partners"
    __table_args__ = (UniqueConstraint("workspace_id", "slug"),)

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    name: Mapped[str] = mapped_column(String(200))
    # Lower case, hyphenated, set once; becomes utm_source on a link made for them.
    slug: Mapped[str] = mapped_column(String(80))
    notes: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    channels: Mapped[list["PartnerChannel"]] = relationship(
        back_populates="partner", cascade="all, delete-orphan", order_by="PartnerChannel.created_at"
    )


class PartnerChannel(Base):
    """One of a partner's accounts on a network."""

    __tablename__ = "partner_channels"
    __table_args__ = (UniqueConstraint("partner_id", "platform", "service_url", "handle"),)

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    partner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partners.id", ondelete="CASCADE"))
    platform: Mapped[str] = mapped_column(String(20))
    service_url: Mapped[str] = mapped_column(String(300))
    handle: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = _created()

    partner: Mapped[Partner] = relationship(back_populates="channels")


class Ask(Base):
    """Something a campaign asks of a partner: repost this, give us a shoutout.

    to_ask -> asked -> agreed -> done, or declined. It is done when a link to
    what the partner posted is recorded (an Engagement), never by hand.
    """

    __tablename__ = "asks"
    __table_args__ = (Index("ix_asks_campaign", "campaign_id"), Index("ix_asks_partner", "partner_id"))

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    campaign_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"))
    partner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partners.id"))
    # The post of ours it is about, if it is about one.
    post_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("posts.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(20), default="repost")
    note: Mapped[str] = mapped_column(String(500), default="", server_default="")
    status: Mapped[str] = mapped_column(String(20), default="to_ask")
    # Who on the team is doing the asking.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    due_on: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    asked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    campaign: Mapped[Campaign] = relationship()
    partner: Mapped[Partner] = relationship()
    post: Mapped["Post | None"] = relationship()
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    engagements: Mapped[list["Engagement"]] = relationship(
        back_populates="ask", cascade="all, delete-orphan", order_by="Engagement.created_at"
    )
    # Measured links made for this partner in this campaign.
    links: Mapped[list["Link"]] = relationship(
        viewonly=True, order_by="Link.created_at", back_populates="ask"
    )


class Engagement(Base):
    """What a partner actually posted: the link to it on their channel."""

    __tablename__ = "engagements"
    __table_args__ = (UniqueConstraint("ask_id", "url"),)

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    ask_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("asks.id", ondelete="CASCADE"))
    channel_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("partner_channels.id", ondelete="SET NULL")
    )
    platform: Mapped[str] = mapped_column(String(20))
    url: Mapped[str] = mapped_column(String(600))
    recorded_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()

    ask: Mapped[Ask] = relationship(back_populates="engagements")
    channel: Mapped[PartnerChannel | None] = relationship()


# --- measured links ---------------------------------------------------------------
# A short address on the install's own domain that counts who follows it.
# A QR code is one of these, drawn.


class Link(Base):
    __tablename__ = "links"

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    # What follows the short hostname. Never changes: it may be in print.
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    destination: Mapped[str] = mapped_column(String(2000))
    label: Mapped[str] = mapped_column(String(200), default="")
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL")
    )
    # Where the link is used: a network's key, "print", or empty.
    channel: Mapped[str] = mapped_column(String(20), default="", server_default="")
    # The one post it was made for, if any: what is printed on that flyer.
    post_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("posts.id", ondelete="SET NULL"), index=True
    )
    # The partner ask it was made for, if any: visits then count as that partner's.
    ask_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("asks.id", ondelete="SET NULL"), index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    # Archived: the address stops working and frees nothing; a slug is never reused.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    campaign: Mapped[Campaign | None] = relationship()
    ask: Mapped[Ask | None] = relationship(back_populates="links")


class Click(Base):
    """One follow of a link, kept for 30 days. No address, no cookie: `visitor`
    is a hash that cannot be tied to a person and changes every day."""

    __tablename__ = "clicks"
    __table_args__ = (Index("ix_clicks_link", "link_id", "at"),)

    id: Mapped[uuid.UUID] = _pk()
    link_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("links.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    referrer_host: Mapped[str] = mapped_column(String(255), default="")
    device: Mapped[str] = mapped_column(String(10), default="")  # phone | tablet | desktop
    # A link-preview fetch or other program: redirected, kept out of the counts.
    robot: Mapped[bool] = mapped_column(default=False)
    visitor: Mapped[str] = mapped_column(String(64), default="")


class LinkDay(Base):
    """What is left of a day's clicks once they are a month old: the totals."""

    __tablename__ = "link_days"

    link_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("links.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    visitors: Mapped[int] = mapped_column(Integer, default=0)


class LinkSalt(Base):
    """The day's secret behind the visitor hash. Deleted after two days, after
    which nobody, the app included, can work a hash back to anything."""

    __tablename__ = "link_salts"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    salt: Mapped[str] = mapped_column(String(64))
