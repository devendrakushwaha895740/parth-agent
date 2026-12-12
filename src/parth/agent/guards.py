import hashlib
import time
from collections import defaultdict
from typing import Any
from urllib.parse import urlparse


class ActionDenied(ValueError):
    pass


class IdempotencyGuard:
    def __init__(self, window_seconds: int = 120):
        self.window_seconds = window_seconds
        self._seen: dict[tuple[str, str], float] = {}

    def check_and_record(self, session_id: str, action: str, args: dict[str, Any]) -> None:
        canonical = repr((action, sorted(args.items())))
        fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
        key = (session_id, fingerprint)
        now = time.monotonic()
        previous = self._seen.get(key)
        if previous is not None and now - previous < self.window_seconds:
            raise ActionDenied("Identical sensitive action blocked within the last 2 minutes.")
        self._seen[key] = now


class DomainPolicy:
    def __init__(self, allowed_domains: list[str] | None = None):
        self.unrestricted = not allowed_domains
        self.allowed_domains = []
        self.allowed_origins = []
        for rule in allowed_domains or []:
            if "://" in rule:
                parsed = urlparse(rule)
                if (
                    parsed.scheme not in ("http", "https")
                    or not parsed.hostname
                    or parsed.path not in ("", "/")
                    or parsed.query
                    or parsed.fragment
                ):
                    raise ValueError(f"Invalid origin in app manifest: {rule}")
                port = parsed.port or (443 if parsed.scheme == "https" else 80)
                self.allowed_origins.append((parsed.scheme.lower(), parsed.hostname.lower(), port))
            else:
                domain = rule.lower()
                self.allowed_domains.append(domain[2:] if domain.startswith("*.") else domain)

    def check(self, url: str) -> None:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ActionDenied("Only absolute http(s) URLs are allowed.")
        try:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
        except ValueError as exc:
            raise ActionDenied("The URL has an invalid port.") from exc
        if self.unrestricted:
            return
        host = parsed.hostname.lower()
        if any(host == domain or host.endswith("." + domain) for domain in self.allowed_domains):
            return
        if (parsed.scheme.lower(), host, port) not in self.allowed_origins:
            raise ActionDenied("This domain is not allowed by the app manifest.")


SENSITIVE_KEYWORDS = [
    "submit", "delete", "remove", "approve", "pay", "payment", "send", "confirm",
    "हटाएं", "मिटाएं", "जमा करें", "अनुमोदित", "भुगतान", "भेजें", "पुष्टि",
    "حذف", "إرسال", "إرسال", "اعتماد", "دفع", "تأكيد",
]


def element_for_ref(snapshot: Any, ref: str) -> dict[str, Any] | None:
    if not isinstance(snapshot, dict):
        return None
    elements = snapshot.get("elements", snapshot.get("interactive_elements", []))
    if not isinstance(elements, list):
        return None
    for element in elements:
        if isinstance(element, dict) and str(element.get("ref")) == str(ref):
            return element
    return None


def is_sensitive_element(element: dict[str, Any] | None, keywords: list[str] | None = None) -> bool:
    if not element:
        return False
    label = " ".join(
        str(element.get(key, "")) for key in ("role", "label", "aria_label", "text")
    ).casefold()
    terms = SENSITIVE_KEYWORDS + [word.casefold() for word in (keywords or [])]
    return any(term.casefold() in label for term in terms)


def is_secret_field(element: dict[str, Any] | None) -> bool:
    if not element:
        return False
    value = " ".join(
        str(element.get(key, "")) for key in ("type", "role", "label", "aria_label", "label_text")
    ).casefold()
    return any(term in value for term in (
        "password", "otp", "one-time", "payment", "card number", "credit card",
        "debit card", "cvv", "security code", "verification code", "passcode",
    ))
