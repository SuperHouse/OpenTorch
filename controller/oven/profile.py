"""Oven settings for a session: SV per zone and belt speed, with where they came
from. The SV and belt limits are checked by Supervisor.start(), not here."""

from dataclasses import dataclass

from . import protocol as pr


@dataclass(frozen=True)
class Profile:
    name: str
    setpoints: dict              # zone number -> SV, only the zones that heat
    belt_hz: float | None = None
    source: str = ""             # e.g. "register", "cli"
    version: str = ""
    draft: bool = False          # only a draft may be changed during its session (rule 12)
    paste_id: int | None = None  # Register's id of the paste profile, for the session upload

    @classmethod
    def parse(cls, p, default_name="unnamed"):
        """A dict (from TOML or JSON) -> Profile. `setpoints` lists all 12
        zones in order; 0 leaves a zone off."""
        if not isinstance(p, dict):
            raise ValueError("the profile must be an object")
        svs = p.get("setpoints")
        if not isinstance(svs, list) or len(svs) != len(pr.ZONE_ADDRS) \
                or not all(type(sv) is int and sv >= 0 for sv in svs):
            raise ValueError(f"setpoints must list {len(pr.ZONE_ADDRS)} whole numbers, "
                             "zones 1-12 in order (0 = zone off)")
        hz = p.get("belt_hz")
        if hz is not None and type(hz) not in (int, float):
            raise ValueError("belt_hz must be a number")
        draft = p.get("draft", False)
        if type(draft) is not bool:
            raise ValueError("draft must be true or false")
        paste_id = p.get("paste_id")
        if paste_id is not None and (type(paste_id) is not int or paste_id < 1):
            raise ValueError("paste_id must be a whole number")
        return cls(str(p.get("name") or default_name),
                   {z: sv for z, sv in enumerate(svs, 1) if sv}, hz,
                   str(p.get("source") or ""), str(p.get("version") or ""), draft, paste_id)

    def as_dict(self):
        return {"name": self.name, "belt_hz": self.belt_hz, "source": self.source,
                "version": self.version, "draft": self.draft, "paste_id": self.paste_id,
                "setpoints": [self.setpoints.get(z, 0)
                              for z in range(1, len(pr.ZONE_ADDRS) + 1)]}
