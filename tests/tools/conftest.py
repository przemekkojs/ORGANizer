"""Tool tests: the ``slow`` marker."""


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: runs a multi-process fit (deselect with -m 'not slow')")
