`yamnet.onnx` is Google's YAMNet (Apache License 2.0), converted from the
MediaPipe float32 TFLite release by `scripts/convert_yamnet.sh`.

Input: 15,600 float32 samples (0.975 s, 16 kHz mono, -1 to 1).
Output: 521 AudioSet class scores.
