import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--skip-llm-judge",
        action="store_true",
        default=False,
        help="Skip tests marked with @pytest.mark.llm_judge",
    )


def pytest_collection_modifyitems(config, items):
    skip_llm_judge = config.getoption("--skip-llm-judge")

    if not skip_llm_judge:
        return

    for item in items:
        if skip_llm_judge and "llm_judge" in item.keywords:
            item.add_marker(pytest.mark.skip(reason="--skip-llm-judge set"))
