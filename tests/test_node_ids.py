"""Guard: no collected test has a long node id.

pytest copies the node id into the `PYTEST_CURRENT_TEST` environment variable
in every phase, and Windows rejects an environment value over 32767
characters. A parametrized case built from a huge value, without an explicit
id, would break setup and teardown there only. The bound is far below that
limit. With a partial run this checks only the collected items.
"""

from __future__ import annotations

import pytest

MAX_NODE_ID = 1000


def test_no_node_id_is_long(request: pytest.FixtureRequest) -> None:
    long_ids = [
        item.nodeid for item in request.session.items if len(item.nodeid) > MAX_NODE_ID
    ]
    shown = [f"{nodeid[:80]}... ({len(nodeid)} chars)" for nodeid in long_ids[:3]]
    # A plain boolean keeps pytest from echoing the huge ids in its report.
    ok = not long_ids
    assert ok, (
        f"{len(long_ids)} test ids are over {MAX_NODE_ID} characters; "
        f"give the parameters explicit ids. First: {shown}"
    )
