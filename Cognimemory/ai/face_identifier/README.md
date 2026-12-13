# face_identifier

`face_identifier` is a standalone, offline Python module for detecting and recognizing faces in photos and video, storing labeled profiles locally, recording sightings, and returning JSON results. The default pipeline uses YuNet detection and SFace embeddings through OpenCV on CPU; runtime inference does not call a hosted service.

The package targets Python 3.12 on Windows. This project was edited and tested in a Linux sandbox, so Windows installation and physical webcam access could not be exercised here. No original `main.py`, `face_memory.db`, or personal photo set was supplied; the original reported score-1.00 problem cannot be diagnosed without those inputs.

## Windows installation

1. Install 64-bit Python 3.12 and the Windows Python launcher (`py`). Keep Tcl/Tk selected in the Python installer; the webcam window uses Tkinter.
2. Extract the project to a writable folder such as `C:\\face_identifier`.
3. Open PowerShell in that folder and run:

   ```powershell
   Set-ExecutionPolicy -Scope Process Bypass
   .\\setup_windows.ps1
   ```

   Or double-click `setup_windows.bat`. Setup creates `.venv`, installs OpenCV, NumPy, Pillow, YAML and memory-measurement packages, installs the module and test dependencies, downloads the ONNX models, and runs the tests. Internet access is needed for setup and model downloads; after that, recognition runs locally.

4. To activate the environment in a later terminal:

   ```powershell
   .\\.venv\\Scripts\\Activate.ps1
   ```

If PowerShell scripts are blocked, use `setup_windows.bat` or run `powershell -NoProfile -ExecutionPolicy Bypass -File .\\setup_windows.ps1`.

## Webcam: snap and label

Start the desktop webcam window:

```powershell
python -m face_identifier.cli camera
```

The window opens a live preview and draws a green box around each detected face. Type a name in **Person name** and press **Snap**. The photo is saved under `captures\\`, and the selected usable face is added to the local gallery with that name. Leave the name field empty to save only a photo. The text you type also appears above the selected face box. Use **Face index** when more than one usable face is visible. **Snap + Identify** captures a frame and shows a match without adding a profile.

The default camera is device index `0`. Change it in `config.yaml` under `camera.index`, or choose a device when launching:

```powershell
python -m face_identifier.cli camera --index 1
```

If the camera does not open, close apps currently using it, check Windows camera privacy settings, and try a different index. The webcam window uses Windows DirectShow first and Media Foundation as a fallback.

## Command-line quick start

Enroll a face from a photo (one usable face is selected automatically; use `--face-index` when a photo has several):

```powershell
python -m face_identifier.cli enroll .\\photos\\ami.jpg ami --relation "friend"
python -m face_identifier.cli enroll .\\photos\\group.jpg ami --face-index 1
```

Identify a photo without changing the gallery, or process a folder/video and save results:

```powershell
python -m face_identifier.cli identify .\\photos\\today.jpg --output .\\results\\today.json
python -m face_identifier.cli process-folder .\\incoming --output .\\results
python -m face_identifier.cli process-video .\\incoming\\visit.mp4 --output .\\results
```

Manage profiles and saved results:

```powershell
python -m face_identifier.cli list
python -m face_identifier.cli rename p_0123456789 nik --relation "friend"
python -m face_identifier.cli resolve-json .\\results\\today.json --output .\\results\\today_current_names.json
python -m face_identifier.cli merge p_duplicate p_canonical
python -m face_identifier.cli split p_person --embedding-ids 4,7 --name "possible second person"
python -m face_identifier.cli delete p_person
```

Unknown-face clusters can be labeled with `rename`; once labeled, they become normal profiles and can match in future recognition. List a profile's gallery sample IDs with `python -m face_identifier.cli list --embeddings p_person`. `delete` asks for confirmation unless `--yes` is supplied; it removes associated embeddings, sightings, and managed snapshots, but does not erase copies stored elsewhere.

## Matching checks and benchmark

Review similarity ranges and evaluate with a held-out dataset:

```powershell
python -m face_identifier.cli calibrate
python -m face_identifier.cli benchmark --dataset .\\benchmark_data --far 0.001
```

Arrange benchmark photos like this, keeping evaluation photos separate from the enrollment photos:

```text
benchmark_data/
  known/
    ami/
      heldout_01.jpg
      heldout_02.jpg
    nik/
      heldout_01.jpg
  unknown/
    stranger_01/
      sample_01.jpg
```

The benchmark reports usable-face counts, correct and incorrect names, uncertain cases, stranger false names, pair counts, a finite-sample TAR-at-FAR operating point, timing, and sampled peak RSS. Meaningful accuracy results require a user-supplied dataset with held-out photos. Small samples cannot substantiate a 1-in-1000 false-accept rate.

## Existing database migration

Migration reads the source SQLite file in read-only mode and creates a timestamped backup before writing a separate destination database:

```powershell
python -m face_identifier.migrate_legacy --source C:\\old_project\\face_memory.db --target .\\data\\face_memory.db
```

The importer recognizes common profile and embedding column names, maps common unknown-face names, and leaves the source database unchanged. Review imported counts, skipped tables, profile IDs, and vector dimensions. The original schema was not supplied, so complete mapping cannot be guaranteed. The package does not edit or replace your existing `main.py`; keep a separate dated backup and retain the original project until the import has been checked.

## Safeguards and limitations

- Embeddings are checked for finite, nonzero values and L2-normalized before storage or comparison. Matching uses cosine similarity.
- Invalid detector rows and low-quality faces are rejected. Ambiguous matches remain uncertain and are not given a name.
- `identify()` does not store the query photo or enroll its faces. It also excludes gallery vectors sourced from the exact image being identified.
- Unknown identities require multiple similar usable sightings before a cluster is created. Renaming an unknown cluster assigns its label to the profile.
- Gallery updates during `process_image` happen only after a confident match and only when the vector adds diversity. `identify()` never auto-enrolls.
- Pose screening uses detector landmarks as a heuristic. Small/distant faces, side views, glasses, dim light, blur, and similar-looking people have not been tested on your images.
- Video processing samples frames and uses bounding-box overlap for basic track smoothing; it is not a modern multi-object tracker.
- The database is not encrypted. Keep it and the image folders on an encrypted Windows volume if encryption at rest is needed. `privacy.store_snapshots: false` disables stored face crops but does not delete source photos or camera captures.
- The initial cosine threshold (`0.55`) is a starting point, not a calibrated guarantee. Use representative held-out photos and review the benchmark output before relying on it.

## Tests and verification

In the Linux sandbox, Python 3.12 and OpenCV 4.10 ran the project test suite. The YuNet/SFace model-loading smoke checks passed. Those checks confirm model loading and inference wiring only; no real-person accuracy benchmark was run. The Windows installer and physical webcam cannot be verified in this Linux environment.

Run tests from the project folder with:

```powershell
python -m pytest
```
