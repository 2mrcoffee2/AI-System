def parse_line(line):
    if ":" not in line:
        return None
    level, message = line.split(":", 1)
    return level.strip(), message.strip()
