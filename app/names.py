"""Verified employee name parts; legacy names are never split by guessing."""
import unicodedata

NAME_FIELDS = ("first_name", "middle_initial", "last_name", "name_extension")
NAME_EXTENSIONS = ("Jr.", "Sr.", "II", "III", "IV", "V")


def clean_text(value, label):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{label}: enter text.")
    return " ".join(unicodedata.normalize("NFC", value).split())


def name_part(value, label):
    value = clean_text(value, label)
    if not value or not any(character.isalpha() for character in value):
        raise ValueError(f"{label}: enter at least one letter.")
    if len(value) > 80 or any(not (unicodedata.category(character)[0] in "LM" or character in " .'-’") for character in value):
        raise ValueError(f"{label}: use up to 80 letters, spaces, apostrophes, periods or hyphens.")
    return value


def normalized_name_parts(data):
    first = name_part(data.get("first_name"), "First name")
    last = name_part(data.get("last_name"), "Last name")
    initial = clean_text(data.get("middle_initial"), "Middle initial")
    letters = initial.replace(".", "").replace(" ", "")
    groups = []
    for character in letters:
        category = unicodedata.category(character)[0]
        if category == "L":
            groups.append(character)
        elif category == "M" and groups:
            groups[-1] += character
        else:
            raise ValueError("Middle initial: use one or two letters, with optional periods.")
    if initial and not 1 <= len(groups) <= 2:
        raise ValueError("Middle initial: use one or two letters, with optional periods.")
    # Uppercase each initial as a unit, keeping combining marks and Unicode
    # uppercase expansions together rather than inventing extra initials.
    initial = ".".join(group.upper() for group in groups) + "." if groups else None
    if initial and len(initial) > 8:
        raise ValueError("Middle initial: use at most 8 characters including periods.")
    extension = clean_text(data.get("name_extension"), "Extension")
    extensions = {value.rstrip(".").casefold(): value for value in NAME_EXTENSIONS}
    if extension and extension.rstrip(".").casefold() not in extensions:
        raise ValueError("Extension: choose Jr., Sr., II, III, IV, V, or leave it blank.")
    extension = extensions.get(extension.rstrip(".").casefold()) if extension else None
    values = dict(zip(NAME_FIELDS, (first, initial, last, extension)))
    full_name = format_name(**values)
    if len(full_name) > 120:
        raise ValueError("First and last name: the complete display name must be at most 120 characters.")
    return {**values, "name": full_name}


def format_name(first_name=None, middle_initial=None, last_name=None, name_extension=None):
    return " ".join(value for value in (first_name, middle_initial, last_name, name_extension) if value)


def employee_name_values(data, existing=None):
    preserve = data.get("preserve_legacy_name") in (True, "true", "1", "on")
    if preserve:
        if existing is None or existing.has_structured_name:
            raise ValueError("Enter the employee's first and last name.")
        if any(data.get(field) not in (None, "") for field in NAME_FIELDS):
            raise ValueError("Uncheck Keep existing name before entering verified name parts.")
        return {field: getattr(existing, field) for field in (*NAME_FIELDS, "name")}
    if any(field in data for field in NAME_FIELDS):
        return normalized_name_parts(data)
    # Keep compatibility with existing API clients without inventing name parts.
    # Once HR verifies a structured name, older clients may edit other details
    # but must use the verified fields to rename that employee.
    name = clean_text(data.get("name"), "Full name")
    if existing is not None and existing.has_structured_name:
        if name != existing.name:
            raise ValueError("Use the first name, middle initial, last name and extension fields to update this name.")
        return {field: getattr(existing, field) for field in (*NAME_FIELDS, "name")}
    return {"name": name, **dict.fromkeys(NAME_FIELDS)}
