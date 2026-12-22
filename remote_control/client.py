"""Run with python -m remote_control.client. Only PyQt5 and the preset modules are needed."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from uuid import UUID

from PyQt5 import QtWidgets as W
from PyQt5.QtCore import QSettings, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices

from slm_optimization.config import RunConfig
from .preset_editor import ARRAY, DEFAULTS, EXPORT, KINDS, expand, portable
from .protocol import FILES, request


def write(path, data):
    """Publish complete files only."""
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)


def encode(values):
    """Use strict, portable UTF-8 JSON for disk and network transfers."""
    return json.dumps(values, indent=2, ensure_ascii=False, allow_nan=False).encode()


def fetch(address, folder, preset_id):
    """Poll one upload and download its two tables with the same scan ID."""
    state, _ = request(address, 'GET_STATUS', preset_id=preset_id)
    if state['status'] != 'ready':
        return state
    scan_id = UUID(state['scan_id']).hex
    target = folder/scan_id
    target.mkdir(exist_ok=True)
    for filename in FILES:
        _, data = request(address, 'GET_SCAN_RESULTS', preset_id=preset_id,
                          scan_id=scan_id, filename=filename)
        write(target/filename, data)
    return state


class Client(W.QMainWindow):
    """Edit portable presets and monitor a durable queue of scan downloads."""
    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings or QSettings('SLM Research', 'PresetClient')
        self.setWindowTitle('SLM Preset Manager')
        self.resize(960, 740)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.future = self.path = None
        self.pending = []
        self.folder = Path(self.settings.value('folder', str(Path.home()/'local_presets')))
        self.folder.mkdir(parents=True, exist_ok=True)
        self.host = W.QLineEdit(self.settings.value('host', '127.0.0.1'))
        self.port = W.QLineEdit(self.settings.value('port', '5556'))
        self.port.setMaximumWidth(80)
        self.status = W.QLabel('Ready')
        self.status.setWordWrap(True)
        body = W.QWidget()
        self.setCentralWidget(body)
        layout = W.QVBoxLayout(body)

        def row(*items):
            bar = W.QHBoxLayout()
            layout.addLayout(bar)
            for item in items:
                if isinstance(item, tuple):
                    text, fn = item
                    item = W.QPushButton(text)
                    item.clicked.connect(lambda _, action=fn: self.guard(action))
                bar.addWidget(item)

        row(W.QLabel('Host'), self.host, W.QLabel('TCP port'), self.port,
            ('Test connection', self.ping), ('Select folder', self.choose))
        split = W.QSplitter()
        layout.addWidget(split, 1)
        library = W.QWidget()
        library_layout = W.QVBoxLayout(library)
        library_layout.setContentsMargins(0, 0, 0, 0)
        library_layout.addWidget(W.QLabel('Local presets'))
        self.files = W.QListWidget()
        library_layout.addWidget(self.files, 1)
        self.empty_library = W.QLabel('No presets here. Use Save As or select a folder containing JSON presets.')
        self.empty_library.setWordWrap(True)
        library_layout.addWidget(self.empty_library)
        library_layout.addStretch()
        split.addWidget(library)
        self.files.itemDoubleClicked.connect(lambda item: self.guard(lambda: self.open(self.folder/item.text())))
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        split.addWidget(scroll)
        split.setSizes([220, 700])
        page = W.QWidget()
        scroll.setWidget(page)
        self.form = W.QFormLayout(page)
        self.kind = W.QComboBox()
        self.kind.addItems(['Single Optimization', 'Position Scan', 'Amplitude Scan'])
        self.form.addRow('Task type', self.kind)
        self.mode = W.QComboBox()
        self.mode.addItems(['tem00', 'tem01', 'hg'])
        self.form.addRow('Beam mode', self.mode)
        self.fields = {}
        for key in ('name', 'waist_row_px', 'hg_order', 'angles_deg', *ARRAY, 'max_steps',
                    'curvature', 'learning_rate', 'zernike', 'corrections', 'task_name',
                    'start', 'count', 'step', 'beam_id'):
            field = W.QLineEdit()
            self.fields[key] = field
            self.form.addRow(key.replace('_', ' ').capitalize(), field)
            field.textEdited.connect(self.mark)
        self.label('waist_row_px', 'Waist (FFT row px)')
        self.label('angles_deg', 'Angles (degrees, list or null)')
        self.advanced_json = ''
        advanced_button = W.QPushButton('Advanced Settings…')
        advanced_button.clicked.connect(self.edit_advanced)
        self.form.addRow(advanced_button)
        self.kind.currentIndexChanged.connect(self.change_kind)
        self.mode.currentTextChanged.connect(self.visibility)
        self.mode.currentTextChanged.connect(self.mark)
        row(('New', self.new), ('Open', self.browse), ('Refresh', self.refresh),
            ('Save', self.save), ('Save As', lambda: self.save(True)),
            ('Validate', self.validate), ('Upload', self.upload))
        self.auto = W.QCheckBox('Auto-download scan results')
        self.auto.setChecked(True)
        self.jobs = W.QComboBox()
        row(self.auto, self.jobs, ('Download results', self.download),
            ('Open results', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.results)))))
        layout.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(100)
        self.monitor = QTimer(self)
        self.monitor.timeout.connect(self.check)
        self.monitor.start(2000)
        self.refresh()
        self.load({})
        last = self.settings.value('last', '')
        if last and Path(last).is_file():
            self.guard(lambda: self.open(Path(last)))

    def guard(self, action):
        """Show validation and network errors without closing the editor."""
        try:
            action()
        except Exception as error:
            self.status.setText(f'Error: {error}')

    def label(self, key, text):
        self.form.labelForField(self.fields[key]).setText(text)

    def mark(self, *_):
        self.dirty = True

    def discard(self):
        return not self.dirty or W.QMessageBox.question(
            self, 'Unsaved changes', 'Discard unsaved edits?') == W.QMessageBox.Yes

    def visibility(self, *_):
        """Hide array geometry for a moving probe and show only useful scan inputs."""
        kind = KINDS[self.kind.currentIndex()]
        position = kind == 'position'
        for key, field in self.fields.items():
            show = True
            if key in ARRAY:
                show = not position
            elif key in ('start', 'step', 'count', 'task_name', 'beam_id'):
                show = kind != 'single' and (key != 'beam_id' or kind == 'amplitude')
            elif key == 'hg_order':
                show = self.mode.currentText() == 'hg'
            elif key == 'angles_deg':
                show = not position or self.mode.currentText() != 'tem00'
            field.setVisible(show)
            self.form.labelForField(field).setVisible(show)
        self.label('start', 'Start [row, col]' if position else 'Start field factor')
        self.label('step', 'Step [X %, Y %]' if position else 'Amplitude increment')
        self.label('count', 'Count [Nx, Ny]' if position else 'Points')

    def edit_advanced(self):
        """Edit advanced JSON in a dialog and commit only on acceptance."""
        dialog = W.QDialog(self)
        dialog.setWindowTitle('Advanced Settings')
        dialog.resize(680, 520)
        layout = W.QVBoxLayout(dialog)
        editor = W.QPlainTextEdit(self.advanced_json)
        layout.addWidget(editor)
        error = W.QLabel()
        error.setWordWrap(True)
        layout.addWidget(error)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        layout.addWidget(buttons)

        def accept():
            text = editor.toPlainText()
            try:
                if not isinstance(json.loads(text), dict):
                    raise ValueError('Enter a JSON object')
            except ValueError as exc:
                error.setText(str(exc))
                return
            if text != self.advanced_json:
                self.advanced_json = text
                self.mark()
            dialog.accept()

        buttons.accepted.connect(accept)
        buttons.rejected.connect(dialog.reject)
        dialog.exec_()

    def change_kind(self, *_):
        """Initialize task-dependent defaults without changing common fields."""
        kind = KINDS[self.kind.currentIndex()]
        for key, value in DEFAULTS.get(kind, {}).items():
            self.fields[key].setText(json.dumps(value))
        if kind == 'position':
            try:
                angles = json.loads(self.fields['angles_deg'].text())
                if angles:
                    self.fields['angles_deg'].setText(json.dumps(angles[:1]))
            except ValueError:
                pass
        if self.advanced_json:
            try:
                values = json.loads(self.advanced_json)
                if isinstance(values, dict):
                    for key in EXPORT:
                        if kind == 'single':
                            values.setdefault(key, RunConfig().snapshot()[key])
                        else:
                            values.pop(key, None)
                    self.advanced_json = json.dumps(values, indent=2)
            except ValueError:
                pass
        self.visibility()
        self.mark()

    def load(self, raw):
        """Populate editable fields and preserve the remaining config as JSON."""
        values = expand(raw)
        gui = values.pop('gui')
        scan = gui.get('scan') or {}
        self.gui = gui
        cfg = RunConfig(**values)
        data = cfg.snapshot()
        self.kind.setCurrentIndex(KINDS.index(scan.get('kind', 'single')))
        self.mode.setCurrentText(data.pop('mode'))
        data['waist_row_px'] = data.pop('waist_scale')*cfg.waist_row_px_per_scale
        data['zernike'] = gui.get('zernike', [])
        data['task_name'] = scan.get('task_name', 'parameter_scan')
        for key, field in self.fields.items():
            value = data.pop(key, scan.get(key))
            field.setText(value if key in ('name', 'task_name') else json.dumps(value))
        for key in ('output_root', 'preset_dir'):
            data.pop(key)
        if scan and scan['kind'] == 'position':
            self.fields['positions'].setText('null')
        if scan:
            for key in EXPORT:
                data.pop(key, None)
        self.advanced_json = json.dumps(data, indent=2)
        self.visibility()
        self.dirty = False

    def values(self):
        """Rebuild and validate the exact payload used for Save and Upload."""
        kind = KINDS[self.kind.currentIndex()]
        data = json.loads(self.advanced_json)
        if not isinstance(data, dict):
            raise ValueError('Other settings must be a JSON object')
        data['mode'] = self.mode.currentText()
        gui = dict(self.gui)
        gui.pop('scan', None)
        for key, field in self.fields.items():
            if field.isHidden() or key in ('task_name', 'start', 'step', 'count', 'beam_id'):
                continue
            data[key] = field.text() if key == 'name' else json.loads(field.text())
        gui['zernike'] = data.pop('zernike')
        if kind != 'single':
            gui['scan'] = dict(kind=kind, task_name=self.fields['task_name'].text(),
                               **{key: json.loads(self.fields[key].text()) for key in DEFAULTS[kind]})
        waist = data.pop('waist_row_px')
        data['waist_scale'] = waist/RunConfig(**data).waist_row_px_per_scale
        data['gui'] = gui
        result = portable(data)
        expand(result)
        return result

    def validate(self):
        self.values()
        self.status.setText('Local configuration valid')

    def refresh(self):
        """List presets and recover pending transfers after a client restart."""
        self.files.clear()
        self.files.addItems(sorted(p.name for p in self.folder.glob('*.json')))
        self.files.setToolTip(str(self.folder))
        self.files.setVisible(self.files.count() > 0)
        self.empty_library.setVisible(self.files.count() == 0)
        self.results = self.folder/'results'
        self.results.mkdir(exist_ok=True)
        self.pending.clear()
        self.jobs.clear()
        for path in sorted(self.results.glob('*/job.json'), reverse=True):
            job = json.loads(path.read_text('utf8'))
            self.jobs.addItem(job['name']+' '+path.parent.name[:8], path)
            if not job.get('finished'):
                self.pending.append(path)

    def choose(self):
        name = W.QFileDialog.getExistingDirectory(self, 'Preset folder', str(self.folder))
        if name and self.discard():
            self.folder = Path(name)
            self.settings.setValue('folder', name)
            self.refresh()
            self.new_empty()

    def new_empty(self):
        self.load({})
        self.path = None
        self.settings.setValue('last', '')

    def new(self):
        if self.discard():
            self.new_empty()

    def browse(self):
        name = W.QFileDialog.getOpenFileName(self, 'Open preset', str(self.folder), 'JSON (*.json)')[0]
        if name:
            self.open(Path(name))

    def open(self, path):
        if self.discard():
            self.load(json.loads(path.read_text('utf-8-sig')))
            self.path = path
            self.settings.setValue('last', str(path))
            self.status.setText(f'Opened {path}')

    def save(self, choose=False):
        data = encode(self.values())
        path = self.path
        if choose or not path:
            name = W.QFileDialog.getSaveFileName(self, 'Save preset', str(self.folder/'preset.json'),
                                                 'JSON (*.json)')[0]
            if not name:
                return
            path = Path(name).with_suffix('.json')
        write(path, data)
        self.path = path
        self.settings.setValue('last', str(path))
        self.dirty = False
        self.refresh()
        self.status.setText(f'Saved {path}')

    def address(self):
        for key, field in [('host', self.host), ('port', self.port)]:
            self.settings.setValue(key, field.text())
        return self.host.text().strip(), int(self.port.text())

    def submit(self, operation, complete):
        """Run network work away from Qt and finish on the next GUI tick."""
        if self.future:
            raise ValueError('Transfer in progress')
        self.complete = complete
        self.future = self.pool.submit(operation)

    def poll(self):
        if self.future and self.future.done():
            future, self.future = self.future, None
            self.guard(lambda: self.complete(future.result()))

    def ping(self):
        address = self.address()
        self.submit(lambda: request(address, 'PING'), lambda _: self.status.setText('Host online'))

    def upload(self):
        """Send the current editor snapshot and persist the scan receipt."""
        address = self.address()
        values = self.values()
        data = encode(values)
        name = self.path.name if self.path else 'preset.json'
        results = self.results

        def done(reply):
            header, _ = reply
            uid = UUID(header['preset_id']).hex
            if header['kind'] != 'single':
                folder = results/uid
                folder.mkdir()
                write(folder/'preset.json', data)
                write(folder/'job.json', encode(dict(address=address, preset_id=uid, name=name)))
                self.refresh()
            self.status.setText(f'Loaded {name} on Host ({uid[:8]})')
        self.submit(lambda: request(address, 'UPLOAD_PRESET', data, filename=name), done)

    def check(self):
        if self.auto.isChecked() and self.pending and not self.future:
            path = self.pending.pop(0)
            self.pending.append(path)
            self.guard(lambda: self.download(path))

    def download(self, path=None):
        """Fetch one job by its persisted ID, including after a disconnect."""
        path = path or self.jobs.currentData()
        if not path:
            raise ValueError('No scan receipt selected')
        job = json.loads(path.read_text('utf8'))

        def done(state):
            status = state['status']
            if status in ('ready', 'failed', 'superseded'):
                job.update(finished=True, **state)
                write(path, encode(job))
                if path in self.pending:
                    self.pending.remove(path)
            if status != 'loaded' or not self.auto.isChecked():
                self.status.setText(f"{job['name']}: {state.get('error') or status}")
        self.submit(lambda: fetch(tuple(job['address']), path.parent, job['preset_id']), done)

    def closeEvent(self, event):
        if self.future and not self.future.done():
            self.status.setText('Finish the current transfer before closing')
            event.ignore()
            return
        self.poll()
        if not self.discard():
            event.ignore()
            return
        self.pool.shutdown(wait=False, cancel_futures=True)
        event.accept()


def main():
    """Launch the standalone client."""
    app = W.QApplication(sys.argv)
    window = Client()
    window.show()
    return app.exec_()


if __name__ == '__main__':
    sys.exit(main())
