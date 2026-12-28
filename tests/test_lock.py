from dejavu.lock import get_lock


def test_lock(tmp_path):
    # tmp_path is a throwaway folder pytest makes for each test
    path = tmp_path / "x.lock"

    first = get_lock(path)
    assert first is not None  # we got the lock

    second = get_lock(path)
    assert second is None  # already taken, so we get nothing

    first.close()  # giving the lock back

    third = get_lock(path)
    assert third is not None  # free again
    third.close()
