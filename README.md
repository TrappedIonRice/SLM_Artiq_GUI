# SLM Pytorch Clean

SLM phase optimization and a desktop GUI for simulation, measurement, and calibration. The GUI can start without laboratory hardware and includes simulated devices. Real FLIR camera and SLM operation require the corresponding drivers and hardware.

## Install on Windows

Use 64-bit Python 3.11 on Windows. From this directory in PowerShell:

```powershell
py -3.11 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --extra-index-url https://download.pytorch.org/whl/cu130 -e ".[gui,hardware-display]"
```

The package pins PyTorch 2.12.0 with CUDA 13.0 (`torch==2.12.0+cu130`). NumPy is kept below 2 for the Spinnaker/PySpin camera integration, and OpenCV is kept below 4.12 so that it can use NumPy 1.26. `requirements.txt` lists the same runtime dependencies if a plain requirements file is preferred; use the same `--extra-index-url` option when installing it. The PyTorch wheel supplies its CUDA runtime; a separate CUDA Toolkit is only needed for code that builds against CUDA. Check the installed build and GPU access with:

```powershell
& .\.venv\Scripts\python.exe -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available())"
```

For a real FLIR camera, install the Spinnaker 3.2 SDK and the separately supplied `spinnaker_python-3.2.0.57-cp311-cp311-win_amd64.zip`. This ZIP is an archive, not a pip wheel: extract it, then install the matching `cp311` wheel found inside it into this environment. For example, after placing the ZIP in this directory:

```powershell
Expand-Archive .\spinnaker_python-3.2.0.57-cp311-cp311-win_amd64.zip -DestinationPath .\PySpin
$pyspinWheel = Get-ChildItem .\PySpin -Recurse -Filter 'spinnaker_python-3.2.0.57-cp311-cp311-win_amd64.whl' | Select-Object -First 1
if ($null -eq $pyspinWheel) { throw 'Matching PySpin wheel not found in the extracted archive' }
& .\.venv\Scripts\python.exe -m pip install $pyspinWheel.FullName
```

PySpin is not supplied by this repository, and the archive contents have not been verified here. For a real SLM, select its display in **Device Settings**. A 1024×1272 optimization frame is padded with eight zero columns on the right when sent to a 1024×1280 display; saved phase files remain 1024×1272. Other display sizes must match the optimization task's hardware shape. Device Settings uses OpenCV for DVI display. When USB is available, the GUI can check and switch controller mode before opening the DVI display.

## Start

```powershell
& .\.venv\Scripts\python.exe -m GUI.launch_gui --simulate
& .\.venv\Scripts\python.exe -m GUI.launch_gui
```

The first command uses simulated camera and SLM devices. The second starts with real devices disconnected. Connect them through **Device Settings** after selecting the correct display and camera. To check that the GUI starts without opening a visible window, run `& .\.venv\Scripts\python.exe -m GUI.launch_gui --smoke-test`.

Optimization also has a command-line entry point:

```powershell
& .\.venv\Scripts\python.exe test/test_SLM_optimize.py --preset tem00_11x11 --steps 3 --repeats 1 --device cpu --task-name smoke
```

The short run only checks execution; it is not a converged optical result. Use `--preset` with one of the JSON names in `presets/` or a full path to a custom preset. The installed commands are `slm-gui` and `slm-optimize`.

## Files and workflow

- `slm_optimization/`: target construction, phase optimization, and export.
- `data_processing/`: phase extraction, beam fitting, metrics, and calibration calculations.
- `hardware_control/`: FLIR/PySpin, SLM display, and simulated devices.
- `GUI/`: desktop application and experimental workflows.
- `usb_scan/`: USB image preload and TCP software-trigger control; vendor DLLs are in `usb_scan/DLL/`.
- `presets/`: example optimization settings.

Optimization results are saved under `results/optimization/` by default. Load a saved optimization folder in **Measurement**; camera data and reports remain attached to that run. Calibration and parameter scans save into separate subfolders under `results/`. Generated results are excluded from Git by `.gitignore`.

The simulated devices verify software flow only. Confirm SLM screen mapping, camera ROI, exposure, phase LUT, and reference-light switching on the actual optical setup before using measurement values for feedback.

## GUI pages

| Page | How to use it |
| --- | --- |
| **Simulation** | Generate an analytic pattern or browse for a saved phase or encoded frame. Use **Propagate** to inspect the reconstructed field, **Save phase** to export the pattern, or **Display on SLM** to send it to a connected device. |
| **Optimize** | Load or import a preset, review the target and optimizer settings, and use **Preview Target** before **Optimize**. Use **Start Scan…** to generate a sequence of optimized patterns. |
| **Measurement** | Browse for an optimization run. Set acquisition options, then use **Intensity (Block ref.)** or **Extracting Phase** as appropriate for the optical setup. Use **Analyze** and **Save Report…** to evaluate or archive the measurement. **Play Scan…** loads generated parameter scans for playback and capture. **Export Scan BMPs** prepares frames for USB Scan. |
| **Calibration** | Select **SLM block** or **Reference beam** and set the geometry and acquisition timing. Use **Preview Scan**, then **Run Block Scan** or **Run Reference Scan**. These generate and display each phase step in sequence and save one camera BMP per phase step. Use **Analyze Scan** to calculate the calibration and **Inspect Point…** to view a captured triplet. |
| **USB Scan** | Connect USB, preload encoded BMPs, then display them manually or arm TCP triggers. See [USB Scan](#usb-scan). |

**Device Settings** also contains the TCP Preset Receiver. Start the receiver there and close the dialog before uploading from the standalone Client. An accepted upload populates **Optimize**. Start the optimization or scan manually on the Host. See the [Preset Client guide](remote_control/README.md).

## Optimize parameters

| Main control | Meaning |
| --- | --- |
| **Task name**, **Results folder** | Name and parent directory of the single optimization run. The scan dialog has its own task name, and generated scans use the scan results directory. |
| **Minimal output** | Save the files needed to reload the run and use it in Measurement. Clear it to retain additional diagnostics. |
| **Max steps** | Number of Adam updates for a normal run. Position Scan uses this budget once at zero offset. Amplitude Scan uses it once per point. |
| **Mode**, **HG orders** | Select TEM00, TEM01, or HG for every target beam. The local-axis order pair `[m, n]` is used for HG. |
| **Array [rows, cols]** | Shape of the regular array. Regular beam IDs run left to right, then top to bottom, starting at zero. |
| **Pitch X**, **Pitch Y** | Center spacing as a fraction of the full FFT column or row count, respectively. For example, `0.012` means 1.2% of that axis. |
| **Cust. centers** | Explicit centers in normalized `[[row, col], …]` order relative to the FFT center. Each component is in `[-0.5, 0.5)`. `null` selects the regular array. |
| **Angles** | One angle in degrees per beam, in beam order. `null` uses 90° under the existing image-coordinate convention. |
| **Target waist (FFT row px)** | TEM00-equivalent 1/e² intensity radius in FFT row pixels, before any per-beam width correction. The GUI converts this value to the dimensionless `waist_scale` stored in the preset. It is distinct from the incident SLM-plane width `input_width`. |
| **Design curvature** | Coefficient of the quadratic target phase. **Load Curvature…** fills this field from a calibration JSON. |
| **Amplitude factors**, **Phase offsets (rad)** | One field-amplitude multiplier and one phase offset per beam. A blank amplitude list uses unit factors and a blank phase list uses zero offsets. A field factor of `0.5` gives one quarter of the corresponding intensity before normalization. |

### Advanced Settings

| Fields | Meaning |
| --- | --- |
| `name`, `description`, `repeats` | Preset metadata and repeat count for batch callers. The GUI **Optimize** button submits one run using the visible **Task name**. |
| `hardware_shape`, `pad_factor` | SLM raster in rows and columns and the FFT grid multiplier. |
| `pixel_pitch_m`, `wavelength_m`, `focal_length_m`, `output_spacing_m` | Physical sampling and propagation settings. Values with the `_m` suffix use meters. |
| `input_width`, `waist_reference_rows`, `waist_reference_beam` | Incident amplitude width and the reference constants used to convert target waist. |
| `mask_radii`, `mask_edge`, `box_half_fraction`, `patch_threshold` | Efficiency, ion, smooth and small mask radii in short-axis FFT pixels, smooth mask transition width, box half-width as a fraction of each axis, and local phase selection threshold relative to each lobe's sampled intensity. |
| `seed`, `seed_strategy`, `seed_curve` | Random seed, initial phase recipe and curvature-noise scale. |
| `learning_rate`, `device`, `dtype`, `record_every` | Adam step size, compute device, floating-point type and loss logging interval. |
| `target_overlap`, `stage2_*_weight` | Use overlap alone above the threshold. At or below it, use the weighted overlap, local phase, sampled amplitude and sampled phase terms. The threshold controls loss composition throughout the run. |
| `crop_size`, `steering_deg`, `phase_offsets_deg`, `display_offset_deg`, `lut_levels` | Export aperture size, steering tilt in row/column order, global offsets of output variants, selected display variant, and grayscale scale used for linear encoding when a LUT is absent. |
| `corrections`, **Zernike** | Preset correction sources with units and optional Zernike terms `[n, m, radians]` for the export phase. Relative correction paths resolve from the preset directory. |

### Which values take precedence

1. **Load preset**, **Import preset…**, or an accepted TCP upload replaces the Optimize baseline and populates the controls. Review edits before loading another preset. TCP uploads preserve the Host results directory.
2. At **Preview Target**, **Optimize**, or when opening **Start Scan…**, the visible target controls overlay the baseline. **Advanced Settings… → OK** updates the baseline fields and Zernike terms. **Load Curvature…** writes to the visible curvature field, which can then be edited manually.
3. An explicit **Cust. centers** list **determines the real beam count, order and positions**. Array shape and pitch determine the layout when centers are `null`. When this list is given, the `Array` and `pitch_x`/`pitch_y` will be **overrided**. In preset JSON, `pitch_x` and `pitch_y` each override the scalar `pitch` on their axis when supplied. The Host displays the resolved X and Y values. Angle and per-beam lists follow the active beam count and order.
4. The visible amplitude and phase lists override preset spot amplitude and spot phase sources. Import populates the lists from those sources. Clearing a list restores the corresponding default. A loaded measurement SLM correction is applied during capture, while the Optimize export uses its configured Zernike terms. An optional saved evaluation target provides the fixed comparison baseline for a single run.

### Parameter scans

Open **Start Scan…**, set the scan parameters, click **Preview** to validate and freeze the point sequence, then click **Generate**. Editing scan inputs invalidates the preview. A scan preset adds `gui.scan` to the base optimization settings. Importing one pre-fills the dialog. Older position presets with `count: [Nx, Ny]` and percentage `step: [X, Y]` convert to 2D endpoints. Legacy presets without an array shape keep their single probe.

| Scan type | How it uses and overrides Optimize |
| --- | --- |
| **Position** | Uses the entire layout in **Preview Target** at offset `[0, 0]`, including custom centers, mode and per-beam settings. Optimizes this reference once, then adds an SLM phase slope for each requested offset. **1D** takes Start, End and a point count and samples the straight line. **2D** takes Start, End and `[rows, cols]` and samples the axis-aligned grid, columns first. Both endpoints use normalized `[row, col]` offsets, so `0.012` is 1.2% of that FFT axis. Endpoints are included on axes with more than one sample. |
| **Amplitude** | Uses the current array or custom centers. The selected zero-based **Beam ID** gets the absolute field factor `start + step_index × increment` at each step. All other beams retain their starting amplitudes. |

The Position Scan reference is saved in `position_reference/`. Each point keeps the usual phase, config and metrics paths. Position Scan uses the translated reference complex field, including its target-plane phase, to evaluate each generated frame. Export still applies the configured steering, SLM correction and circular phase aperture. Each scan step uses one 0° export variant and clears the single-run evaluation target. The original Optimize geometry stays in the editor. Generated scans can be reopened in **Measurement → Play Scan…**. For scans associated with a TCP upload, the Client can download `results.csv` and `input_factors.csv`. The input factors are compensation estimates from reconstructed peak ratios.

## USB Scan

The **USB Scan** tab preloads encoded grayscale BMPs in filename order into the
controller's memory, then selects them manually or through TCP commands from the
ARTIQ host. Use zero-padded filenames such as `001.bmp`, `002.bmp`.

The default vendor DLL directory is `usb_scan/DLL/`, included in the package.
USB control requires 64-bit Windows, the vendor USB driver/runtime, and a USB
connection to the SLM controller. No additional Python dependency is needed.
Stop and disconnect USB Scan before reconnecting the DVI display backend.

For host triggers, upload the sequence, choose **Host trigger (TCP)** and click
**Arm triggers**. The host connects to the SLM computer's IP and configured port
(default 5555), then sends `NEXT\n` or `SELECT <index>\n` over a persistent TCP
connection. An acknowledgment confirms the SDK call completed; optical settling
still takes additional time. See [usb_scan/README.md](usb_scan/README.md) for the
host-side Python example and complete usage instructions.
