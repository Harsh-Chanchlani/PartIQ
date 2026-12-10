"""
Pin map: the controller's headers with every used, free and restricted pin.

* Physical header order and printed labels come from `Backend/data/board_layouts/<controller id>.yaml`; a
  controller without a layout file falls back to a generic two-row header in catalogue order.
* Pin restrictions come from `pins.PinCapabilities`: the same catalogue tables the pin assigner reads (forbidden /
  reserved, strapping, input-only, ADC2 while Wi-Fi is on). There is no second copy of those tables here.
* Used pins come from the resolved circuit; each controller pin appears once in `pins`, with every wire on it.
"""

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml

from Backend.app.architecture.common import Project, natural_key, net_class, signal_type
from Backend.app.config import get_settings
from Backend.app.pins import PinCapabilities, _spec_list

LAYOUT_DIR = "board_layouts"
RESTRICTION_TEXT = {
    "forbidden": ("Do not use: {why}", "forbidden_pins"),
    "strapping": ("Boot strapping pin: a part pulling it high or low at power-up can stop the board booting",
                  "strapping_pins"),
    "input_only": ("Input only: it cannot drive an output", "input_only_pins"),
    "adc2_wifi": ("ADC2 pin: analog input does not work while Wi-Fi is on", "adc2_pins"),
}


def layout_dir() -> Path:
    return get_settings().data_dir / LAYOUT_DIR


@lru_cache(maxsize=32)
def _load(path: str, mtime: float) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def board_layout(controller_id: str) -> dict | None:
    path = layout_dir() / f"{controller_id}.yaml"
    if not path.is_file():
        return None
    return _load(str(path), path.stat().st_mtime)


def layout_fingerprint(controller_id: str | None) -> str | None:
    """Hash of the controller's layout file (an input of the pin_view artifact), None without one."""
    if not controller_id:
        return None
    path = layout_dir() / f"{controller_id}.yaml"
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _position(entry) -> dict:
    """A header position from the layout file: "D2" (label = catalogue pin) or {label, pin, alias_of}."""
    if isinstance(entry, str):
        return {"label": entry, "pin": entry, "alias_of": None}
    return {"label": str(entry.get("label", "")), "pin": entry.get("pin"), "alias_of": entry.get("alias_of")}


def _restrictions(caps: PinCapabilities, name: str, kind: str, wifi: bool) -> list[dict]:
    """Why a pin is restricted, from the pin assigner's own tables (catalogue specs)."""
    controller = caps.controller
    out = []
    if name in caps.forbidden:
        if name in _spec_list(controller, "forbidden_pins"):
            why, table = "listed in the board's forbidden_pins (flash or USB-serial pins)", "forbidden_pins"
        else:
            why, table = "marked reserved in the catalogue pin list", "pin kind reserved"
        out.append({"code": "forbidden", "reason": RESTRICTION_TEXT["forbidden"][0].format(why=why), "table": table})
    if name in caps.strapping:
        out.append({"code": "strapping", "reason": RESTRICTION_TEXT["strapping"][0], "table": "strapping_pins"})
    if name in caps.input_only:
        out.append({"code": "input_only", "reason": RESTRICTION_TEXT["input_only"][0], "table": "input_only_pins"})
    if wifi and name in caps.adc2:
        out.append({"code": "adc2_wifi", "reason": RESTRICTION_TEXT["adc2_wifi"][0], "table": "adc2_pins"})
    for r in out:
        spec = controller.specs.get(r["table"])
        r["source_file"] = spec.source_file if spec else None
        r["source_page"] = spec.source_page if spec else None
    return out


def _capabilities(caps: PinCapabilities, name: str, kind: str, i2c: dict[str, str]) -> list[str]:
    out = []
    if kind in ("power_out", "power_in"):
        out.append("power")
    if kind == "gnd":
        out.append("ground")
    if name in caps.adc:
        out.append("ADC")
    if name in caps.pwm:
        out.append("PWM")
    if name in i2c:
        out.append(i2c[name])
    if name in caps.signal_pins and kind != "adc":
        out.append("digital")
    return out


def _beyond(project: Project, ref: str, pin: str) -> list[str]:
    """For a passive on a controller pin (e.g. a series resistor): the part pins on its other side."""
    if project.column(ref) != "passive":
        return []
    nl, cref = project.netlist, project.controller_ref
    here = nl.net((ref, pin))
    out = set()
    for node in nl.parent:
        if node[0] != ref or nl.net(node) == here or net_class(project, nl.net(node)) != "signal":
            continue
        for other in nl.members(nl.net(node)):
            if other[0] not in (ref, cref) and project.column(other[0]) != "passive":
                out.add(f"{other[0]}.{other[1]}")
    return sorted(out, key=natural_key)


def build_pin_view(project: Project) -> dict:
    controller, cref = project.controller, project.controller_ref
    if controller is None:
        return {"controller_ref": cref, "controller_id": None, "board": None, "headers": [], "pins": [], "rows": [],
                "unknown_pins": [], "wifi": project.wifi, "note": "no controller in the design"}
    caps = PinCapabilities(controller)
    nl = project.netlist
    i2c = {}
    for field, label in (("i2c_sda_pin", "I2C SDA"), ("i2c_scl_pin", "I2C SCL")):
        spec = controller.specs.get(field)
        if spec and isinstance(spec.value, str):
            i2c[spec.value] = label

    # wires on each controller pin (resolved circuit); the other end of each wire on the same net
    wires: dict[str, list[dict]] = {}
    for node in sorted(nl.parent, key=lambda nd: natural_key(nd[1])):
        if node[0] != cref:
            continue
        net = nl.net(node)
        net_name = nl.name(net)
        others = sorted((nd for nd in nl.members(net) if nd[0] != cref),
                        key=lambda nd: (natural_key(nd[0]), natural_key(nd[1])))
        rows = []
        for ref, pin in others:
            peer = project.components.get(ref)
            rows.append({"ref": ref, "part_pin": pin, "component_id": peer.id if peer else project.missing.get(ref),
                         "part_name": project.name(ref), "net": net_name, "through": _beyond(project, ref, pin),
                         "signal": signal_type(project, node[1], peer, pin, net_name)})
        if not rows:
            rows.append({"ref": None, "part_pin": None, "component_id": None, "part_name": None, "net": net_name,
                         "signal": signal_type(project, node[1], None, None, net_name)})
        wires[node[1]] = rows

    known = {p.name: p for p in controller.pins}
    names = [p.name for p in controller.pins]
    names += sorted((n for n in caps.signal_pins if n not in known), key=natural_key)  # e.g. pins only in adc1_pins
    pins = []
    for name in names:
        kind = known[name].kind if name in known else "gpio"
        restrictions = _restrictions(caps, name, kind, project.wifi)
        pins.append({
            "name": name, "kind": kind, "used": name in wires, "connections": wires.get(name, []),
            "restrictions": restrictions, "capabilities": _capabilities(caps, name, kind, i2c),
            "restricted": bool(restrictions), "labels": [], "on_header": False,
        })
    by_name = {p["name"]: p for p in pins}
    # a wire on a pin the catalogue does not list (e.g. "?" from an unresolved AI wire) is reported, not drawn
    unknown_pins = sorted(n for n in wires if n not in by_name)

    layout = board_layout(controller.id)
    if layout:
        headers = []
        for h in layout.get("headers", []):
            positions = [_position(e) for e in h.get("pins", [])]
            for pos in positions:
                target = pos["alias_of"] or pos["pin"]
                if target in by_name:
                    by_name[target]["labels"].append(pos["label"])
                    by_name[target]["on_header"] = True
                elif pos["pin"]:
                    pos["note"] = "not in the catalogue pin list"
            headers.append({"id": h.get("id"), "label": h.get("label"), "side": h.get("side", "top"),
                            "positions": positions})
        board = {"name": layout.get("name", controller.name), "source": layout.get("source"),
                 "verified": bool(layout.get("verified", False)), "generic": False,
                 "note": layout.get("note")}
    else:
        half = (len(names) + 1) // 2
        headers = [{"id": "a", "label": "Header A", "side": "top",
                    "positions": [{"label": n, "pin": n, "alias_of": None} for n in names[:half]]},
                   {"id": "b", "label": "Header B", "side": "bottom",
                    "positions": [{"label": n, "pin": n, "alias_of": None} for n in names[half:]]}]
        for p in pins:
            p["labels"], p["on_header"] = [p["name"]], True
        board = {"name": controller.name, "source": None, "verified": False, "generic": True,
                 "note": "No board layout file: a generic two-row header in catalogue order, not the physical layout."}

    rows = [{"pin": p["name"], "labels": p["labels"], **c} for p in pins for c in p["connections"]]
    return {"controller_ref": cref, "controller_id": controller.id, "board": board, "headers": headers,
            "pins": pins, "rows": rows, "unknown_pins": unknown_pins, "wifi": project.wifi,
            "off_header": [p["name"] for p in pins if not p["on_header"]]}
