"""Exercise USB slot ordering and persistent trigger handling without physical devices."""
import ctypes as ct
import socket
from unittest.mock import Mock

import numpy as np
from PIL import Image
import pytest

from usb_scan import core


class SDK:
    def __init__(self):
        self.mode = 1
        self.frames = {}
        self.selected = []
        self.fail_slot = None

    def Open_Dev(self, ids, count):
        ids[0] = 7
        return 1

    def Close_Dev(self, ids, count):
        return 1

    def Check_HeadSerial(self, board, serial, size):
        serial.value = b'LSH1234567'
        return 1

    def Mode_Check(self, board, mode):
        ct.cast(mode, ct.POINTER(core.U32))[0] = self.mode
        return 1

    def Write_FMemArray(self, board, pointer, size, cols, rows, slot):
        if slot == self.fail_slot:
            return 0
        self.frames[slot] = np.ctypeslib.as_array(pointer, shape=(size,)).copy().reshape(rows, cols)
        return 1

    def Change_DispSlot(self, board, slot):
        self.selected.append(slot)
        return 1


@pytest.fixture
def connected(tmp_path, monkeypatch):
    monkeypatch.setattr(core, 'SHAPE', (8, 12))
    sdk = SDK()
    monkeypatch.setattr(core, '_library', lambda directory: (sdk, Mock()))
    for name, level in [('02.bmp', 2), ('01.BMP', 1), ('10.bmp', 10)]:
        Image.fromarray(np.full(core.SHAPE, level, np.uint8)).save(tmp_path/name)
    (tmp_path/'ignored.txt').write_text('ignored')
    controller = core.USBScan()
    controller.connect(tmp_path)
    yield controller, sdk, tmp_path
    controller.armed = False
    controller.close()


@pytest.mark.parametrize('switch_ok', [True, False])
def test_connect_usb_reboots_once_and_verifies_mode(connected, switch_ok):
    controller, sdk, folder = connected
    controller.close()
    sdk.mode = 0
    sdk.Mode_Select = Mock(return_value=1)
    sdk.Reboot = Mock(side_effect=lambda board: setattr(sdk, 'mode', int(switch_ok)))
    cancel = Mock()
    cancel.wait.return_value = False
    if switch_ok:
        assert controller.connect_usb(folder, cancel=cancel)['mode'] == 1
        controller.close()
        assert controller.connect_usb(folder)['mode'] == 1
    else:
        with pytest.raises(RuntimeError, match='not confirmed'):
            controller.connect_usb(folder, cancel=cancel)
        assert not controller.status()['connected']
    sdk.Mode_Select.assert_called_once_with(7, 1)
    sdk.Reboot.assert_called_once_with(7)


def test_dvi_switch_and_reconnect_without_extra_reboot(connected):
    controller, sdk, folder = connected
    controller.close()
    sdk.Mode_Select = Mock(return_value=1)
    sdk.Reboot = Mock(side_effect=lambda board: setattr(sdk, 'mode', 0))
    cancel = Mock()
    cancel.wait.return_value = False
    for _ in range(2):
        assert controller.connect_mode(folder, target_mode=0, cancel=cancel)['mode'] == 0
        controller.close()
    sdk.Mode_Select.assert_called_once_with(7, 0)
    sdk.Reboot.assert_called_once_with(7)


def test_preload_sorted_bytes_and_manual_selection(connected):
    controller, sdk, folder = connected
    paths = core.bmp_files(folder)
    assert [p.name for p in paths] == ['01.BMP', '02.bmp', '10.bmp']
    controller.preload(paths, start_slot=5)
    assert not sdk.selected  # Preloading does not select slots.
    assert [sdk.frames[i][0, 0] for i in (5, 6, 7)] == [1, 2, 10]
    assert controller.select(1)[:2] == (1, 6)
    assert controller.advance()[:2] == (2, 7)
    with pytest.raises(RuntimeError, match='End of sequence'):
        controller.advance()


def test_partial_upload_cannot_be_selected(connected):
    controller, sdk, folder = connected
    controller.preload(core.bmp_files(folder))
    sdk.fail_slot = 1
    with pytest.raises(RuntimeError, match='Write_FMemArray'):
        controller.preload(core.bmp_files(folder))
    assert not controller.slots
    with pytest.raises(ValueError):
        controller.select(0)


def test_invalid_image_is_rejected_before_writes(connected):
    controller, sdk, folder = connected
    Image.fromarray(np.zeros((2, 2), np.uint8)).save(folder/'bad.bmp')
    with pytest.raises(ValueError, match='expected grayscale'):
        controller.preload(core.bmp_files(folder))
    assert not sdk.frames


def test_persistent_trigger_sequence_end_repeat_and_stop(connected):
    controller, sdk, folder = connected
    controller.preload(core.bmp_files(folder), start_slot=5)
    server = core.TriggerServer(controller)
    address = server.start('127.0.0.1', 0)
    try:
        with socket.create_connection(address, timeout=2) as client:
            with client.makefile('rb') as reply:
                def command(message):
                    client.sendall(message+b'\n')
                    return reply.readline().decode().strip()
                assert command(b'PING') == 'PONG'
                for index, slot in enumerate((5, 6, 7)):
                    assert command(b'NEXT').startswith(f'OK {index} {slot} ')
                assert command(b'NEXT').startswith('ERR End of sequence')
                legacy = command(b'SELECT 0').split()
                assert legacy[:3] == ['OK', '0', '5'] and len(legacy) == 4
                assert command(b'SELECT 1').startswith('OK 1 6 ')
                assert command(b'SELECT 999').startswith('ERR ')
                with pytest.raises(RuntimeError, match='active manual/trigger'):
                    controller.select(0)
                assert sdk.selected == [5, 6, 7, 5, 6]
        server.stop()
        address = server.start('127.0.0.1', 0, repeat=True)
        with socket.create_connection(address, timeout=2) as client:
            with client.makefile('rb') as reply:
                for _ in range(4):
                    client.sendall(b'NEXT\n')
                    assert reply.readline().startswith(b'OK ')
        assert sdk.selected[-4:] == [5, 6, 7, 5]
        assert controller.status()['triggers'] == 4
    finally:
        server.stop()
    assert not controller.status()['armed']


def test_stop_closes_idle_persistent_clients(connected):
    controller, sdk, folder = connected
    controller.preload(core.bmp_files(folder))
    server = core.TriggerServer(controller)
    address = server.start('127.0.0.1', 0)
    with socket.create_connection(address, timeout=2) as client:
        with client.makefile('rb') as reply:
            client.sendall(b'PING\n')
            assert reply.readline() == b'PONG\n'
            server.stop()
            assert reply.readline() == b''
    assert not controller.status()['armed']


def test_panel_manual_selection_and_asynchronous_shutdown(connected, monkeypatch, tmp_path):
    """Exercise the real panel against the mock SDK without persisting user settings."""
    import time
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PyQt5.QtCore import QSettings
    from PyQt5.QtWidgets import QApplication
    from GUI import main_window as panel

    monkeypatch.setattr(panel, 'QSettings', lambda *_: QSettings(
        str(tmp_path/'usb-settings.ini'), QSettings.IniFormat))
    app = QApplication.instance() or QApplication([])
    controller, sdk, folder = connected
    from GUI.experiment_workflow import ExperimentWorkflow
    from GUI.qt_task_runner import QtTaskRunner, SLMDisplayBridge
    monkeypatch.setattr(panel, 'USBScan', lambda: controller)
    bridge, runner = SLMDisplayBridge(), QtTaskRunner()
    widget = panel.MainWindow(ExperimentWorkflow(slm=bridge), runner, bridge)
    widget.show()

    def wait_for(predicate):
        deadline = time.monotonic()+5
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        assert predicate()

    try:
        assert 'Enable USB / Reboot' not in widget.usb_buttons
        assert 'Connected / USB' in widget.devices.text()
        widget._usb_disconnect()
        wait_for(lambda: widget.usb_future is None)
        assert 'Disconnected / --' in widget.devices.text()
        widget._usb_connect()
        wait_for(lambda: widget.usb_future is None)
        assert 'Connected / USB' in widget.devices.text()
        widget.usb_folder.setText(str(folder))
        widget._usb_upload()
        wait_for(lambda: widget.usb_future is None)
        assert widget.usb_table.item(0, 2).text() == '01.BMP'
        assert widget.usb_buttons['Display selected'].isEnabled()
        widget.usb_table.selectRow(1)
        widget._usb_select()
        wait_for(lambda: widget.usb_future is None)
        assert sdk.selected == [1]
        widget.usb_start_slot.setValue(3)
        widget._usb_update_buttons()
        assert not widget.usb_buttons['Display selected'].isEnabled()
        widget.usb_mode.setCurrentIndex(1)
        assert not widget.usb_buttons['Arm triggers'].isEnabled()

        from hardware_control.slm import Monitor
        widget._usb_disconnect()
        wait_for(lambda: widget.usb_future is None)
        widget.slm_config = panel.SLMConfig(monitor_index=1)
        monitor = Monitor(1, 'SLM', 0, 0, 1280, 1024)
        monkeypatch.setattr(panel, 'list_monitors', lambda: (monitor,))
        display = Mock(simulated=False, connected=False)
        display.initialize.side_effect = lambda: setattr(display, 'connected', True)
        display.close.side_effect = lambda: setattr(display, 'connected', False)
        monkeypatch.setattr(panel, 'SLMController', Mock(return_value=display))
        sdk.Mode_Select = Mock(return_value=0)
        widget._connect_dvi()
        wait_for(lambda: widget.usb_future is None)
        assert 'Mode_Select' in widget.status.text()
        display.initialize.assert_not_called()

        sdk.mode = 0
        widget._connect_dvi()
        wait_for(lambda: widget.usb_future is None)
        assert widget.devices.text().endswith('Connected / DVI     TCP  Stopped')
        assert not controller.status()['connected']

        sdk.Open_Dev = Mock(return_value=0)
        widget._connect_dvi()
        wait_for(lambda: widget.usb_future is None)
        assert widget.devices.text().endswith('Connected / DVI (unverified)     TCP  Stopped')
        assert display.initialize.call_count == 2
    finally:
        widget.close()
        wait_for(lambda: widget.usb_shutdown_complete and widget._can_close and not widget.isVisible())
    assert not controller.status()['connected']
