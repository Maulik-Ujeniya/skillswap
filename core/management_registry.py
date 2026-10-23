"""Explicit presentation allowlists for the separate management website.

No model introspection of sensitive fields and no client-supplied ORM lookups.
The existing ModelAdmin remains the authority for model permissions/actions.
"""
from dataclasses import dataclass

from django.contrib.auth import get_user_model

from accounts.models import UserProfile
from barters.models import BarterRequest, BarterSession
from credits.models import CreditTransaction, Wallet
from notifications.models import Notification
from reviews.models import Review
from skills.models import SkillListing


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    description: str
    model: type
    columns: tuple
    details: tuple
    search: tuple
    filters: tuple = ()
    related: tuple = ()
    ordering: tuple = ("-pk",)


VISIBILITY = ("visibility", "Visibility", (("visible", "Visible"), ("hidden", "Hidden")))
ACTIVE = ("active", "Account status", (("active", "Active"), ("inactive", "Inactive")))

SECTIONS = (
    Section("users", "Users", "Accounts, access status and member details.", get_user_model(),
            ("username", "email", "is_active", "is_staff", "date_joined"),
            ("username", "email", "first_name", "last_name", "is_active", "is_staff", "is_superuser", "date_joined", "last_login"),
            ("username", "email", "first_name", "last_name"),
            (ACTIVE, ("role", "Role", (("member", "Member"), ("staff", "Staff"), ("superuser", "Superuser")))),
            ordering=("username", "pk")),
    Section("profiles", "User profiles", "Member biographies, locations, skills and interests.", UserProfile,
            ("user", "location", "user__is_active"),
            ("user", "bio", "location", "profile_picture", "skills", "interests"),
            ("user__username", "user__email", "location", "skills", "interests"),
            (ACTIVE,), ("user",), ("user__username", "pk")),
    Section("skills", "Skill listings", "Review listings and manage public visibility without deleting history.", SkillListing,
            ("title", "owner", "category", "proficiency_level", "availability_status", "is_hidden"),
            ("title", "owner", "category", "description", "proficiency_level", "availability_status", "is_hidden", "created_at", "updated_at"),
            ("title", "description", "owner__username"),
            (VISIBILITY, ("category", "Category", tuple(SkillListing.Category.choices)),
             ("proficiency_level", "Proficiency", tuple(SkillListing.Proficiency.choices)),
             ("availability_status", "Availability", tuple(SkillListing.Availability.choices))), ("owner",)),
    Section("barters", "Barter requests", "Read-only request history and agreed participants.", BarterRequest,
            ("sender", "recipient", "requested_skill", "status", "created_at"),
            ("sender", "recipient", "requested_skill", "offered_skill", "message", "status", "created_at", "updated_at"),
            ("sender__username", "recipient__username", "requested_skill__title", "offered_skill__title"),
            (("status", "Status", tuple(BarterRequest.Status.choices)),), ("sender", "recipient", "requested_skill", "offered_skill")),
    Section("sessions", "Sessions", "Agreed terms, completion progress and settlement status. All records are read-only.", BarterSession,
            ("skill_title", "provider", "learner", "scheduled_for", "status", "settled_at"),
            ("barter_request", "proposed_by", "delivered_skill", "skill_title", "provider", "learner", "duration_hours", "scheduled_for", "status", "provider_completed_at", "learner_completed_at", "settled_at", "created_at", "updated_at"),
            ("skill_title", "provider__username", "learner__username", "proposed_by__username"),
            (("status", "Proposal status", tuple(BarterSession.Status.choices)),
             ("settlement", "Settlement", (("settled", "Settled"), ("unsettled", "Not settled")))),
            ("barter_request", "proposed_by", "delivered_skill", "provider", "learner")),
    Section("wallets", "Wallets", "Current time-credit balances. Balance editing and credit grants are disabled.", Wallet,
            ("user", "balance"), ("user", "balance"), ("user__username", "user__email"), (ACTIVE,), ("user",)),
    Section("transactions", "Credit transactions", "Immutable ledger entries for welcome credits and session transfers.", CreditTransaction,
            ("wallet__user", "kind", "amount", "session", "created_at"),
            ("wallet", "wallet__user", "session", "kind", "amount", "description", "created_at"),
            ("wallet__user__username", "wallet__user__email", "description"),
            (("kind", "Transaction type", tuple(CreditTransaction.Kind.choices)),), ("wallet__user", "session")),
    Section("reviews", "Reviews", "Moderate visibility while preserving original ratings and comments.", Review,
            ("reviewer", "recipient", "rating", "is_hidden", "created_at"),
            ("session", "reviewer", "recipient", "rating", "text", "is_hidden", "created_at"),
            ("reviewer__username", "recipient__username", "text"),
            (VISIBILITY, ("rating", "Rating", tuple((str(i), f"{i} stars") for i in range(1, 6)))),
            ("session", "reviewer", "recipient")),
    Section("notifications", "Notifications", "Read-only delivery records. Member inbox read states are not changed here.", Notification,
            ("recipient", "event_type", "is_read", "created_at"),
            ("recipient", "event_type", "message", "barter", "session", "is_read", "read_at", "created_at", "updated_at"),
            ("recipient__username", "recipient__email", "message", "event_key"),
            (("event_type", "Event", tuple(Notification.Event.choices)),
             ("read", "Read state", (("read", "Read"), ("unread", "Unread")))), ("recipient", "barter", "session")),
)
SECTION_MAP = {section.key: section for section in SECTIONS}
