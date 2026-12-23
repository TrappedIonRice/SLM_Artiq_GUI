# SLM Preset Manager

Run commands from the project root. On the Host use the full experiment environment.

    python -m GUI.launch_gui

Open Device Settings → TCP Preset Receiver. Enter the Host interface IPv4, TCP port
(default 5556), allowed Client IPv4 and a writable directory. Start TCP and close
Device Settings. An open modal dialog or a running task rejects a new upload as BUSY.
Settings are remembered, listening is opt-in on each launch. The top bar displays
the receiver state. USB triggers on port 5555 are independent.

Both addresses default to 127.0.0.1 for local use. For two computers set each
address explicitly. Allow only the Client IP through the Host firewall. This is
an unencrypted, IP-filtered protocol without login. Use a trusted isolated LAN
or a protected tunnel and do not expose the receiver to the Internet.

## Client

    python -m remote_control.client

For a lightweight separate client use Python 3.11 with PyQt5 and copy remote_control/
and slm_optimization/{__init__.py,config.py,result_paths.py} preserving the directory
layout. No CUDA, camera SDK or SLM DLL is required. The client reads local JSON files.
Choose a folder, double-click an existing file or use New. Set Host and port, test
the connection, edit, validate, save and upload. Upload sends current editor values.
Arrays, corrections and advanced settings use JSON. A blank optional value is written
as null. Example correction for two beams:

    {"spot_amplitude":{"unit":"factor","values":[1.0,0.8]}}

The Host keeps its output folder. External correction paths must be relative to
the Host receiver folder's corrections/ subdirectory. Copy those files separately.
Disabled entries are ignored. No external correction data travels in the protocol.

## Running an experiment

An accepted upload selects Optimize. Review the fields before pressing Optimize
or Start Scan → Preview → Generate. No remote command starts a task or drives hardware.
The Host scan dialog can also import/export scan JSON. Position Scan translates the complete Optimize layout from zero offset, with one
reference optimization. Start and end are normalized [row, col] offsets.
Use dimension 1D with an integer count for a straight line, or 2D with [rows, cols]
for an axis-aligned grid with columns advancing first.
Amplitude scan uses zero-based beam IDs and field factors. Remote presets are
bounded to 4096 steps, 65536 lobes, 2 million step-lobe pairs and 32 Mi FFT pixels.
The transfer limit is 8 MiB per payload. Full correction and scan validation occurs
on the Host.

Each upload gets a unique preset ID. Replacing a pending upload supersedes it.
The next generated scan consumes the receipt. To associate a second scan upload
the preset again. Host edits before generation affect the actual result. The Client
stores the submitted snapshot, while the Host scan.json records actual inputs.
The Client checks pending receipts every two seconds, rotating among jobs.
Results are under local_presets/results/<preset_id>/<scan_id>/ by default.
Keep the same Host address and receiver directory when reconnecting.
Select an existing job and Download results to retrieve its files again.

* results.csv contains the original per-step metrics.
* input_factors.csv contains relative input intensity and its square root for
  field amplitude. These estimates use the original peak ratios, not integrated
  power efficiency. Missing estimates remain blank. Amplitude scans need an
  unscanned reference beam.

The protocol uses a big-endian unsigned 32-bit header length, UTF-8 JSON header
(version 1, byte size), then the payload. Commands are PING, UPLOAD_PRESET,
GET_STATUS and GET_SCAN_RESULTS. One request and reply per connection.

## Offline verification

    python -m pytest test/test_remote_control.py test/test_usb_scan.py -q

The offline Qt test uses loopback TCP, temporary settings and CPU optimization.
