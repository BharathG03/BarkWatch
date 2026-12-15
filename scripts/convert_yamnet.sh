#!/bin/sh
# Rebuild src/barkwatch/assets/yamnet.onnx. Only needed to update the model.
# Uses a throwaway environment because TensorFlow is not a runtime dependency.
set -eu
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -sSfL -o "$work/yamnet.tflite" \
  https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite
echo "4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf  $work/yamnet.tflite" | shasum -a 256 -c -
python3 -m venv "$work/venv"
"$work/venv/bin/pip" install -q tensorflow tf2onnx onnx
"$work/venv/bin/python" -m tf2onnx.convert --tflite "$work/yamnet.tflite" \
  --output src/barkwatch/assets/yamnet.onnx --opset 17
