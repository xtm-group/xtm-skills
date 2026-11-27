"""Sample: prints a valid JSON result over 4096 bytes."""

import json
import sys

if __name__ == "__main__":
    sys.stdout.write(json.dumps({"items": ["x" * 50] * 100}, separators=(",", ":")))
