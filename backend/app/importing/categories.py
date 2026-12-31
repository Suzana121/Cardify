"""Map statement categories (Hebrew or English) and merchant names to the API's categories."""

import re

CATEGORY_NAMES: dict[str, str] = {
    # Hebrew names used by the Israeli card companies
    "מזון וצריכה": "Food",
    "מזון ומשקאות": "Food",
    "מסעדות, קפה וברים": "Food",
    "מסעדות": "Food",
    "אופנה": "Shopping",
    "קניות": "Shopping",
    "מחשבים ואלקטרוניקה": "Shopping",
    "חשמל ומחשבים": "Shopping",
    "ספורט": "Shopping",
    "בריאות": "Health",
    "רפואה ובתי מרקחת": "Health",
    "תחבורה": "Transport",
    "רכב": "Transport",
    "תחבורה ורכבים": "Transport",
    "חינוך": "Education",
    "בידור": "Entertainment",
    "פנאי, בידור וספורט": "Entertainment",
    "תיירות ונסיעות": "Travel",
    "טיסות ותיירות": "Travel",
    # English names
    "food & grocery": "Food",
    "restaurants & cafes": "Food",
    "restaurants": "Food",
    "fashion": "Shopping",
    "electronics": "Shopping",
    "sports": "Shopping",
    "automotive": "Transport",
}
API_CATEGORIES = (
    "Food",
    "Shopping",
    "Transport",
    "Health",
    "Education",
    "Entertainment",
    "Travel",
    "Other",
)
CATEGORY_NAMES |= {name.lower(): name for name in API_CATEGORIES if name != "Other"}

# Checked in order: Health comes before Food so "סופר פארם" is a pharmacy, not a supermarket.
MERCHANT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Health": (
        "סופר פארם", "ניו פארם", "גוד פארם", "פארם", "super pharm", "superpharm", "good pharm",
        "pharm", "pharmacy", "בית מרקחת", "מכבי", "כללית", "לאומית", "מרפאה", "מרפאת", "שיניים",
        "אופטיקה", "בית חולים",
    ),
    "Food": (
        "שופרסל", "רמי לוי", "יוחננוף", "ויקטורי", "אושר עד", "מגה", "סופר", "shufersal",
        "rami levy", "am:pm", "וולט", "wolt", "תן ביס", "10bis", "ארומה", "aroma", "קפה", "cafe",
        "coffee", "קופיקס", "cofix", "רולדין", "מסעדה", "מסעדת", "פיצה", "pizza", "בורגר",
        "burger", "מקדונלד'ס", "מקדונלדס", "mcdonalds", "mcdonald's", "kfc", "סושי", "sushi",
        "מאפייה", "מאפיית", "פלאפל",
    ),
    "Transport": (
        "דלק", "פז", "סונול", "דור אלון", "רכבת ישראל", "אגד", "רב קו", "מונית", "גט", "gett",
        "taxi", "uber", "פנגו", "pango", "חניון", "חניה", "parking",
    ),
    "Travel": (
        "אל על", "el al", "ישראייר", "israir", "ארקיע", "arkia", "airlines", "booking.com",
        "airbnb", "hotel", "hotels", "מלון", "מלונות",
    ),
    "Education": (
        "אוניברסיטה", "אוניברסיטת", "מכללה", "מכללת", "טכניון", "university", "college", "udemy",
        "coursera",
    ),
    "Entertainment": (
        "netflix", "נטפליקס", "spotify", "ספוטיפיי", "steam", "playstation", "xbox", "סינמה",
        "cinema", "קולנוע", "תיאטרון", "מוזיאון",
    ),
    "Shopping": (
        "zara", "זארה", "h&m", "פוקס", "fox", "קסטרו", "castro", "רנואר", "terminal x", "shein",
        "amazon", "אמזון", "aliexpress", "ksp", "ivory", "ikea", "איקאה", "ace", "הום סנטר",
    ),
}  # fmt: skip

# Whole words only: "ace" must not match "Palace", nor "גט" match "אגט".
_PATTERNS = {
    category: re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, keywords))})(?!\w)")
    for category, keywords in MERCHANT_KEYWORDS.items()
}


def resolve_category(raw: str, merchant: str) -> str:
    """Use the statement's own category if we know it, otherwise guess from the merchant name."""
    if known := CATEGORY_NAMES.get(raw.strip().lower()):
        return known
    name = re.sub(r"[-–_\s]+", " ", merchant).lower()
    for category, pattern in _PATTERNS.items():
        if pattern.search(name):
            return category
    return "Other"
