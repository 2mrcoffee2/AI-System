import re


def headings(text):
    result = []
    for line in text.splitlines():
        match = re.match(r"^#{1,2}\s+(.+?)\s*$", line)
        if match:
            result.append(match.group(1))
    return result
