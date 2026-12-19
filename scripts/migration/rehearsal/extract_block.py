"""Print the first ~~~bash block that follows ANCHOR in a Markdown file.

The rehearsal runs the procedure's own blocks, so a change to the runbook is
rehearsed as written: extract_block.py docs/migration/procedure.md "ANCHOR"
"""
import re
import sys

text = open(sys.argv[1], encoding="utf-8").read()
anchor = sys.argv[2]
if text.count(anchor) != 1:
    sys.exit(f"anchor must occur exactly once ({text.count(anchor)}): {anchor}")
m = re.search(r"~~~bash\n(.*?)\n~~~", text[text.index(anchor):], re.S)
if not m:
    sys.exit(f"no bash block after: {anchor}")
print(m.group(1))
