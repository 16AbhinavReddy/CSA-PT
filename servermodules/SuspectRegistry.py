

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


# REGISTRY FOR STORING THE SUSPECT FEATURES AND SENDING A UNIQUE SUSPECT ID
class Registry:
    def __init__(self, maxsuspects):
        self.maxsuspects = maxsuspects
        # Dictionary to store suspect features, key is the suspect_id
        self.suspect_data = {}
        # Set to keep track of used IDs
        self.used_ids = set()
        self.lock = threading.Lock()  # For thread safety

    # FUNCTION FOR GETTING SUSPECT FEATURES WITH ID
    def get_suspect_features(self, suspect_id):
        with self.lock:
            return self.suspect_data.get(suspect_id)

    # FUNCTION FOR ADDING A SUSPECT'S FEATURES AND GENERATING AN ID
    def add_suspect_features(self, suspect_features):
        with self.lock:
            if len(self.used_ids) >= self.maxsuspects:
                print("Registry is full. Cannot add more suspects.")
                return None
            # Generate a new suspect ID
            suspect_id = 1
            while suspect_id in self.used_ids:
                suspect_id += 1
            self.used_ids.add(suspect_id)
            # Add suspect features
            self.suspect_data[suspect_id] = {
                'features': suspect_features,
                'no_of_other_features': len(suspect_features) - 1
            }
            return suspect_id  # Return the new suspect ID

    # FUNCTION TO REMOVE A SUSPECT AND FREE UP THEIR ID
    def remove_suspect(self, suspect_id):
        with self.lock:
            if suspect_id in self.suspect_data:
                del self.suspect_data[suspect_id]
                self.used_ids.discard(suspect_id)
                print(f"Suspect ID {suspect_id} removed and ID is now available.")
            else:
                print(f"Suspect ID {suspect_id} not found in the registry.")

    # FUNCTION TO CLEAR THE REGISTRY
    def clear(self):
        with self.lock:
            self.suspect_data.clear()
            self.used_ids.clear()

    # FUNCTION TO GET THE TOTAL NUMBER OF SUSPECTS
    def total_suspects(self):
        with self.lock:
            return len(self.suspect_data)
