

# IMPORTING NECESSARY LIBRARIES
import cv2
import cv2.legacy  # For OpenCV tracker
from aiohttp import web
import torchvision.ops.boxes as bops
from torchvision import transforms
import base64
import torch
import numpy as np
import threading
import time
import sys
# Replace with your actual ReID model import
from servermodules.modifiedalignedreid import Aligned_Reid_class
from PIL import Image
import logging
import json
from ultralytics import YOLO
from concurrent.futures import ThreadPoolExecutor
import asyncio
from numba import prange

# JIT FUNCTIONS DEFINITION FOR GLOBAL AVAILABILITY AS USING NOPYTHON MODE
from numba import jit, float64

import asyncio
import json
import numpy as np
import torch
import struct
import zmq
import zmq.asyncio
import msgpack
import msgpack_numpy as m
from ultralytics import YOLO
from typing import List


def decode_batch_frames(data: bytes) -> List[np.ndarray]:
    try:
        # Uncomment if using compression
        # data = lz4.frame.decompress(data)
        # data = dctx.decompress(data)
        batch = msgpack.unpackb(data, raw=False)

        # print(batch)

        frames = []
        for frame_info in batch.get('frames', []):
            height = frame_info.get('height')
            width = frame_info.get('width')
            channels = frame_info.get('channels', 1)
            dtype = frame_info.get('dtype', 'uint8')
            frame_data = frame_info.get('data')

            if height is None or width is None or frame_data is None:
                print("Incomplete frame information. Skipping frame.")
                continue

            # Reconstruct the NumPy array from raw bytes
            frame_array = np.frombuffer(frame_data, dtype=dtype)

            # Reshape the array to its original dimensions
            if channels > 1:
                frame_array = frame_array.reshape((height, width, channels))
            else:
                frame_array = frame_array.reshape((height, width))

            frames.append(frame_array)
        batch["frames"] = frames
        # print(batch)
        return batch

    except Exception as e:
        print(f"Failed to decode frames: {e}")
        return []
    



# JIT FUNCTION FOR HIGH EFFICIENT DTW (DISTANCE TIME WARPING CALCULATION)
@jit(nopython=True, parallel=True, cache=True)
def dtw_numba(dist_mat):
    m, n = dist_mat.shape
    dist = np.zeros((m, n), dtype=np.float64)

    for i in range(m):
        for j in range(n):
            if i == 0 and j == 0:
                dist[i, j] = dist_mat[i, j]
            elif i == 0:
                dist[i, j] = dist[i, j - 1] + dist_mat[i, j]
            elif j == 0:
                dist[i, j] = dist[i - 1, j] + dist_mat[i, j]
            else:
                dist[i, j] = min(dist[i - 1, j], dist[i, j - 1]) + dist_mat[i, j]

    return dist

# Function to calculate the final DTW score
@jit(float64(float64[:, :]), nopython=True, cache=True)
def calculate_dtw_final_value_numba(dist):
    m, n = dist.shape
    return dist[-1, -1] / (m + n)

# DISTANCE CALCULATION FUNCTION WHICH ALSO USES JIT FOR SPEEDUP
@jit(nopython=True, cache=True, parallel=True)
def distance_cal_numba(a1, a2):
    dist = np.empty((8, 8), dtype=np.float64)

    for i in prange(8):
        for j in prange(8):
            diff = a1[i] - a2[j]
            dist[i, j] = np.sqrt((diff * diff).sum())

    dist_matrix = dtw_numba(dist)
    return calculate_dtw_final_value_numba(dist_matrix)

@jit(nopython=True, parallel=True)
def batch_distance_cal_numba(a1, features):
    n = len(features)
    out = np.zeros(n, dtype=np.float64)
    for i in prange(n):
        out[i] = distance_cal_numba(a1, features[i])
    return out


# ---- Non JIT Functions ---- #
def dtw_nonnumba(dist_mat):
    m, n = dist_mat.shape
    dist = np.zeros((m, n), dtype=np.float64)
    for i in range(m):
        for j in range(n):
            if i == 0 and j == 0:
                dist[i, j] = dist_mat[i, j]
            elif i == 0:
                dist[i, j] = dist[i, j - 1] + dist_mat[i, j]
            elif j == 0:
                dist[i, j] = dist[i - 1, j] + dist_mat[i, j]
            else:
                dist[i, j] = min(dist[i - 1, j], dist[i, j - 1]) + dist_mat[i, j]
    return dist

def calculate_dtw_final_value_nonnumba(dist):
    m, n = dist.shape
    return dist[-1, -1] / (m + n)

def distance_cal_nonnumba(a1, a2):
    dist = np.zeros((8, 8), dtype=np.float64)
    for i in range(8):
        for j in range(8):
            temp_feat1 = a1[i]
            temp_feat2 = a2[j]
            sumo = 0.0
            for k in range(len(temp_feat1)):
                sumo += (temp_feat1[k] - temp_feat2[k]) ** 2
            dist[i, j] = sumo ** 0.5
    dist_matrix = dtw_nonnumba(dist)
    d = calculate_dtw_final_value_nonnumba(dist_matrix)
    return d

def batch_distance_cal_nonnumba(a1, features):
    n = len(features)
    out = np.zeros(n, dtype=np.float64)
    for i in range(n):
        out[i] = distance_cal_nonnumba(a1, features[i])
    return out
