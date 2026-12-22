"""Exercise both Qt windows, localhost TCP, real CPU optimization and CSV round trips."""
import csv
import json
import socket
import time

import pytest

from remote_control.protocol import FILES, receive
from remote_control.preset_editor import expand


def test_fragments_and_invalid_presets():
    """Read a fragmented header and reject truncated frames and invalid beams."""
    a, b = socket.socketpair()
    with a, b:
        data = b'{"version":1,"size":2}'
        a.sendall(len(data).to_bytes(4, 'big')+data[:3])
        a.sendall(data[3:]+b'{}')
        assert receive(b)[1] == b'{}'
        a.sendall(b'00')
        a.shutdown(socket.SHUT_WR)
        with pytest.raises(ValueError):
            receive(b)
    with pytest.raises(ValueError, match='beam ID'):
        expand(dict(gui=dict(scan=dict(kind='amplitude', task_name='scan', start=1,
                                       count=2, step=-.1, beam_id=999))))
    assert expand(dict(mode='tem00'))['mode'] == 'tem00'


def test_loopback(tmp_path, monkeypatch):
    """Upload, load, optimize, scan, auto-download and manually fetch after reconnect."""
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PyQt5.QtCore import QSettings, QTimer
    from PyQt5 import QtWidgets as W
    from GUI import main_window as panel
    from GUI.experiment_workflow import ExperimentWorkflow
    from GUI.qt_task_runner import QtTaskRunner, SLMDisplayBridge
    from remote_control.client import Client
    from remote_control.protocol import request
    from slm_optimization.config import load_preset
    from slm_optimization.optics import build_problem
    from slm_optimization.optimization import optimize_phase
    import numpy as np

    app = W.QApplication.instance() or W.QApplication([])
    settings = QSettings(str(tmp_path/'host.ini'), QSettings.IniFormat)
    retired = dict(first_round=False, target_loss=1e6, patience=1)
    settings.setValue('simulated_controls', json.dumps({
        'base_config': dict(panel.RunConfig().snapshot(), name='historical', **retired),
        'task_name': 'restored',
    }))
    monkeypatch.setattr(panel, 'QSettings', lambda *_: settings)
    monkeypatch.setattr(panel, 'SCAN_ROOT', tmp_path/'scans')
    bridge, runner = SLMDisplayBridge(), QtTaskRunner()
    host = panel.MainWindow(ExperimentWorkflow(slm=bridge), runner, bridge, simulated=True)
    client_settings = QSettings(str(tmp_path/'client.ini'), QSettings.IniFormat)
    client_settings.setValue('folder', str(tmp_path/'client'))
    client = Client(client_settings)
    host.show()
    client.show()
    errors = []
    runner.failed.connect(lambda name, msg: errors.append((name, msg)))

    def wait(condition):
        deadline = time.monotonic()+60
        while not condition() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        assert condition(), (client.status.text(), host.status.text(), errors)

    def generate():
        dialog = app.activeModalWidget()
        try:
            buttons = {button.text(): button for button in dialog.findChildren(W.QPushButton)}
            buttons['Preview'].click()
            if not buttons['Generate'].isEnabled():
                errors.append(dialog.findChild(W.QPlainTextEdit).toPlainText())
                dialog.reject()
                return
            buttons['Generate'].click()
        except Exception as error:
            errors.append(str(error))
            dialog.reject()

    try:
        address = host.receiver.start('127.0.0.1', 0, '127.0.0.1', tmp_path/'received')
        client.port.setText(str(address[1]))
        assert 'Listening' in host.devices.text()
        client.ping()
        wait(lambda: not client.future)
        assert 'online' in client.status.text()
        # Validate the negative paths over real TCP and check the old panel survives.
        assert host._base_config.name == 'historical'
        assert host.optimization_name.text() == 'restored'
        previous = host._config()
        for payload in (b'{', b'{"mode":"broken"}', b'{"corrections":{"lut":{"path":"../x.npy"}}}'):
            with pytest.raises(ValueError):
                request(address, 'UPLOAD_PRESET', payload, filename='bad.json')
        runner.busy = True
        client.upload()
        wait(lambda: not client.future)
        runner.busy = False
        assert 'BUSY' in client.status.text() and host._config() == previous
        for kind in ['single', 'position', 'amplitude', 'hg']:
            scan = None
            if kind in ('position', 'hg'):
                scan = dict(kind='position', start=[0., 0.], count=[2, 1], step=[5., 0.], task_name=kind)
            if kind == 'amplitude':
                scan = dict(kind=kind, beam_id=1, start=1., count=2, step=-.2, task_name=kind)
            raw = dict(name=kind, array_shape=[1, 2], pitch=.15, hardware_shape=[64, 80],
                       mode={'position': 'tem01', 'hg': 'hg'}.get(kind, 'tem00'), hg_order=[1, 1],
                       mask_radii=[3, 6, 8, 1], mask_edge=1, crop_size=48, device='cpu',
                       max_steps=2, record_every=1, waist_reference_rows=64, curvature=.1,
                       gui={'zernike': [[2, 0, .01]]})
            if scan:
                raw['gui']['scan'] = scan
            if kind in ('position', 'hg'):
                raw['angles_deg'] = [33.]
            client.load(dict(raw, **retired))
            client.fields['learning_rate'].setText('0.003')
            client.path = client.folder/(kind+'.json')
            client.save()
            client.open(client.path)
            client.auto.setChecked(False)
            # Exercise a legacy payload sent directly over TCP, then the normal editor.
            client.submit(lambda: request(address, 'UPLOAD_PRESET', json.dumps(dict(raw, **retired)).encode(),
                                          filename='legacy.json'), lambda _: None)
            wait(lambda: not client.future)
            assert host._base_config.name == kind
            client.upload()
            wait(lambda: not client.future)
            assert 'Loaded' in client.status.text(), client.status.text()
            cfg = host._config()
            assert host.scan_settings == scan and cfg.learning_rate == .003 and cfg.mode == raw['mode']
            assert host._zernike == raw['gui']['zernike']
            if not scan:
                legacy = client.path.with_name('legacy.json')
                legacy.write_text(json.dumps(dict(json.loads(client.path.read_text()), **retired)))
                local = load_preset(legacy)
                assert not retired.keys() & local.snapshot().keys()
                expected = build_problem(local)
                actual = build_problem(cfg)
                np.testing.assert_array_equal(actual.target, expected.target)
                result = optimize_phase(actual, cfg)
                assert result.history == optimize_phase(expected, local).history
                assert result.history[-1]['step'] == cfg.max_steps
                host.output.setText(str(tmp_path/'single'))
                host._optimize()
                wait(lambda: not runner.busy)
                assert not errors, errors
                assert list((tmp_path/'single').rglob('metrics.json'))
                continue
            if kind == 'position':
                old = client.pending[0]
                client.upload()
                wait(lambda: not client.future)
                assert 'Loaded' in client.status.text()
                client.download(old)
                wait(lambda: not client.future)
                assert json.loads(old.read_text())['status'] == 'superseded'
            receipt = client.pending[0]
            if kind in ('position', 'hg'):
                assert cfg.spot_count == 1 and cfg.angles_deg == [33.]
                assert 'array_shape' not in json.loads(client.path.read_text())
            QTimer.singleShot(0, generate)
            host._start_parameter_scan()
            assert not errors, errors
            wait(lambda: not runner.busy)
            assert not errors, errors
            client.auto.setChecked(True)
            wait(lambda: not client.pending)
            job = json.loads(receipt.read_text())
            assert job['status'] == 'ready', job
            output = next((tmp_path/'scans').glob(kind+'_*'))
            target = receipt.parent/job['scan_id']
            local_values = expand(json.loads(client.path.read_text()))
            local_values.pop('gui')
            base = load_preset(client.path, overrides=local_values)
            expected_points = panel.build_scan_points(
                base, host.workflow.optimization_corrections(base), scan['kind'],
                **{key: value for key, value in scan.items() if key not in ('kind','task_name')})
            manifest = json.loads((output/'scan.json').read_text())
            assert [point.request for point in expected_points] == [step['request'] for step in manifest['steps']]
            for step, point in zip(manifest['steps'], expected_points):
                assert len(step['beams']) == point.config.spot_count
                saved = json.loads((output/step['config']).read_text())
                assert saved['mode'] == point.config.mode and saved['angles_deg'] == point.config.angles_deg
            for filename in FILES:
                assert (output/filename).read_bytes() == (target/filename).read_bytes()
            with (target/FILES[1]).open() as stream:
                rows = list(csv.DictReader(stream))
            assert len(rows) == 2
            for row in rows:
                assert float(row['normalized_input_amplitude'])**2 == pytest.approx(
                    float(row['normalized_input_intensity']))
            print(kind, rows)
            client.close()
            client = Client(client_settings)
            client.show()
            client.download(receipt)
            wait(lambda: not client.future)
            assert 'ready' in client.status.text()
        with pytest.raises(ValueError):
            request(address, 'UPLOAD_PRESET', b'{}', filename='../bad.json')
    finally:
        client.dirty = False
        client.close()
        host.close()
        wait(lambda: host.usb_shutdown_complete and host._can_close)
