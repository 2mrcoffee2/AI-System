import re


def slug(text):
    return re.sub(r"[^\w]+", "-", text.casefold(), flags=re.UNICODE).strip("-")
