from tools.migrations import check


def test_migrations_apply_roll_back_and_clean_rebuild() -> None:
    check()
