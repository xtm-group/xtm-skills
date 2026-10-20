"""Sample: a script that follows the output contract."""

import json
import sys

if __name__ == "__main__":
    sys.stdout.buffer.write(json.dumps({"files": 3}, separators=(",", ":")).encode("utf-8"))
