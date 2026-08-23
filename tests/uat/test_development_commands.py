from tools.dev import CHECK_ORDER, CommandSpec, run_aggregate


def test_aggregate_check_stops_and_fails_on_a_constituent_failure() -> None:
    observed: list[str] = []

    def fail_lint(spec: CommandSpec) -> int:
        observed.append(spec.name)
        return 9 if spec.name == "lint" else 0

    assert run_aggregate(executor=fail_lint) == 9
    assert observed == list(CHECK_ORDER[:3])
