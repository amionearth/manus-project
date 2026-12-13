from __future__ import annotations

from datetime import datetime
from pathlib import Path
import os
import time
from typing import Any

import cv2
import numpy as np
from PIL import Image

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
    from PIL import ImageTk
except ModuleNotFoundError:  # Some minimal Python/Linux builds omit Tcl/Tk.
    tk = None
    messagebox = None
    ttk = None
    ImageTk = None


class CameraWindow:
    """Small desktop camera workflow for capturing, labeling, and testing faces."""

    def __init__(self, identifier: Any, camera_index: int | None = None):
        if tk is None:
            raise RuntimeError("Tkinter is missing. Reinstall Python and include its Tcl/Tk component to use the webcam window.")
        self.identifier = identifier
        settings = identifier.config.get("camera", {})
        self.camera_index = int(settings.get("index", 0) if camera_index is None else camera_index)
        self.preview_interval = max(15, int(settings.get("preview_interval_ms", 33)))
        self.detection_interval = max(50, int(settings.get("detection_interval_ms", 120)))
        self.width = int(settings.get("width", 640))
        self.height = int(settings.get("height", 480))
        self.latest_frame = None
        self.face_boxes: list[tuple[int, int, int, int, float, int | None]] = []
        self._detector = None
        self._detector_size = None
        self._last_detection_at = 0.0
        self._detection_warning_shown = False
        self.photo = None
        self._camera_warning_shown = False
        self.capture = self._open_camera()
        self.capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        self.capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        try:
            self.identifier._load_models()
            self._detector = self.identifier._detector
        except Exception as exc:
            self._detector_error = str(exc)

        self.root = tk.Tk()
        self.root.title("Face Identifier — Camera & Label")
        self.root.geometry("900x760")
        self.root.minsize(700, 620)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._build_widgets()
        self.root.after(0, self._update_preview)

    def _open_camera(self):
        if os.name == "nt":
            camera = cv2.VideoCapture(self.camera_index, cv2.CAP_DSHOW)
            if camera.isOpened():
                return camera
            camera.release()
            camera = cv2.VideoCapture(self.camera_index, cv2.CAP_MSMF)
            if camera.isOpened():
                return camera
            camera.release()
        camera = cv2.VideoCapture(self.camera_index)
        if not camera.isOpened():
            camera.release()
            raise RuntimeError(
                f"Could not open webcam {self.camera_index}. Close other camera apps, check Windows camera permissions, "
                "or try another device with --index."
            )
        return camera

    def _build_widgets(self) -> None:
        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        self.preview = ttk.Label(outer, text="Starting camera…", anchor="center")
        self.preview.grid(row=0, column=0, sticky="nsew")

        form = ttk.LabelFrame(outer, text="Face label", padding=10)
        form.grid(row=1, column=0, sticky="ew", pady=(12, 8))
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="Person name").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=4)
        self.name_var = tk.StringVar()
        self.name_entry = ttk.Entry(form, textvariable=self.name_var)
        self.name_entry.grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(form, text="Relation (optional)").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=4)
        self.relation_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.relation_var).grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Label(form, text="Face index (0-based)").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=4)
        self.face_index_var = tk.StringVar(value="0")
        ttk.Spinbox(form, from_=0, to=20, width=6, textvariable=self.face_index_var).grid(row=2, column=1, sticky="w", pady=4)

        actions = ttk.Frame(outer)
        actions.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        ttk.Button(actions, text="Snap", command=self.snap_photo).pack(side="left", padx=(0, 8))
        ttk.Button(actions, text="Snap + Identify", command=self.snap_and_identify).pack(side="left")

        ttk.Label(outer, text="Activity").grid(row=3, column=0, sticky="w")
        self.activity = tk.Text(outer, height=7, wrap="word", state="disabled")
        self.activity.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        self._log("Live preview is ready. A green box marks each detected face. Type a name and press Snap to save that face with its label.")
        if hasattr(self, "_detector_error"):
            self._log(f"Face boxes are unavailable: {self._detector_error}")

    def _update_face_boxes(self, frame) -> None:
        now = time.monotonic()
        if self._detector is None or (now - self._last_detection_at) * 1000 < self.detection_interval:
            return
        self._last_detection_at = now
        try:
            height, width = frame.shape[:2]
            if self._detector_size != (width, height):
                self._detector.setInputSize((width, height))
                self._detector_size = (width, height)
            _, detections = self._detector.detect(frame)
            boxes = []
            usable_index = 0
            if detections is not None:
                for row in detections:
                    candidate = np.asarray(row, dtype=np.float32).reshape(-1)
                    if candidate.size < 15 or not np.isfinite(candidate[:15]).all():
                        continue
                    if candidate[2] <= 0 or candidate[3] <= 0 or candidate[14] <= 0:
                        continue
                    if not np.any(candidate[4:14] > 0):
                        continue
                    x, y, box_width, box_height = (int(round(float(value))) for value in candidate[:4])
                    quality = self.identifier._quality(frame, candidate)
                    selectable_index = usable_index if quality["usable"] else None
                    if selectable_index is not None:
                        usable_index += 1
                    boxes.append((x, y, box_width, box_height, float(candidate[14]), selectable_index))
            self.face_boxes = boxes
            self._detection_warning_shown = False
        except Exception as exc:
            self.face_boxes = []
            if not self._detection_warning_shown:
                self._log(f"Live face detection failed: {exc}")
                self._detection_warning_shown = True

    def _update_preview(self) -> None:
        if not self.root.winfo_exists():
            return
        ok, frame = self.capture.read()
        if ok and frame is not None:
            self.latest_frame = frame.copy()
            self._update_face_boxes(frame)
            preview_frame = frame.copy()
            try:
                selected_index = int(self.face_index_var.get())
            except (AttributeError, ValueError):
                selected_index = 0
            typed_name = self.name_var.get().strip()
            for x, y, box_width, box_height, score, selectable_index in self.face_boxes:
                color = (45, 220, 65) if selectable_index is not None else (20, 150, 245)
                cv2.rectangle(preview_frame, (x, y), (x + box_width, y + box_height), color, 2)
                if selectable_index is None:
                    label = "Low quality"
                elif typed_name and selectable_index == selected_index:
                    label = typed_name
                else:
                    label = f"Face {selectable_index}"
                cv2.putText(preview_frame, label, (x, max(22, y - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.65, color, 2, cv2.LINE_AA)
            rgb = cv2.cvtColor(preview_frame, cv2.COLOR_BGR2RGB)
            image = Image.fromarray(rgb)
            image.thumbnail((860, 500), Image.Resampling.LANCZOS)
            self.photo = ImageTk.PhotoImage(image)
            self.preview.configure(image=self.photo, text="")
            self._camera_warning_shown = False
        elif not self._camera_warning_shown:
            self.preview.configure(image="", text="No camera frame received. Check the webcam and Windows privacy settings.")
            self._camera_warning_shown = True
        self.root.after(self.preview_interval, self._update_preview)

    def _save_current_frame(self) -> Path:
        if self.latest_frame is None:
            raise RuntimeError("The webcam has not provided a frame yet. Wait a moment and try again.")
        directory = self.identifier.paths["captures"]
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        path = directory / f"capture_{stamp}.jpg"
        if not cv2.imwrite(str(path), self.latest_frame, [cv2.IMWRITE_JPEG_QUALITY, 95]):
            raise OSError(f"Could not save camera image to {path}")
        return path

    def snap_photo(self) -> None:
        try:
            path = self._save_current_frame()
            name = self.name_var.get().strip()
            if not name:
                self._log(f"Snapped photo (not labeled): {path}. Type a person name before Snap to add a gallery label.")
                return
            face_index = int(self.face_index_var.get())
            enrolled = self.identifier.enroll_image(path, name, self.relation_var.get().strip(), face_index=face_index)
            self._log(f"Snapped and labeled {enrolled['name']!r} as {enrolled['person_id']}. Photo: {path}")
        except Exception as exc:
            self._log(f"Snap failed: {exc}")
            messagebox.showerror("Could not snap and label face", str(exc), parent=self.root)

    def snap_and_identify(self) -> None:
        try:
            path = self._save_current_frame()
            result = self.identifier.identify(path)
            if "errors" in result:
                self._log(f"Identify error: {result['errors']}")
                return
            faces = result.get("faces", [])
            if not faces:
                self._log(f"No face detected. Photo: {path}")
                return
            for face in faces:
                status = face.get("status", "unknown")
                label = face.get("display_label") or status.replace("_", " ").title()
                score = face.get("match_score")
                score_text = f" (score {float(score):.3f})" if score is not None else ""
                self._log(f"Identify: {label}{score_text}; quality={face.get('quality', {}).get('usable', False)}")
            self._log(f"Saved test photo: {path}")
        except Exception as exc:
            self._log(f"Identify failed: {exc}")
            messagebox.showerror("Could not identify captured face", str(exc), parent=self.root)

    def _log(self, message: str) -> None:
        if not hasattr(self, "activity"):
            return
        self.activity.configure(state="normal")
        self.activity.insert("end", message + "\n")
        self.activity.see("end")
        self.activity.configure(state="disabled")

    def close(self) -> None:
        if self.capture is not None:
            self.capture.release()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def run_camera_ui(identifier: Any, camera_index: int | None = None) -> int:
    """Launch the desktop camera UI and return when its window closes."""
    CameraWindow(identifier, camera_index).run()
    return 0
