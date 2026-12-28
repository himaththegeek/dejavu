def get_tag(name, tags):
    # kernel packages: Debian "linux-image-6.1.0-18-amd64", Ubuntu "linux-image-generic"
    if name.startswith("linux-image"):
        return "KERNEL"
    if name.startswith("linux-modules"):
        return "KERNEL"
    if name.startswith("linux-generic"):
        return "KERNEL"
    # anything else comes from the config's [tags] table, or empty text
    return tags.get(name, "")


def looks_like_security(archive, label):
    # Debian: archive is "stable-security". Ubuntu: "jammy-security".
    return "security" in archive.lower() or "security" in label.lower()


def get_upgradable(tags):
    import apt  # imported here so tests still work without python3-apt

    cache = apt.Cache()
    packages = []

    for pkg in cache:
        if not pkg.is_upgradable:
            continue

        new = pkg.candidate  # the version we could upgrade to

        security = False
        for origin in new.origins:
            if looks_like_security(origin.archive, origin.label):
                security = True

        packages.append(
            {
                "name": pkg.name,
                "old_version": pkg.installed.version,
                "new_version": new.version,
                "security": security,
                "tag": get_tag(pkg.name, tags),
            }
        )

    packages.sort(key=lambda p: p["name"])
    return packages
