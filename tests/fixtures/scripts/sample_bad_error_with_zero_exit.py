"""Sample: reports an `error` but exits 0."""

import sys

if __name__ == "__main__":
    sys.stdout.write('{"error":"boom"}')
