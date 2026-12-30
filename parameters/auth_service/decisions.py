"""Действия, ожидаемые решения и данные для одиночных и пакетных проверок прав."""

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
    (0, "checks must contain 1 to 100 items", DECODE_STAGE),
    (101, "checks must contain 1 to 100 items", DECODE_STAGE),
    ("one", "checks[1].check_id must be unique", DECODE_STAGE),
    (
        "nul",
        "checks[1].action.attributes.field_mask[1] must not contain U+0000",
        DECODE_STAGE,
    ),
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
"""Некорректные запросы владельца на проверку прав в общем пространстве.
Каждый запрос отклоняется целиком с HTTP 400 Bad Request и кодом invalid_request.
В RabbitMQ ожидается событие ошибки, в истории решений запись отсутствует.

- На этапе decode_request отклоняются старый формат с action и resource
  на верхнем уровне, пустой пакет и пакет из 101 проверки.
- На том же этапе отклоняется второй check_id, если он повторяет первый,
  пуст, содержит подчёркивание или превышает 36 символов.
- Символ U+0000 во втором имени поля маски второго действия даёт ошибку
  decode_request с путём checks[1].action.attributes.field_mask[1].
- Если у второго действия update отсутствует маска, ошибка возникает на этапе
  validate_request и указывает на checks[1].action.attributes.field_mask.
"""


SPACE_COUNT = 100
SPACE_OWNERS = tuple(
    Role.OWNER if position % 7 in {0, 2, 5} else Role.ADMIN
    for position in range(1, SPACE_COUNT + 1)
)
"""Владельцы 100 общих пространств определяют ожидаемые решения о праве удаления.
Для 43 собственных пространств ожидается allow, для 57 чужих — deny в одном
ответе HTTP 200 OK.

Распределение повторяется через семь позиций. Поскольку 50 не делится на семь,
две порции OpenFGA начинаются с разных мест последовательности. Подмена результатов
одной порции результатами другой изменит ожидаемый порядок решений.
"""
