"""Sample: non-ASCII text, written as UTF-8 whatever the console encoding is."""

import json
import sys

if __name__ == "__main__":
    text = json.dumps({"name": "Zürich 日本語"}, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.buffer.write(text.encode("utf-8"))
