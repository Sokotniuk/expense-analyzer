"""Category names used in feedback saved before the taxonomy update."""

LEGACY_CATEGORIES = {
    "Lekaren": "Zdravie",
    "Zdravie a krasa": "Krasa",
    "Streaming a online sluzby": "Online sluzby",
}


def current_category(category: str, allowed: set[str]) -> str:
    if category in allowed:
        return category
    return LEGACY_CATEGORIES.get(category, category)
