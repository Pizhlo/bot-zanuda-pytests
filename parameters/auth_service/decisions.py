"""Типы ресурсов и действия для сценариев decisions/check."""

import pytest

from src.models.decision import DecisionReasonCode, Role

MEMBER = "member"
READ = "read"
STOP = "stop"
ADD = "add"
EDIT = "edit"
REMOVE = "remove"


REPEATED_READ_CASES = (
    pytest.param(
        Role.OWNER,
        True,
        {
            "result": "allow",
            "reason_codes": [DecisionReasonCode.ALLOWED_VIA_FGA_RELATION],
            "checked_relation": "can_view",
        },
        id="owner-read-twice",
    ),
    pytest.param(
        Role.OUTSIDER,
        False,
        {
            "result": "deny",
            "reason_codes": [DecisionReasonCode.DENIED_BY_FGA_RELATION],
            "checked_relation": "can_view",
        },
        id="outsider-read-twice",
    ),
)
"""Повторное чтение общего пространства с тем же request_id без запроса объяснений.

- Владелец запрашивает чтение дважды: 200 OK, allow в обоих ответах.
- Посторонний запрашивает чтение дважды: 200 OK, deny в обоих ответах.

Каждая попытка получает свой decision_id и строку в PostgreSQL с причиной и версиями политик.
"""


DECODE_STAGE = "decode_request"
CHECK_ID_LIMIT = 36
INVALID_BATCHES = (
    ("legacy", "body contains an unknown field", DECODE_STAGE),
    ("0", "checks must contain 1 to 100 items", DECODE_STAGE),
    ("101", "checks must contain 1 to 100 items", DECODE_STAGE),
    ("one", "checks[1].check_id must be unique", DECODE_STAGE),
    (
        "mask",
        "checks[1].action.attributes.field_mask must be nonempty for update",
        "validate_request",
    ),
    *(
        (
            invalid,
            "checks[1].check_id must match ^[A-Za-z0-9-]{1,36}$",
            DECODE_STAGE,
        )
        for invalid in ("", "bad_id", "a" * (CHECK_ID_LIMIT + 1))
    ),
)
"""Корневые action/resource, неверный размер, повтор, неверный формат ID и отсутствие маски дают 400."""


SPACE_COUNT = 100
SPACE_OWNERS = tuple(
    Role.OWNER if position % 7 in {0, 2, 5} else Role.ADMIN
    for position in range(1, SPACE_COUNT + 1)
)
"""Запрашивающий владеет 43 общими пространствами. Остальные 57 принадлежат другому пользователю."""
