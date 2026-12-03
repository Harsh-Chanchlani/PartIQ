"""
"Use what I have": which project templates can be built from parts the user owns.

Pure Python, no LLM. A role is covered by an owned part of the same category;
a role that pins a specific part (e.g. the 220 Ω resistor) needs that exact part.
Conditional roles (`when: logic_3v3`) and optional ones (`optional_if`) are
resolved against the controller the user owns, or the default one if they own none.
Quantities are not tracked: owning one 220 Ω resistor covers every 220 Ω role.
"""

from Backend.app.catalogue import Catalogue, default_catalogue
from Backend.app.pins import logic_condition
from Backend.app.projects import CONTROLLER_ROLE, ProjectTemplate, RoleSpec, get_template, parse_optional_if
from Backend.app.schemas import Component, CoveredRole, MissingRole, ProjectSuggestion, Requirements

PROJECT_TYPES = ("irrigation", "water_level_alarm", "motion_light")
CONTROLLER_KEYS = ("esp32", "arduino_uno")  # Requirements.controller values, matched by id prefix


class InventoryError(ValueError):
    """The request names components that are not in the catalogue."""


def _cheapest(candidates: list[Component]) -> Component:
    """Lowest known price first, unknown prices last, catalogue order breaks ties."""
    return min(enumerate(candidates), key=lambda ic: (ic[1].price_inr is None, ic[1].price_inr or 0.0, ic[0]))[1]


def _options(role: RoleSpec, catalogue: Catalogue) -> list[Component]:
    return [catalogue.get(role.component)] if role.component else catalogue.by_category(role.category)


def _owned_for(role: RoleSpec, owned: list[Component]) -> Component | None:
    for component in owned:
        if (role.component and component.id == role.component) or \
                (not role.component and component.category == role.category):
            return component
    return None


def _flag(component: Component, field: str) -> bool | None:
    spec = component.specs.get(field)
    return spec.value if spec and isinstance(spec.value, bool) else None


def check_project(template: ProjectTemplate, owned: list[Component], catalogue: Catalogue) -> ProjectSuggestion:
    """Covered and missing roles of one template for the owned parts."""
    names = [CONTROLLER_ROLE] + [n for n in template.roles if n != CONTROLLER_ROLE]
    chosen: dict[str, Component] = {}
    covered: list[CoveredRole] = []
    missing: list[MissingRole] = []
    for name in names:
        role = template.roles[name]
        if name != CONTROLLER_ROLE:
            if role.when and role.when != logic_condition(chosen[CONTROLLER_ROLE]):
                continue
            if role.optional_if:
                other, spec = parse_optional_if(role.optional_if)
                if other in chosen and _flag(chosen[other], spec) is True:
                    continue
        part = _owned_for(role, owned)
        if part:
            covered.append(CoveredRole(role=name, component_id=part.id))
        else:
            part = _cheapest(_options(role, catalogue))
            missing.append(MissingRole(role=name, category=role.category, cheapest_option=part.id,
                                       cheapest_option_name=part.name, price_inr=part.price_inr))
        chosen[name] = part

    prices = [m.price_inr for m in missing if m.price_inr is not None]
    controller = chosen[CONTROLLER_ROLE]
    key = next((k for k in CONTROLLER_KEYS if controller.id.startswith(k)), None)
    return ProjectSuggestion(
        project_type=template.project_type,
        name=template.name,
        can_build=not missing,
        controller=controller.id,
        covered_roles=covered,
        missing_roles=missing,
        extra_cost_inr=round(sum(prices), 2) if prices else (0.0 if not missing else None),
        extra_cost_partial=len(prices) < len(missing),
        requirements=Requirements(project_type=template.project_type, controller=key, wifi=False),
    )


def suggest_from_inventory(component_ids: list[str], catalogue: Catalogue | None = None) -> list[ProjectSuggestion]:
    """One suggestion per project type, fewest missing roles first (then lowest known extra cost)."""
    catalogue = catalogue or default_catalogue()
    known = {c.id for c in catalogue.all()}
    unknown = sorted(set(component_ids) - known)
    if unknown:
        raise InventoryError(f"unknown component ids: {unknown}")
    owned = [c for c in catalogue.all() if c.id in set(component_ids)]  # catalogue order, no duplicates
    results = [check_project(get_template(t), owned, catalogue) for t in PROJECT_TYPES]
    return sorted(results, key=lambda s: (len(s.missing_roles), s.extra_cost_inr is None,
                                          s.extra_cost_inr or 0.0, s.project_type))
