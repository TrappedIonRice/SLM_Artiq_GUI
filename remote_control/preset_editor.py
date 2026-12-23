"""Shared portable preset rules. No hardware, Torch or camera imports."""
from copy import deepcopy
import json
import math

from slm_optimization.config import RunConfig, validate_config, without_retired_fields
from slm_optimization.result_paths import validate_task_name

KINDS = ('single', 'position', 'amplitude')
DEFAULTS = {
    'position': dict(dimension='1D', start=[0, 0], end=[0, .024], count=3),
    'amplitude': dict(start=1., count=3, step=-.1, beam_id=0),
}
ARRAY = ('array_shape', 'pitch', 'pitch_x', 'pitch_y', 'positions')
EXPORT = ('phase_offsets_deg', 'display_offset_deg', 'evaluation_target')


def scan_values(scan):
    """Translate serialized scan settings to build_scan_points keywords."""
    kind = scan['kind']
    if kind not in DEFAULTS:
        raise ValueError('Unknown scan type')
    validate_task_name(scan['task_name'])
    values = {key: value for key, value in scan.items() if key not in ('kind', 'task_name')}
    if kind == 'position':
        if set(values) == {'start', 'count', 'step'}:
            # Older presets stored [Nx, Ny] and percentage increments.
            nx, ny = values['count']
            dx, dy = values['step']
            y, x = values['start']
            values = dict(dimension='2D', start=[y, x],
                          end=[y+(ny-1)*dy/100, x+(nx-1)*dx/100], count=[ny, nx])
        if set(values) != set(DEFAULTS[kind]) or values['dimension'] not in ('1D', '2D'):
            raise ValueError('Provide dimension (1D or 2D), start, end, and count')
        counts = [values['count']] if values['dimension'] == '1D' else values['count']
        for endpoint in (values['start'], values['end']):
            if len(endpoint) != 2 or not all(-.5 <= v < .5 for v in endpoint):
                raise ValueError('Start and end must be normalized [row, col] offsets in [-0.5, 0.5)')
        if len(counts) != (1 if values['dimension'] == '1D' else 2):
            raise ValueError('2D count must contain [rows, cols]')
    else:
        if set(values) != set(DEFAULTS[kind]):
            raise ValueError('Unknown amplitude scan field')
        counts = [values['count']]
    if any(type(n) is not int or n < 1 for n in counts) or math.prod(counts) > 4096:
        raise ValueError('Expected 1 to 4096 scan points')
    if kind == 'amplitude' and min(values['start'], values['start']+(counts[0]-1)*values['step']) < 0:
        raise ValueError('Negative amplitude')
    return values


def portable(raw):
    """Drop host paths and fields overridden by a scan before validation."""
    data = without_retired_fields(deepcopy(raw))
    for key in ('output_root', 'preset_dir'):
        data.pop(key, None)
    scan = data.get('gui', {}).get('scan')
    if scan is not None:
        if scan['kind'] == 'position' and 'step' in scan:
            # Legacy position presets with no geometry represented one probe.
            data.setdefault('array_shape', [1, 1])
        data['gui']['scan'] = dict(kind=scan['kind'], task_name=scan['task_name'], **scan_values(scan))
        for key in EXPORT:
            data.pop(key, None)
    json.dumps(data, allow_nan=False)
    return data


def expand(raw):
    """Supply fixed scan geometry for both validation and GUI import."""
    data = portable(raw)
    gui = data.pop('gui', {})
    scan = gui.get('scan')
    if scan:
        data.update(phase_offsets_deg=[0.], display_offset_deg=0.)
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
