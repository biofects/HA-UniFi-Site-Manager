"""Registry ownership and SD-WAN discovery helpers."""


def belongs_to_selection(identifier, selected_sites):
    """Match site, ISP and hardware identifiers without pruning global configs."""
    if identifier.startswith("sdwan_config_"):
        return True
    if identifier.startswith("site_"):
        return identifier[5:] in selected_sites
    return any(
        identifier == site or identifier.startswith(f"{site}_")
        for site in selected_sites
    )


def new_configs(configs, seen):
    """Yield each valid SD-WAN configuration once per platform setup."""
    for config in configs or ():
        if not isinstance(config, dict):
            continue
        key = config.get("id")
        if isinstance(key, str) and key and key not in seen:
            seen.add(key)
            yield config
