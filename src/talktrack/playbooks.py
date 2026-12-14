from functools import lru_cache
from pathlib import Path

import yaml


@lru_cache(maxsize=1)
def load():
    raw = yaml.safe_load((Path(__file__).parent / "playbooks.yaml").read_text())
    return {"version": raw["version"], "entries": raw["entries"], "priority": raw["priority"]}
