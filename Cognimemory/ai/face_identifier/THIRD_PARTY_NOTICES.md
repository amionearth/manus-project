# Third-party notices

The release archive bundles the ONNX files listed in `models/README.md`. The Windows setup helper also checks for the expected files and downloads them from OpenCV Zoo if they are missing.

## YuNet

- Model: `face_detection_yunet_2023mar.onnx`
- Source: [OpenCV Zoo YuNet model card](https://github.com/opencv/opencv_zoo/blob/main/models/face_detection_yunet/README.md)
- The model-directory README states that all files in that directory are MIT licensed. The upstream training repository has a separate BSD-3-Clause code license. Retain the model directory notice and review provenance terms before commercial redistribution.

## SFace

- Model: `face_recognition_sface_2021dec.onnx`
- Source: [OpenCV Zoo SFace model card](https://github.com/opencv/opencv_zoo/blob/main/models/face_recognition_sface/README.md)
- OpenCV Zoo states that all files in the SFace directory, including its distributed ONNX files, are Apache-2.0 licensed. Retain its notices when redistributing.

The bundled project code is under the MIT License in `LICENSE`. Runtime dependency licenses remain with their respective projects. This notice is a provenance summary, not legal advice.
