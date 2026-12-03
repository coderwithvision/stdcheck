"""Shared configuration: stage colours and labels.

Every processing stage owns one highlight colour so the user can see which stage
(and therefore which kind of document) produced a piece of content.

    stage 1  master document            (no highlight)
    stage 2  amendments to master       amber
    stage 3  referred documents         blue
    stage 4  amendments to referred     purple
    stage 5  referred (2nd level)       green
    stage 6  amendments (2nd level)     orange
    stage 7  referred (3rd level)       teal
    stage 8  amendments (3rd level)     pink

Stages beyond 8 cycle through the palette again (the chain is open-ended).
"""

STAGE_COLORS = {
    2: {"fill": "FFF2CC", "dark": "7F6000", "name": "Amber"},
    3: {"fill": "DDEBF7", "dark": "1F4E79", "name": "Blue"},
    4: {"fill": "E4DFEC", "dark": "5B3A8C", "name": "Purple"},
    5: {"fill": "E2EFDA", "dark": "375623", "name": "Green"},
    6: {"fill": "FCE4D6", "dark": "843C0C", "name": "Orange"},
    7: {"fill": "D9F2F2", "dark": "0B5C5C", "name": "Teal"},
    8: {"fill": "FFE0EE", "dark": "8B1A4A", "name": "Pink"},
}

DELETED_COLOR = "C00000"   # struck-through text
HEADING_FILL = "E7E6E6"


def stage_color(stage: int) -> dict:
    if stage in STAGE_COLORS:
        return STAGE_COLORS[stage]
    if stage < 2:
        return {"fill": "FFFFFF", "dark": "000000", "name": "None"}
    cycle = 2 + (stage - 2) % 7
    return STAGE_COLORS[cycle]


STAGE_TITLES = {
    1: "Master document → checklist",
    2: "Amendments to master document",
    3: "Referred documents",
    4: "Amendments to referred documents",
    5: "Referred documents (level 2)",
    6: "Amendments to level-2 documents",
    7: "Referred documents (level 3)",
    8: "Amendments to level-3 documents",
}
