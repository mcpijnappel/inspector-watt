"""The bench board's voltage limit survives a restart of capture alone."""

from capture.config import Config
from capture.service import CaptureService
from capture.sessions import SessionManager

BOARD = {"id": 7, "name": "3V3 board", "max_mv": 3500}


def service(tmp_path) -> CaptureService:
    return CaptureService(Config(ppk2_port="sim://", uart_port="", data_dir=str(tmp_path), max_voltage_mv=4200))


class FakeStore:
    def __init__(self, device=None, fail=False, settings=None):
        self.device, self.fail, self.settings = device, fail, settings

    def saved_settings(self):
        return self.settings

    def active_device(self):
        if self.fail:  # e.g. a schema without the devices table
            raise RuntimeError('relation "devices" does not exist')
        return self.device


def test_pushed_board_is_kept_across_a_restart(tmp_path):
    svc = service(tmp_path)
    svc.set_device(BOARD)
    assert svc.ppk2.max_mv == 3500 and svc.device_pushed

    again = service(tmp_path)  # capture restarted, the api hasn't said anything yet
    assert again.ppk2.device == BOARD and again.ppk2.max_mv == 3500
    assert not again.device_pushed

    again.set_device(None)  # board taken off the bench: kept as "none" too
    assert service(tmp_path).ppk2.max_mv == 4200


def test_failed_database_lookup_keeps_board_and_still_applies_settings(tmp_path):
    service(tmp_path).set_device(BOARD)
    svc = service(tmp_path)
    mgr = SessionManager(svc, FakeStore(fail=True, settings={"max_voltage_mv": 4000}), tmp_path, 0)
    mgr._load_device()
    assert mgr._device_loaded and svc.ppk2.hard_max_mv == 4000
    assert svc.ppk2.device == BOARD and svc.ppk2.max_mv == 3500


def test_database_board_wins_over_the_kept_one(tmp_path):
    # An edit saved while capture was down never reached it: the database has the newer limit.
    service(tmp_path).set_device(BOARD)
    svc = service(tmp_path)
    SessionManager(svc, FakeStore(device={**BOARD, "max_mv": 3000}), tmp_path, 0)._load_device()
    assert svc.ppk2.max_mv == 3000
    assert service(tmp_path).ppk2.max_mv == 3000  # and that is what is kept now


def test_pushed_board_is_not_overridden_by_the_database(tmp_path):
    svc = service(tmp_path)
    svc.set_device(BOARD)  # the api pushed before the database lookup ran
    SessionManager(svc, FakeStore(device={**BOARD, "max_mv": 3000}), tmp_path, 0)._load_device()
    assert svc.ppk2.max_mv == 3500
