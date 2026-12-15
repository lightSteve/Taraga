import socket

import pytest

from terminal.__main__ import port_in_use, run


@pytest.fixture
def busy():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        yield server.getsockname()[1]


def test_port_check_sees_a_running_server(busy):
    assert port_in_use("127.0.0.1", busy)


def test_port_check_passes_when_free():
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        free = other.getsockname()[1]
    assert not port_in_use("127.0.0.1", free)


def test_run_explains_how_to_stop_the_old_server(busy, settings):
    from dataclasses import replace

    with pytest.raises(SystemExit) as stopped:
        run(replace(settings, host="127.0.0.1", port=busy), auth=None)
    assert f"lsof -ti tcp:{busy} -sTCP:LISTEN" in str(stopped.value)
