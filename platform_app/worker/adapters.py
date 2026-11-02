"""Single locator conversion and filesystem boundary used by all browser execution paths."""

import json
from pathlib import Path


class LocatorAdapter:
    def __init__(self, page):
        self.page = page

    def locate(self, element):
        kind, value = element["locator_type"], element["locator_value"]
        if kind == "id":
            return self.page.locator("[id=" + json.dumps(value) + "]")
        if kind == "xpath":
            return self.page.locator("xpath=" + value)
        if kind == "text":
            return self.page.get_by_text(value, exact=True).filter(visible=True)
        if kind == "css":
            return self.page.locator("css=" + value)
        raise ValueError("Unsupported locator type")


class EvidenceStorage:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def resolve(self, relative):
        path = (self.root / relative).resolve()
        if path == self.root or not path.is_relative_to(self.root):
            raise ValueError("Evidence path outside storage root")
        return path

    def target(self, relative):
        path = self.resolve(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
