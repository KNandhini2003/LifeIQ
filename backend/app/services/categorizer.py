"""Shared merchant normalization and category lookup tables."""

from dataclasses import dataclass


@dataclass(frozen=True)
class MerchantRule:
    """Mapping rule from raw keyword to clean merchant, category, and platform."""

    keywords: tuple[str, ...]
    merchant_clean: str
    category: str
    platform: str | None = None


MERCHANT_RULES: tuple[MerchantRule, ...] = (
    MerchantRule(("swiggy",), "Swiggy", "Food Delivery", "Swiggy"),
    MerchantRule(("zomato",), "Zomato", "Food Delivery", "Zomato"),
    MerchantRule(("blinkit", "grofers"), "Blinkit", "Groceries", "Blinkit"),
    MerchantRule(("zepto",), "Zepto", "Groceries", "Zepto"),
    MerchantRule(("instamart",), "Swiggy Instamart", "Groceries", "Instamart"),
    MerchantRule(("bigbasket",), "BigBasket", "Groceries", "BigBasket"),
    MerchantRule(("amazon", "amzn"), "Amazon", "Shopping", "Amazon"),
    MerchantRule(("flipkart",), "Flipkart", "Shopping", "Flipkart"),
    MerchantRule(("myntra",), "Myntra", "Shopping", "Myntra"),
    MerchantRule(("uber",), "Uber", "Transport"),
    MerchantRule(("ola",), "Ola", "Transport"),
    MerchantRule(("rapido",), "Rapido", "Transport"),
    MerchantRule(("irctc",), "IRCTC", "Travel"),
    MerchantRule(("google play", "googleplay"), "Google Play", "Subscriptions", "Google Play"),
    MerchantRule(("netflix", "spotify", "youtube", "hotstar", "prime"), "Streaming Subscription", "Subscriptions"),
    MerchantRule(("airtel", "jio", "vi ", "act fibernet", "bescom", "electricity"), "Utility / Telecom", "Bills"),
)

APP_CATEGORY_MAP: dict[str, str] = {
    "com.instagram.android": "Social",
    "com.facebook.katana": "Social",
    "com.whatsapp": "Messaging",
    "com.google.android.youtube": "Video",
    "com.netflix.mediaclient": "Video",
    "com.spotify.music": "Audio",
    "com.google.android.apps.nbu.paisa.user": "Finance",
    "com.phonepe.app": "Finance",
    "net.one97.paytm": "Finance",
}


def classify_merchant(raw_text: str | None, fallback_name: str = "Unknown Merchant") -> tuple[str, str, str | None]:
    """Return (merchant_clean, category, platform) from a raw merchant string or text."""
    if not raw_text:
        return fallback_name, "Uncategorized", None

    lowered = raw_text.lower()
    for rule in MERCHANT_RULES:
        if any(kw in lowered for kw in rule.keywords):
            return rule.merchant_clean, rule.category, rule.platform

    cleaned = " ".join(raw_text.strip().split())[:80]
    return cleaned or fallback_name, "Uncategorized", None


def classify_app_package(package_name: str) -> str:
    """Return a high-level screen-time category for an Android package name."""
    return APP_CATEGORY_MAP.get(package_name.lower(), "Other")
