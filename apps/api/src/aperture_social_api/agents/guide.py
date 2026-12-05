"""What an agent is told: the rules, in words, and for every post the actions
open on it. Built from the same facts the pages enforce, so it cannot drift."""

from ..api import MANUAL_HOSTS, network_rules
from ..config import Settings
from ..models import User
from ..platforms import ADAPTERS

# Done in person: nothing goes online, so there is no link to record.
NO_LINK = tuple(n for n, hosts in MANUAL_HOSTS.items() if hosts is None)

INSTRUCTIONS = (
    "Aperture Social is where a small team plans the content of a social media "
    "campaign, writes it, sends it and looks at how it did. You act as the person "
    "who approved this connection. Call `guide` first: it says who that is, what "
    "you may do, how the team wants its content to sound, how a post moves from planned "
    "to reviewed, and what each network accepts."
)

STEPS = {
    "to write": "A place held on the plan: a line on what the post is for, and usually a date. "
    "Nobody has written it yet. Write it with `write_post`.",
    "to finish": "A draft. Edit it with `write_post`; when it is right, `mark_ready`.",
    "ready to schedule": "Its person has said it is ready. A person schedules it from the "
    "Publish page (or you do, with `schedule_post`, if this connection may schedule).",
    "scheduled": "It has a time and goes out by itself to accounts the app posts to.",
    "to post by hand": "Scheduled, and at least one of its accounts is posted to by hand: its "
    "person posts it on the network themselves, then the post's link is recorded with `record_posted`. "
    "Something done in person is recorded the same way, with a note and no link.",
    "publishing": "Going out now. Wait.",
    "to review": "It is out. Its person looks at how it did, then `mark_reviewed`.",
    "done": "Out and reviewed.",
    "failed": "A network refused it. A person retries or removes it from the Publish page.",
    "archived": "Taken down or cancelled. Kept for the record.",
}


def name_of(person: dict | None) -> dict | None:
    """A teammate as an agent sees them: no email address."""
    if not person:
        return None
    return {"id": person["id"], "name": person["name"], **({"me": True} if person.get("me") else {})}


def may_schedule(user: User) -> bool:
    agent = getattr(user, "agent", None)
    return agent is None or agent.may_schedule


def step_of(post: dict) -> str:
    status = post["status"]
    waiting_by_hand = any(t["status"] == "manual" for t in post["targets"])
    if status == "stub":
        return "to write"
    if status == "draft":
        return "ready to schedule" if post["ready"] else "to finish"
    if status in ("scheduled", "publishing"):
        return "to post by hand" if waiting_by_hand else status
    if status in ("published", "partial"):
        return "done" if post["reviewed"] else "to review"
    return status  # failed | archived


ASK_STEPS = {
    "to_ask": "Nobody has contacted the partner yet. A person does, on the partner's own "
    "channel; then `update_ask` with status `asked`.",
    "asked": "The partner has been contacted. When they answer, `update_ask` with status "
    "`agreed` or `declined`.",
    "agreed": "They said yes. Once they have posted, record the link with `record_engagement`.",
    "done": "A link to what they posted is recorded. More links can be added if they "
    "posted on several networks.",
    "declined": "They said no. Kept for the record.",
}


def ask_actions(ask: dict) -> list[dict]:
    """The tools that apply to an ask of a partner now."""

    def can(tool: str, note: str) -> dict:
        return {"tool": tool, "allowed": True, "note": note}

    record = can("record_engagement", "Once they have posted, give the https link to their post.")
    return {
        "to_ask": [
            can(
                "update_ask",
                "status=asked, but only once a person has really contacted them. You cannot "
                "contact a partner yourself.",
            )
        ],
        "asked": [can("update_ask", "status=agreed or status=declined, as they answered."), record],
        "agreed": [record],
        "done": [can("record_engagement", "Only if they posted somewhere else as well.")],
        "declined": [can("update_ask", "status=to_ask if it is worth asking again.")],
    }.get(ask["status"], [])


NOT_ALLOWED = (
    "This connection may not schedule. A person schedules from the Publish page, or its "
    "person switches on “may schedule” for it on the Claude connections page."
)


def next_actions(post: dict, user: User) -> list[dict]:
    """The tools that apply to this post now, each allowed or not, and why not."""
    step, allowed = step_of(post), may_schedule(user)

    def can(tool: str, note: str = "") -> dict:
        return {"tool": tool, "allowed": True, **({"note": note} if note else {})}

    def cannot(tool: str, why: str) -> dict:
        return {"tool": tool, "allowed": False, "why": why}

    def schedule() -> dict:
        if not post["targets"]:
            return cannot("schedule_post", "Choose its accounts first, with write_post.")
        return can("schedule_post") if allowed else cannot("schedule_post", NOT_ALLOWED)

    already = can(
        "record_posted",
        "Only if a person has already posted it themselves: give this post_id and the "
        "link. It becomes published; nothing is sent.",
    )
    if step == "to write":
        return [can("write_post", "Give it its words. It becomes a draft."), already]
    if step == "to finish":
        return [can("write_post"), can("mark_ready"), schedule(), already]
    if step == "ready to schedule":
        return [can("write_post"), can("mark_ready", "ready=false takes it back."), schedule(), already]
    if step in ("scheduled", "to post by hand"):
        out = []
        if post["status"] == "scheduled":
            out.append(can("write_post") if allowed else cannot("write_post", NOT_ALLOWED))
        for t in post["targets"]:
            if t["status"] != "manual":
                continue
            if t["owner_id"] and t["owner_id"] != str(user.id):
                out.append(
                    cannot("record_posted", f"{t['handle']} is someone's own account: they post it.")
                )
            else:
                out.append(
                    can(
                        "record_posted",
                        f"Once {t['handle']} has been done in person, record it with a note "
                        f"on where it went and no link (target_id {t['id']})."
                        if t["platform"] in NO_LINK
                        else f"Once it has been posted on {t['platform']} as {t['handle']}, "
                        f"record its link (target_id {t['id']}).",
                    )
                )
        return [*out, already] if step == "scheduled" else out
    if step == "to review":
        return [can("mark_reviewed")]
    return []


def guide(settings: Settings, user: User, me: dict, accounts: list[dict], voice: str) -> dict:
    allowed = may_schedule(user)
    agent = getattr(user, "agent", None)
    return {
        "what_this_is": (
            "A team's plan for the content of a social media campaign: campaigns, the posts "
            "in them, dated events, and the partners asked to pass that content on. The only "
            "work here is content: plan a post, write it, send it, review it, and ask partners "
            "to share it. It is not a general task list."
        ),
        "you_act_as": {
            **me,
            "connection": agent.name if agent else None,
            "note": "Everything you do is recorded in the team's activity log as this person, "
            "through this connection.",
        },
        "you_may": [
            "read campaigns, the calendar, posts, accounts and people",
            "create and edit campaigns and dated events",
            "plan posts, write and edit drafts, mark them ready, comment",
            "record the link of a post a person made by hand, at any step before it is out or "
            "for a post that was never in the plan, and mark a post reviewed",
            "keep the list of partners, add asks of partners to a campaign, move an ask on "
            "as a person reports it, and record the link to what a partner posted",
            *(
                ["make measured short links (`create_link`) and read how often each is followed"]
                if settings.links_url
                else []
            ),
            *(["schedule posts and edit scheduled ones (this connection may schedule)"] if allowed else []),
        ],
        "you_may_not": [
            *([] if allowed else ["schedule a post or edit a scheduled one: " + NOT_ALLOWED]),
            "attach an image: a person adds it on the Publish page. A network that needs an "
            "image (see networks) cannot be scheduled until then",
            "delete anything, connect or remove accounts, or change people",
            "contact a partner: a person does that, on the partner's own channel. Never mark an "
            "ask `asked` or `agreed` unless a person has told you it happened",
            "create general tasks: the plan holds posts, dated events and asks of partners only",
        ],
        "voice": {
            "what_this_is": "The team's own standing guidance for whoever writes its content: "
            "how it should sound, what to say and what to avoid. Follow it in every post you "
            "write or edit. Where a campaign's brief says something more specific, the brief wins "
            "for that campaign. Only people change it, on the Voice page.",
            "text": voice or None,
            **({} if voice else {"note": "The team has not written one yet. Ask before assuming a tone."}),
        },
        "post_steps": STEPS,
        "partners": {
            "what_this_is": "Other organisations and people the team asks to pass a campaign "
            "on: a repost, a quote post, a shoutout, a post of their own. A partner is a name, a "
            "note and their channels; the team reaches them through those channels. An ask "
            "belongs to one campaign and one partner, may point at one of the team's posts, and "
            "has a person who does the asking.",
            "ask_steps": ASK_STEPS,
            "links": (
                "To tell one partner's visitors from another's, make a measured link for the "
                "ask with `create_link` and its `ask_id`, and give the partner that link to post."
                if settings.links_url
                else "This install has no short links, so a partner's visitors are not counted."
            ),
        },
        "how_to_work": [
            "Start from `list_campaigns` and `get_campaign`: the brief says what the campaign is "
            "for, the events are its fixed dates, and its posts show what is planned.",
            "`list_todo` is what is waiting on you (the person you act as).",
            "Every post you are given carries `step` and `next`: the tools that apply to it now, "
            "and for any that is not allowed, why. Follow `next` instead of guessing.",
            "`get_campaign` also lists the asks of partners in it, each with `next`. Before "
            "adding a partner, look in `list_partners`: use the one that is there.",
            "To add to the plan, `plan_post` with a line on what the post is for and when it "
            "should be ready. Add the words then or later with `write_post`.",
            "When a person says they have already posted something, do not schedule it: "
            "`record_posted` with its link (and the post it was, if it is in the plan) lines the "
            "plan up with what is out.",
            "Write to the limits of the accounts the post names (see networks). A draft may "
            "break them; scheduling is refused until it fits.",
            "Times are ISO 8601 with a time zone, e.g. 2027-06-14T09:00:00-07:00. Dates are YYYY-MM-DD.",
            "An error is a sentence saying what to change. Read it and correct the call.",
        ],
        "accounts": accounts,
        "account_kinds": {
            "official": "A channel of the organisation. Anyone on the team may publish to it.",
            "yours": "The own account of the person you act as.",
            "someone else's": "Another person's own account. You may draft for it; only they publish.",
            "by hand": "The app holds no sign-in for it. Its person posts on the network "
            "themselves and the post's link is recorded afterwards. An in-person account "
            "(flyers, a noticeboard) is the same without a link: it is recorded as done. What "
            "is printed usually carries a QR code: make its measured link with `create_link` and "
            "the post's `post_id`, so scans are counted against that post.",
        },
        "networks": {
            name: {
                "max_length": rule["max_length"],
                "needs_image": rule["needs_image"],
                **({"price_usd": rule["price"]} if "price" in rule else {}),
                **(
                    {"by_hand_only": f"The app has no connection to it. {ADAPTERS[name].words}"}
                    if rule.get("by_hand_only")
                    else {}
                ),
                **({"no_link": True} if rule.get("no_link") else {}),
            }
            for name, rule in network_rules(settings).items()
        },
    }
