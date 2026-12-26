"""Cancellation guidance for common subscription services.

``cancellation_hint`` maps a (normalized) merchant name to a short,
factual pointer to where that service's subscription is managed.

Caveats, because this is a directory and directories rot:

- Account pages move.  These hints describe the well-known account /
  settings pages as generally documented by each service; verify on the
  service's own site before relying on one, and expect the exact menu
  labels to drift over time.
- If a subscription was bought through the Apple App Store or Google
  Play, it usually must be cancelled there, not on the service's site,
  no matter what the hint below says.
- URLs are bare domains/paths for humans to type or recognize.  There
  are no tracking parameters and no affiliate links, by design.
"""

from __future__ import annotations

import re

__all__ = ["cancellation_hint"]


# (match keys, hint) pairs, most specific first: e.g. YouTube must win
# over Google, Xbox over Microsoft, Audible over Amazon Prime.  Keys are
# compared as substrings of the merchant name after both sides are
# lowercased and stripped of everything but letters and digits, so
# "Disney+", "DISNEY PLUS" and "disneyplus.com" all match "disney".
_HINTS: list[tuple[tuple[str, ...], str]] = [
    (("netflix",),
     "Cancel at netflix.com/account (Account → Cancel Membership)."),
    (("spotify",),
     "Cancel at spotify.com/account (manage your plan → Cancel Premium)."),
    (("hulu",),
     "Cancel at hulu.com/account (Your Subscription → Cancel)."),
    (("disney",),
     "Cancel at disneyplus.com (Account → Subscription → "
     "Cancel Subscription)."),
    (("youtube",),
     "Cancel at youtube.com/paid_memberships (Purchases and memberships)."),
    (("paramount",),
     "Cancel at paramountplus.com (Account → Cancel Subscription), or in "
     "the app store if billed there."),
    (("crave",),
     "Cancel at crave.ca (Account → Subscriptions), or through your TV "
     "or app-store provider if billed there."),
    (("audible",),
     "Cancel at audible.com (Account Details → Cancel membership; use "
     "your local Audible site)."),
    (("amazonprime", "amznprime", "primevideo"),
     "Cancel at amazon.com/prime (Manage membership → End membership; "
     "use your local Amazon site, e.g. amazon.ca)."),
    (("apple", "icloud"),
     "Cancel in iPhone/iPad Settings → [your name] → Subscriptions, or "
     "at apps.apple.com/account/subscriptions."),
    (("adobe",),
     "Cancel at adobe.com (sign in → Account → Plans → Manage plan → "
     "Cancel)."),
    (("xbox",),
     "Cancel at account.microsoft.com/services (Xbox subscription → "
     "Manage → Cancel)."),
    (("microsoft", "office365"),
     "Cancel at account.microsoft.com/services (find the subscription → "
     "Manage → Cancel)."),
    (("google",),
     "Cancel at one.google.com/settings for Google One, or at "
     "play.google.com/store/account/subscriptions for Google Play "
     "subscriptions."),
    (("dropbox",),
     "Cancel at dropbox.com/account (Plan tab → Cancel plan)."),
    (("notion",),
     "Cancel in Notion under Settings & members → Settings → Plans "
     "(workspace owner only)."),
    (("github",),
     "Cancel at github.com/settings/billing (downgrade or cancel your "
     "plan)."),
    (("nytimes", "newyorktimes"),
     "Cancel at nytimes.com/account (Subscription → Cancel)."),
    (("economist",),
     "Cancel at economist.com (My account → Manage subscription); some "
     "plans require contacting customer service."),
    (("globeandmail",),
     "Cancel at theglobeandmail.com (My Account → Manage subscription) "
     "or contact customer care."),
    (("peloton",),
     "Cancel at onepeloton.com (Account → Subscriptions); app-store "
     "billing must be cancelled in the app store."),
    (("strava",),
     "Cancel at strava.com (Settings → Subscription), or in the app "
     "store if you subscribed there."),
    (("doordash", "dashpass"),
     "Cancel DashPass in the DoorDash app (Account → Manage DashPass → "
     "Cancel) or at doordash.com."),
    (("uber",),
     "Cancel Uber One in the Uber or Uber Eats app (Account → Uber One "
     "→ Manage membership → Cancel)."),
    (("playstation",),
     "Cancel at playstation.com (Account Settings → Subscription) or on "
     "the console under Settings → Account → Subscriptions."),
    (("nintendo",),
     "Cancel Nintendo Switch Online at accounts.nintendo.com (Shop menu "
     "→ Nintendo Switch Online) or in the eShop on the console."),
    (("costco",),
     "Cancel a Costco membership at the membership counter in store or "
     "via your costco.com account (costco.ca in Canada); memberships "
     "are refundable."),
    (("siriusxm", "sirius"),
     "Cancel at siriusxm.com (My Account → Subscriptions) or by "
     "phone/chat; expect a retention offer."),
    (("tidal",),
     "Cancel at tidal.com (sign in → Account → Subscription), or in the "
     "app store if billed there."),
    (("1password",),
     "Cancel at my.1password.com (Billing → Cancel subscription) for "
     "individual and family accounts."),
    (("nordvpn",),
     "Cancel auto-renewal at my.nordaccount.com (Billing → Subscriptions "
     "→ Cancel auto-renewal)."),
    (("chatgpt", "openai"),
     "Cancel at chatgpt.com (profile → Settings → Subscription → "
     "Cancel), or in the app store if billed there."),
    (("linkedin",),
     "Cancel at linkedin.com (Me → Settings & Privacy → Subscriptions & "
     "payments → Cancel Premium)."),
    (("patreon",),
     "Cancel at patreon.com (Settings → Memberships → select the "
     "creator → Cancel membership)."),
]


def _normalize(merchant: str) -> str:
    return re.sub(r"[^a-z0-9]", "", merchant.lower())


def cancellation_hint(merchant: str) -> str | None:
    """Short cancellation guidance for ``merchant``, or None if unknown.

    Matching is a case-insensitive substring test on the merchant name
    with punctuation and spaces removed, so raw-ish names like
    "NETFLIX.COM", "Disney+" or "The Globe and Mail" all match.
    """
    if not merchant:
        return None
    normalized = _normalize(merchant)
    if not normalized:
        return None
    for keys, hint in _HINTS:
        if any(key in normalized for key in keys):
            return hint
    return None
