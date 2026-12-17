from pathlib import Path
import re
import sys


adr_directory = Path("docs/adr")
sections = {"## Context", "## Decision", "## Consequences"}
status = re.compile(r"Status: (Proposed|Accepted|Rejected|Deprecated|Superseded)")
name = re.compile(r"(\d{4})-[a-z0-9]+(?:-[a-z0-9]+)*\.md")

index = adr_directory / "README.md"
if not index.is_file() or index.is_symlink():
    sys.exit(f"{index}: ADR index is required")

numbers = set()
errors = []
for path in sorted(adr_directory.glob("*.md")):
    if path == index:
        continue
    match = name.fullmatch(path.name)
    if not match or match[1] == "0000" or not path.is_file() or path.is_symlink():
        errors.append(f"{path}: use a regular file named NNNN-kebab-case.md, starting at 0001")
        continue

    number = match[1]
    if number in numbers:
        errors.append(f"{path}: duplicate ADR number {number}")
    numbers.add(number)

    lines = path.read_text(encoding="utf-8").splitlines()
    if not any(re.match(r"^# \S", line) for line in lines):
        errors.append(f"{path}: missing ADR title")
    if not any(status.fullmatch(line.strip()) for line in lines):
        errors.append(f"{path}: missing or invalid Status")
    for section in sorted(sections.difference(lines)):
        errors.append(f"{path}: missing section {section}")

if errors:
    sys.exit("\n".join(errors))

print("ADR structure verified.")
