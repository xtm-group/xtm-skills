"""Sample: fails with a non-zero exit but no `error` field."""

import sys

if __name__ == "__main__":
    sys.stdout.write('{"failed":true}')
    sys.exit(1)
