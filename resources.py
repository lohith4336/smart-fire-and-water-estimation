"""Arithmetic for an incident commander's plan. No defaults from images or priority."""

LIMITS = {
    "flow_lpm": (1, 1_000_000),
    "duration_min": (1, 10080),
    "tank_l": (1, 1_000_000),
    "minimum_trucks": (0, 9999),
    "points": (0, 9999),
    "units_per_point": (1, 9999),
}
WATER_FIELDS = ("flow_lpm", "duration_min", "tank_l")


def normalize_plan(data):
    if not isinstance(data, dict):
        raise ValueError("Enter a station resource plan.")
    water = data.get("water")
    if water not in (None, "Confirmed", "Excluded"):
        raise ValueError("Choose whether water is approved for this incident.")
    agent = data.get("extinguisher_type")
    if agent is None:
        agent = ""
    if not isinstance(agent, str) or len(agent.strip()) > 80 or "\x00" in agent:
        raise ValueError("Use up to 80 characters for the extinguisher type.")
    result = {"water": water, "extinguisher_type": agent.strip()}
    for field, (minimum, maximum) in LIMITS.items():
        number = data.get(field)
        if number is not None:
            if type(number) is not int or not minimum <= number <= maximum:
                raise ValueError(f"Enter a whole number from {minimum} to {maximum} for {field.replace('_', ' ')}.")
            if field in WATER_FIELDS and water != "Confirmed":
                raise ValueError("Confirm water suitability before entering a water supply plan.")
        result[field] = number
    if result["points"] == 0:
        result.update(units_per_point=None, extinguisher_type="")
    return result


def totals(plan):
    """Round the reserve up to full litres and the load to full vehicles."""
    base = reserve = total = loads = units = None
    trucks = plan["minimum_trucks"]
    if plan["water"] == "Confirmed":
        if plan["flow_lpm"] and plan["duration_min"]:
            base = plan["flow_lpm"] * plan["duration_min"]
            reserve = (base + 9) // 10
            total = base + reserve
            if plan["tank_l"]:
                loads = (total + plan["tank_l"] - 1) // plan["tank_l"]
        trucks = max(trucks or 0, loads) if loads is not None else None
    if plan["points"] == 0:
        units = 0
    elif plan["points"] and plan["units_per_point"]:
        units = plan["points"] * plan["units_per_point"]
    return dict(base_l=base, reserve_l=reserve, total_l=total, tank_loads=loads,
                trucks=trucks, extinguishers=units)
