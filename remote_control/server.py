"""Trusted-LAN receiver. Only the Qt thread may apply an uploaded preset."""
from concurrent.futures import Future
from ipaddress import IPv4Address
import json
from pathlib import Path
from shutil import copyfile
import socketserver
from threading import Thread
from uuid import uuid4, UUID

from PyQt5 import QtWidgets as W
from PyQt5.QtCore import QObject, pyqtSignal, Qt

from .protocol import receive, send, FILES
from .preset_editor import expand
from slm_optimization.result_paths import validate_task_name


def save_state(folder, **state):
    """Publish a complete status record atomically."""
    tmp = folder/'state.tmp'
    tmp.write_text(json.dumps(state), encoding='utf8')
    tmp.replace(folder/'state.json')


class Handler(socketserver.BaseRequestHandler):
    """Handle a single short request without blocking the Qt event loop."""
    def handle(self):
        sock = self.request
        sock.settimeout(15)
        server = self.server
        if self.client_address[0] != server.allowed:
            return
        try:
            server.owner.changed.emit('Connected')
            header, data = receive(sock)
            command = header['command']
            payload = b''
            if command == 'PING':
                result = dict(status='online')
            elif command == 'UPLOAD_PRESET':
                server.owner.changed.emit('Receiving')
                name = validate_task_name(header['filename'])
                if not name.lower().endswith('.json') or len(name) > 100:
                    raise ValueError('Expected a JSON filename')
                config = expand(json.loads(data.decode('utf-8-sig')))
                # The only accessible external inputs are files under the host correction folder.
                for source in (config, config.get('evaluation_target') or {}):
                    for entry in source.get('corrections', {}).values():
                        if entry is None or entry.get('enabled', True) is False:
                            continue
                        if 'patch_size' in entry:
                            patch = entry['patch_size']
                            if type(patch) is not int or patch < 1 or patch > min(config.get('hardware_shape', (1024,1272))):
                                raise ValueError('Invalid patch size')
                        if 'path' in entry:
                            ref = Path(entry['path'])
                            if ref.anchor or '..' in ref.parts or ':' in str(ref):
                                raise ValueError('Use a relative host correction path')
                            root = server.root/'corrections'
                            path = (root/ref).resolve(strict=True)
                            if not path.is_relative_to(root.resolve()) or not path.is_file():
                                raise ValueError('Invalid correction path')
                            entry['path'] = str(path)
                folder = server.root/uuid4().hex
                folder.mkdir()
                path = folder/'preset.json'
                path.write_text(json.dumps(config, allow_nan=False), encoding='utf8')
                future = Future()
                server.owner.upload.emit(server, path, name, future)
                try:
                    result = future.result(timeout=25)
                except TimeoutError:
                    future.cancel()
                    raise ValueError('GUI did not acknowledge upload')
            elif command in ('GET_STATUS', 'GET_SCAN_RESULTS'):
                folder = server.root/UUID(header['preset_id']).hex
                result = json.loads((folder/'state.json').read_text(encoding='utf8'))
                if command == 'GET_SCAN_RESULTS':
                    if result['status'] != 'ready' or header['scan_id'] != result['scan_id']:
                        raise ValueError('Scan not ready or ID changed')
                    filename = header['filename']
                    if filename not in FILES:
                        raise ValueError('Unsupported result file')
                    payload = (folder/UUID(result['scan_id']).hex/filename).read_bytes()
            else:
                raise ValueError('Unknown command')
            send(sock, dict(result, ok=True), payload)
        except Exception as exc:
            try:
                send(sock, dict(ok=False, error=str(exc)[:500]))
            except OSError:
                pass
        finally:
            if server.owner.server is server:
                server.owner.changed.emit('Listening')


class Receiver(QObject):
    """Own the receiver and bind each uploaded preset to its scan result."""
    upload = pyqtSignal(object, object, str, object)
    changed = pyqtSignal(str)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.server = self.active = self.running = None
        self.state = 'Stopped'
        self.upload.connect(self.apply, Qt.QueuedConnection)
        self.changed.connect(self.update, Qt.QueuedConnection)

    def update(self, state):
        """Show socket status separately from USB trigger status."""
        self.state = state + f' :{self.server.server_address[1]}' if self.server else 'Stopped'
        self.window._device_status()

    def start(self, host, port, allowed, root):
        """Listen on the configured interface for one trusted client IP."""
        if self.server:
            raise ValueError('Stop the receiver before restarting')
        allowed = str(IPv4Address(allowed))
        root = Path(root).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        server = socketserver.ThreadingTCPServer((str(IPv4Address(host)), port), Handler)
        server.daemon_threads = True
        server.owner, server.allowed, server.root = self, allowed, root
        self.server = server
        Thread(target=server.serve_forever, args=(.05,), daemon=True).start()
        self.update('Listening')
        return server.server_address

    def stop(self):
        """Stop new connections and prevent late GUI updates."""
        server, self.server = self.server, None
        if server:
            server.shutdown()
            server.server_close()
        self.update('Stopped')

    def apply(self, server, path, name, future):
        """Acknowledge only after validation and GUI field replacement."""
        if not future.set_running_or_notify_cancel():
            return
        w = self.window
        try:
            if (server is not self.server or w._closing or w.runner.busy or
                    W.QApplication.activeModalWidget() is not None):
                raise ValueError('BUSY')
            folder = path.parent
            save_state(folder, status='loaded', filename=name)
            w._import_preset(path, remote=True)
            self.active = folder if w.scan_settings else None
            w.tabs.setCurrentIndex(1)
            w.status.setText(f'Received {name}')
            future.set_result(dict(preset_id=folder.name, loaded=True, filename=name,
                                   kind=(w.scan_settings or {}).get('kind', 'single')))
        except Exception as error:
            path.unlink(missing_ok=True)
            (path.parent/'state.json').unlink(missing_ok=True)
            path.parent.rmdir()
            future.set_exception(error)

    def detach(self):
        """Stop pending clients waiting for a preset replaced before use."""
        if self.active is not None:
            state = json.loads((self.active/'state.json').read_text(encoding='utf8'))
            if state['status'] == 'loaded':
                save_state(self.active, status='superseded')
            self.active = None

    def begin(self):
        """Give the generated scan a distinct result directory."""
        if self.active and self.window.scan_settings:
            folder = self.active
            scan_id = uuid4().hex
            (folder/scan_id).mkdir()
            save_state(folder, status='running', scan_id=scan_id)
            self.running = folder, scan_id
            self.active = None

    def finish(self, output=None, error=None):
        """Expose only the two CSV files once the generation worker finishes."""
        if self.running is None:
            return
        folder, scan_id = self.running
        self.running = None
        try:
            if output:
                for name in FILES:
                    copyfile(output/name, folder/scan_id/name)
        except OSError as exc:
            error = str(exc)
        save_state(folder, status='failed' if error else 'ready', scan_id=scan_id, error=error)

    def settings(self, layout, settings):
        """Add persisted listener controls to the Device Settings dialog."""
        box = W.QGroupBox('TCP Preset Receiver')
        layout.addWidget(box)
        form = W.QFormLayout(box)
        entries = {}
        for key, default in [('Listen IPv4', '127.0.0.1'), ('Port', '5556'),
                             ('Client IPv4', '127.0.0.1'), ('Folder', str(Path.home()/'received_presets'))]:
            entry = W.QLineEdit(str(settings.value('tcp/'+key, default)))
            entries[key] = entry
            if key == 'Folder':
                folder_row = W.QHBoxLayout()
                folder_row.addWidget(entry)
                browse = W.QPushButton('Browse…')
                folder_row.addWidget(browse)
                form.addRow(key, folder_row)

                def choose_folder(checked=False, folder_entry=entry):
                    path = W.QFileDialog.getExistingDirectory(box, 'Select preset receiver folder', folder_entry.text())
                    if path:
                        folder_entry.setText(path)

                browse.clicked.connect(choose_folder)
            else:
                form.addRow(key, entry)
        status = W.QLabel(self.state)
        start, stop = W.QPushButton('Start TCP'), W.QPushButton('Stop TCP')
        form.addRow(start, stop)
        form.addRow(status)

        def toggle(on):
            try:
                if on:
                    values = [entry.text().strip() for entry in entries.values()]
                    if not values[3] or not 1 <= int(values[1]) <= 65535:
                        raise ValueError('Enter folder and valid TCP port')
                    self.start(values[0], int(values[1]), values[2], values[3])
                    for key, value in zip(entries, values):
                        settings.setValue('tcp/'+key, value)
                else:
                    self.stop()
                status.setText(self.state)
            except Exception as error:
                status.setText(str(error))
                if not self.server:
                    self.state = 'Error'
                    self.window._device_status()
        start.clicked.connect(lambda: toggle(True))
        stop.clicked.connect(lambda: toggle(False))
