from dejavu.restarts import reboot_needed, reboot_reasons


def test_reboot_needed(tmp_path):
    marker = tmp_path / "reboot-required"
    assert reboot_needed(str(marker)) is False
    marker.write_text("*** System restart required ***")
    assert reboot_needed(str(marker)) is True


def test_reboot_reasons_no_duplicates(tmp_path):
    pkgs = tmp_path / "reboot-required.pkgs"
    pkgs.write_text("linux-image-6.8.0\nlibc6\nlinux-image-6.8.0\n")
    assert reboot_reasons(str(pkgs)) == ["linux-image-6.8.0", "libc6"]


def test_reboot_reasons_missing_file(tmp_path):
    assert reboot_reasons(str(tmp_path / "nope")) == []
