# Baseline model files

The setup helper downloads these exact files from the OpenCV Zoo repository. Expected byte sizes and SHA-256 digests are checked to reject Git LFS pointer files, corrupt transfers, or changed upstream payloads.

| File | Size | SHA-256 | Official source | File terms noted by OpenCV Zoo |
|---|---:|---|---|---|
| `face_detection_yunet_2023mar.onnx` | 232,589 bytes | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` | https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet | The model directory README says all files in that directory are MIT licensed; review upstream training provenance for redistribution. |
| `face_recognition_sface_2021dec.onnx` | 38,696,353 bytes | `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79` | https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface | The model directory README says all files in that directory are Apache-2.0 licensed. |

See `../THIRD_PARTY_NOTICES.md` and `../reports/model_survey.md` for detailed license and performance context. Inference uses local model files and does not need a network connection.
