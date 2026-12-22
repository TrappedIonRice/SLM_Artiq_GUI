import json
from threading import Event

import numpy as np
import pytest

from GUI.calibration_workflow import (analyze_calibration, block_grid, capture_calibration,
                                      captured_means, load_calibration_image, prepare_calibration)
from GUI.experiment_workflow import CaptureSettings, ExperimentWorkflow, TaskContext
from hardware_control.fake_devices import FakeCamController, FakeSLMController
from slm_optimization.config import RunConfig


@pytest.mark.parametrize('dtype', [np.uint8, np.uint16])
def test_streamed_block_scan(tmp_path, dtype):
    config = RunConfig(hardware_shape=(16, 20), crop_size=12)
    grid = block_grid(config.hardware_shape, (12, 16), (2, 2), (4, 4))
    offset = 0 if dtype == np.uint8 else 1000
    replay = [np.full((8, 10), offset+value, dtype) for value in (140, 115, 85)]
    camera = FakeCamController(replay * len(grid["points"]))
    slm = FakeSLMController(config.hardware_shape)
    camera.initialize()
    slm.initialize()
    workflow = ExperimentWorkflow(camera, slm)
    task = TaskContext(Event())
    root = prepare_calibration(workflow, config, grid, CaptureSettings(4, 0, 0),
                               {'roi': [0, 8, 0, 10]}, task=task, runs=tmp_path)
    archive = root/'calibration.json'
    metadata = json.loads(archive.read_text(encoding='utf8'))
    metadata['inputs']['config'].update(first_round=False, target_loss=1e6, patience=1)
    archive.write_text(json.dumps(metadata), encoding='utf8')
    assert not list((root/'slm_phase').iterdir())
    capture_calibration(workflow, root, task=task)
    assert len(slm.frames) == 9
    assert len(list(root.rglob('*.bmp'))) == 9
    assert not list(root.rglob('*.npy'))
    means = captured_means(root)
    for index, point in enumerate(grid['points'], 1):
        row, col = point['cell']
        for angle, expected in zip((0, 120, 240), replay):
            path = means[f'Point {index} / {angle}°']
            assert path.name == f'row_{row:02d}_col_{col:02d}_phase_{angle:03d}.bmp'
            np.testing.assert_array_equal(load_calibration_image(path), expected)
    analyze_calibration(root, task=task)
    assert (root/'slm_phase_correction.npy').is_file()


def test_streamed_reference_scan(tmp_path):
    from GUI.calibration_workflow import reference_grid

    config = RunConfig(hardware_shape=(32, 40), crop_size=24, device='cpu', max_steps=1)
    grid = reference_grid(config.shape, (12, 8), 4)
    prior = tmp_path/'prior.npy'
    np.save(prior, np.zeros(config.hardware_shape))
    replay = [np.full((8, 10), value, np.uint8) for value in (140, 115, 85)]
    camera = FakeCamController(replay * len(grid['points']))
    slm = FakeSLMController(config.hardware_shape)
    camera.initialize()
    slm.initialize()
    workflow = ExperimentWorkflow(camera, slm)
    task = TaskContext(Event())
    root = prepare_calibration(workflow, config, grid, CaptureSettings(3, 0, 0),
                               {'slm_calibration': str(prior), 'external_reference': True},
                               task=task, runs=tmp_path)
    assert not slm.frames
    capture_calibration(workflow, root, task=task)
    assert len(slm.frames) == len(list(root.rglob('*.bmp'))) == len(grid['points'])*3
    assert not list(root.rglob('*.npy'))
    for path in captured_means(root).values():
        assert path.name.startswith('row_0')
        assert load_calibration_image(path).dtype == np.uint8
