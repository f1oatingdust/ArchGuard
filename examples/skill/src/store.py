from pathlib import Path

import helper


def commit():
    helper.save()
    Path("skill.txt").write_text("reviewed")
