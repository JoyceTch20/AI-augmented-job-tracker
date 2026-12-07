"""Stands in for the extraction child to test the parent's limits: hangs or burns CPU."""

import sys
import time

from careerpilot.documents.infrastructure.extract_child import limit_resources

if __name__ == "__main__":
    limit_resources(int(sys.argv[2]), int(sys.argv[3]))
    if sys.stdin.buffer.read() == b"spin":
        while True:
            pass
    time.sleep(60)
