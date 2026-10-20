"""Sample: prints bytes that are not UTF-8."""

import sys

if __name__ == "__main__":
    sys.stdout.buffer.write(b'{"name":"Z\xfcrich"}')
