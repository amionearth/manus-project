from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import sys
import urllib.request

# Pinned fixed-shape YuNet model is the tested baseline for OpenCV 4.10 DNN.
# The files are served from the official OpenCV Zoo GitHub repository.
MODELS = {
    "yunet": (
        "face_detection_yunet_2023mar.onnx",
        "https://github.com/opencv/opencv_zoo/raw/refs/heads/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        232589,
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "sface": (
        "face_recognition_sface_2021dec.onnx",
        "https://github.com/opencv/opencv_zoo/raw/refs/heads/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        38696353,
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download_one(url: str, destination: Path, expected_size: int, expected_sha256: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and destination.stat().st_size == expected_size:
        if _sha256(destination) == expected_sha256:
            print(f"Already present and verified: {destination.name} ({expected_size} bytes)")
            return
    temporary = destination.with_suffix(destination.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "face_identifier/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=90) as response, temporary.open("wb") as output:
            total = 0
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                output.write(block)
                total += len(block)
        if total != expected_size:
            raise ValueError(f"Unexpected model size for {destination.name}: got {total}, expected {expected_size}. The download may be a Git LFS pointer or an upstream change.")
        if _sha256(temporary) != expected_sha256:
            raise ValueError(f"SHA-256 mismatch for {destination.name}; refusing to install the model file.")
        temporary.replace(destination)
        print(f"Downloaded: {destination.name} ({total} bytes)")
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download the official local YuNet and SFace ONNX files")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    from .config import load_config, resolve_path
    config, root = load_config(args.config)
    paths = config.get("paths", {})
    specs = [("yunet", resolve_path(root, paths["yunet_model"])), ("sface", resolve_path(root, paths["sface_model"]))]
    try:
        for key, target in specs:
            filename, url, expected_size, expected_sha256 = MODELS[key]
            if args.force:
                target.unlink(missing_ok=True)
            download_one(url, target, expected_size, expected_sha256)
    except Exception as exc:
        print(f"Model download failed: {exc}", file=sys.stderr)
        return 1
    print("Model files are local. Inference does not need an internet connection.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
