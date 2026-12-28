from dejavu.apt import get_tag, looks_like_security


def test_debian_security():
    assert looks_like_security("stable-security", "Debian-Security") is True


def test_ubuntu_security():
    assert looks_like_security("jammy-security", "Ubuntu") is True


def test_normal_updates():
    assert looks_like_security("jammy-updates", "Ubuntu") is False


def test_debian_kernel_tag():
    assert get_tag("linux-image-6.1.0-18-amd64", {}) == "KERNEL"


def test_ubuntu_kernel_tag():
    assert get_tag("linux-image-generic", {}) == "KERNEL"


def test_tag_from_config():
    assert get_tag("nginx", {"nginx": "WEB"}) == "WEB"


def test_normal_package_has_no_tag():
    assert get_tag("curl", {"nginx": "WEB"}) == ""
