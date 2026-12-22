"""Shared portable preset rules. No hardware, Torch or camera imports."""
from copy import deepcopy
import json
import math

from slm_optimization.config import RunConfig, validate_config, without_retired_fields
from slm_optimization.result_paths import validate_task_name

KINDS = ('single', 'position', 'amplitude')
DEFAULTS = {
    'position': dict(start=[0, 0], count=[3, 1], step=[1.2, 1.2]),
    'amplitude': dict(start=1., count=3, step=-.1, beam_id=0),
}
ARRAY = ('array_shape', 'pitch', 'pitch_x', 'pitch_y', 'positions')
EXPORT = ('phase_offsets_deg', 'display_offset_deg', 'evaluation_target')
VECTORS = ('spot_phase', 'spot_amplitude', 'beam_width')


def scan_values(scan):
    """Translate serialized scan settings to build_scan_points keywords."""
    kind = scan['kind']
    if kind not in DEFAULTS or scan.keys() - {'kind', 'task_name', *DEFAULTS[kind]}:
        raise ValueError('Unknown scan type or field')
    validate_task_name(scan['task_name'])
    values = {key: scan[key] for key in DEFAULTS[kind]}
    counts = values['count'] if kind == 'position' else [values['count']]
    if (len(counts) != (2 if kind == 'position' else 1)
            or any(type(n) is not int or n < 1 for n in counts) or math.prod(counts) > 4096):
        raise ValueError('Expected 1 to 4096 scan points')
    if kind == 'position':
        start, step = values['start'], values['step']
        if len(start) != 2 or len(step) != 2:
            raise ValueError('Provide start [row,col] and step [x,y]')
        for n, delta, origin in zip(counts, step, reversed(start)):
            if (n > 1 and not delta) or not all(-.5 <= v < .5 for v in (origin, origin+(n-1)*delta/100)):
                raise ValueError('Check position range and step')
    elif min(values['start'], values['start']+(counts[0]-1)*values['step']) < 0:
        raise ValueError('Negative amplitude')
    return values


def portable(raw):
    """Drop host paths and fields overridden by a scan before validation."""
    data = without_retired_fields(deepcopy(raw))
    for key in ('output_root', 'preset_dir'):
        data.pop(key, None)
    scan = data.get('gui', {}).get('scan')
    if scan is not None:
        scan_values(scan)
        for key in EXPORT:
            data.pop(key, None)
        if scan['kind'] == 'position':
            for key in ARRAY:
                data.pop(key, None)
            for key in VECTORS:
                data.get('corrections', {}).pop(key, None)
            if data.get('angles_deg') is not None and len(data['angles_deg']) != 1:
                raise ValueError('Position scan requires exactly one probe angle')
    json.dumps(data, allow_nan=False)
    return data


def expand(raw):
    """Supply fixed scan geometry for both validation and GUI import."""
    data = portable(raw)
    gui = data.pop('gui', {})
    scan = gui.get('scan')
    if scan:
        data.update(phase_offsets_deg=[0.], display_offset_deg=0.)
        if scan['kind'] == 'position':
            data.update(array_shape=[1, 1], positions=[scan['start']])
    cfg = RunConfig(**data)
    validate_config(cfg)
    validate_task_name(cfg.name)
    if not 1 <= cfg.spot_count <= 65536 or math.prod(cfg.shape) > 33554432:
        raise ValueError('Unsupported remote grid or beam count')
    if cfg.lobes_per_beam*cfg.spot_count > 65536 or max(cfg.mode_orders) > 64:
        raise ValueError('Unsupported mode order or number of lobes')
    if cfg.angles_deg is not None and len(cfg.angles_deg) != cfg.spot_count:
        raise ValueError('Expected one angle per beam')
    if scan and scan['kind'] == 'amplitude':
        idx = scan['beam_id']
        if type(idx) is not int or not 0 <= idx < cfg.spot_count:
            raise ValueError('Invalid beam ID')
    if scan:
        n = scan['count']
        steps = math.prod(n) if isinstance(n, (tuple, list)) else n
        if steps*cfg.spot_count*cfg.lobes_per_beam > 2_000_000:
            raise ValueError('Scan is too large for remote preview')
    return dict(data, gui=gui)
