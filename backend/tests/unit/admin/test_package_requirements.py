import pytest

from backend.core.sandbox.package_requirements import parse_requirements


def test_accepts_unlisted_packages_and_standard_requirement_syntax() -> None:
    requirements = parse_requirements(["scipy>=1.12", "PuLP[cbc]==3.3.0"])
    assert [requirement.name for requirement in requirements] == ["scipy", "PuLP"]
    assert requirements[1].extras == {"cbc"}


@pytest.mark.parametrize(
    "requirements",
    [
        ["pulp\n--index-url https://attacker.example"],
        ["--extra-index-url https://attacker.example"],
        ["pulp @ https://attacker.example/pulp.whl"],
        ["scikit-learn", "scikit_learn"],
        ["pulp\x00ignored"],
    ],
)
def test_rejects_requirement_file_injection_and_ambiguous_names(
    requirements: list[str],
) -> None:
    with pytest.raises(ValueError):
        parse_requirements(requirements)
