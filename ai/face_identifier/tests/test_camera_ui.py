import numpy as np

from face_identifier.camera_ui import CameraWindow


class StubDetector:
    def __init__(self):
        self.input_size = None

    def setInputSize(self, size):
        self.input_size = size

    def detect(self, frame):
        detections = np.array(
            [
                [10.2, 11.4, 30.2, 40.1, 15, 15, 25, 15, 20, 25, 16, 35, 24, 35, 0.98],
                [55, 20, 25, 25, 60, 25, 70, 25, 65, 30, 61, 38, 69, 38, 0.0],
            ],
            dtype=np.float32,
        )
        return 1, detections


class StubIdentifier:
    @staticmethod
    def _quality(frame, face):
        return {"usable": True}


def test_live_face_detection_produces_preview_boxes_in_order():
    window = CameraWindow.__new__(CameraWindow)
    detector = StubDetector()
    window.identifier = StubIdentifier()
    window._detector = detector
    window._detector_size = None
    window._last_detection_at = 0.0
    window.detection_interval = 50
    window.face_boxes = []
    window._detection_warning_shown = False
    window._log = lambda message: None

    window._update_face_boxes(np.zeros((80, 100, 3), dtype=np.uint8))

    assert detector.input_size == (100, 80)
    assert window.face_boxes[0][:4] == (10, 11, 30, 40)
    np.testing.assert_allclose(window.face_boxes[0][4], 0.98, atol=1e-6)
    assert window.face_boxes[0][5] == 0
    assert len(window.face_boxes) == 1
