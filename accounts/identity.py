"""Readable account names without publishing addresses or changing login IDs."""
import re
import unicodedata


def clean_name(value, limit=150):
    if not isinstance(value, str):
        return ""
    value = " ".join(unicodedata.normalize("NFKC", value).split())
    if not value or not any(char.isalnum() for char in value) or len(value) > limit or any(
        not (unicodedata.category(char)[0] in "LMN" or char in " '-.ʼ’") for char in value
    ):
        return ""
    return value


def email_name(email):
    local = email.partition("@")[0].split("+")[0]
    return clean_name(re.sub(r"[._-]+", " ", local)) or "SkillSwap member"


def friendly_name(user):
    name = clean_name(user.get_full_name(), limit=301)
    if name:
        return name
    if re.fullmatch(r"member_[0-9a-f]{20}", user.username) or "@" in user.username:
        # Older usernames remain valid for login, but complete addresses should
        # not become public display names.
        return email_name(user.email) if "@" in user.email else user.username.partition("@")[0]
    return user.username


def google_names(data):
    first, last = clean_name(data.get("given_name")), clean_name(data.get("family_name"))
    if not first and not last:
        name = clean_name(data.get("name"), limit=150)
        if name:
            first, _, last = name.partition(" ")
    if not first and not last:
        first = email_name(data["email"])
    return first, last
