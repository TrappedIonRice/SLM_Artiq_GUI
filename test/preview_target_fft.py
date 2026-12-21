"""Preview the Optimize complex target and its inverse FFT before phase-only projection."""
import argparse
from pathlib import Path
import sys

import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Rectangle
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from slm_optimization.config import load_preset
from slm_optimization.interfaces import load_corrections
from slm_optimization.optics import build_problem, propagate_ortho
from slm_optimization.workflow import _retain_phase_circle


def arguments():
    """Use Optimize preset values unless a command-line override is supplied."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preset', default='tem00_11x11', help='Preset name or JSON path')
    parser.add_argument('--array', type=int, nargs=2, metavar=('ROWS', 'COLS'))
    parser.add_argument('--pitch-x', type=float, help='Fraction of FFT width')
    parser.add_argument('--pitch-y', type=float, help='Fraction of FFT height')
    parser.add_argument('--waist', type=float, help='1/e^2 intensity radius in FFT row pixels')
    parser.add_argument('--curvature', type=float, help='Design curvature number')
    parser.add_argument('--hg', type=int, nargs=2, metavar=('M', 'N'))
    parser.add_argument('--angle', type=float, help='Common beam angle in degrees')
    parser.add_argument('--save', type=Path, help='Optional output PNG path')
    parser.add_argument('--no-show', action='store_true', help='Skip interactive display')
    args = parser.parse_args()
    overrides = {k: v for k, v in vars(args).items()
                 if k in ('pitch_x', 'pitch_y', 'curvature') and v is not None}
    if args.array:
        overrides.update(array_shape=args.array, positions=None)
    if args.hg:
        overrides.update(mode='hg', hg_order=args.hg)
    config = load_preset(args.preset, overrides=overrides)
    if args.angle is not None:
        config.angles_deg = [args.angle] * config.spot_count
    if args.waist is not None:
        if not np.isfinite(args.waist) or args.waist <= 0:
            parser.error('--waist must be positive and finite')
        config.waist_scale = args.waist / config.waist_row_px_per_scale
    return config, args


def plot_plane(axes, field, label, aspect):
    """Plot relative amplitude and wrapped phase. Hide phase at negligible amplitude."""
    amplitude = np.abs(field)
    amplitude /= amplitude.max()
    phase = np.ma.masked_where(amplitude < 1e-5, np.angle(field))
    for ax, data, title, cmap, low, high in (
        (axes[0], amplitude, 'Relative amplitude', 'viridis', 0, 1),
        (axes[1], phase, 'Phase (rad)', 'coolwarm', -np.pi, np.pi),
    ):
        ax.set_facecolor('#242433')
        image = ax.imshow(data, aspect=aspect, cmap=cmap, vmin=low, vmax=high,
                          interpolation='nearest')
        ax.set_title(f'{label} | {title}')
        ax.set_xlabel('Column (px)')
        ax.set_ylabel('Row (px)')
        ax.figure.colorbar(image, ax=ax, shrink=0.76, pad=0.02)


def main():
    """Backpropagate the target and mark both hardware and export boundaries."""
    config, args = arguments()
    problem = build_problem(config, corrections=load_corrections(config))
    target = problem.target
    slm = propagate_ortho(target, inverse=True)
    rows, cols = config.shape
    height, width = config.hardware_shape
    y, x = rows // 2 - height // 2, cols // 2 - width // 2
    power = np.abs(slm)**2
    hardware = power[y:y+height, x:x+width]
    circle = _retain_phase_circle(hardware, config)
    total = power.sum()
    radius = config.crop_size // 2
    summary = (f'SLM {width} x {height} px: {hardware.sum()/total:.2%} of inverse FFT power'
               f'     |     Export circle r = {radius} px: {circle.sum()/total:.2%}')
    print(summary)

    fig, axes = plt.subplots(2, 2, figsize=(14, 10), layout='constrained')
    for row in axes:
        row[1].sharex(row[0])
        row[1].sharey(row[0])
    dy, dx = config.pixel_pitch_m
    plot_plane(axes[0], target, 'Image target', cols*dx/(rows*dy))
    plot_plane(axes[1], slm, 'SLM inverse FFT', dy/dx)
    # Zoom the target only. The inverse FFT always uses the entire padded grid.
    yy, xx = np.nonzero(np.abs(target) > np.abs(target).max()*1e-5)
    for coords, limit, setter in ((xx, cols, axes[0, 0].set_xlim),
                                  (yy, rows, axes[0, 0].set_ylim)):
        margin = max(5, int(np.ptp(coords)*0.08))
        setter(max(0, coords.min()-margin)-0.5, min(limit-1, coords.max()+margin)+0.5)
    axes[0, 0].invert_yaxis()
    for ax in axes[1]:
        ax.add_patch(Rectangle((x-0.5, y-0.5), width, height, fill=False,
                               edgecolor='#52ffff', linewidth=1.5, label='Physical SLM'))
        ax.add_patch(Circle((cols//2, rows//2), radius, fill=False, linestyle='--',
                            edgecolor='#ffdc46', linewidth=1.5, label='Export circle'))
    axes[1, 0].legend(loc='upper left', facecolor='#222233', labelcolor='white')
    fig.suptitle(f'{config.spot_count} beams   |   Curvature {config.curvature:g}   |   '
                 f'Waist {config.waist_scale*config.waist_row_px_per_scale:.3f} row px\n{summary}')
    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(args.save, dpi=180)
    if not args.no_show:
        plt.show()


if __name__ == '__main__':
    main()
