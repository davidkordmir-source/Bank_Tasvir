# Offline display models

Unmodified FSRCNN x2 and x4 TensorFlow inference graphs from
[Saafke/FSRCNN_Tensorflow, commit 6a4812c](https://github.com/Saafke/FSRCNN_Tensorflow/tree/6a4812c4ef1c4f5947d79beafa32a05a6eb4a94d/models).
The upstream repository distributes the pretrained graphs under the accompanying
[Apache License, Version 2.0](LICENSE). No upstream NOTICE file was present.
Redistributed offline with attribution. There is no model download at runtime.

| File | SHA-256 |
| --- | --- |
| FSRCNN_x2.pb | 366b33f0084c7b3f2bf6724f0a2c77bca94fcec9d7b6d72389d330073b380d5c |
| FSRCNN_x4.pb | 5c68d18db561aed8ead4ffedf1b897ea615baaf60ebf6c35f8e641f8fa4a21bf |

The implementation is a sub-pixel variant of FSRCNN. See Dong, Loy and Tang,
*Accelerating the Super-Resolution Convolutional Neural Network* (ECCV 2016)
and Shi et al., *Real-Time Single Image and Video Super-Resolution Using an
Efficient Sub-Pixel Convolutional Neural Network* (CVPR 2016).
The upstream training recipe uses general photographs (T91, General100).
These are general-purpose visual models. They have no sensor calibration or
satellite-specific validation. Generated texture may be spurious. Do not
interpret it as measured ground detail or use it for spectral measurements.
The separate scientific and multi-image paths never load these graphs.
