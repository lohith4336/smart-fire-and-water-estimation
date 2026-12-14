"""The same feature extraction runs during training and local inference."""
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


def backbone():
    return cv2.dnn.readNetFromONNX(str(HERE / 'mobilenet-v2.onnx'))


def features(net, bgr):
    rgb = cv2.resize(bgr, (224, 224), interpolation=cv2.INTER_LINEAR)[:, :, ::-1]
    tensor = (rgb.astype(np.float32) / 255 - MEAN) / STD
    net.setInput(tensor.transpose(2, 0, 1)[None])
    spatial = net.forward()[0].reshape(1280, -1)
    return np.concatenate([spatial.mean(1), spatial.max(1) * 0.15])
