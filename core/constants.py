CONTROL_SHM_NAME = "video_control_shm"
CONTROL_SHM_SIZE = 128

EXIT_FLAG = 0
TILE_W = 4
TILE_H = 8
FRAME_IDX = 12
TRACK_CMD = 16
TRACK_CAM = 20
TRACK_SEQ = 24
FPS_PRODUCER = 28

TRACK_SIGNAL = 32      # 4
TRACK_SUSPECT = 36     # 4
TRACK_MODE = 40        # 4


TRACK_NONE = 0
TRACK_REQUEST_ROI = 1
TRACK_STOP_ONE = 2
TRACK_STOP_ALL = 3

MODE_TRACK = 1
MODE_REID = 2


CMD_NONE = 0
CMD_START = 1
CMD_STOP = 2

SWAP_SIGNAL = 44       # int
SWAP_NONE = 0
SWAP_NEXT = 1
SWAP_PREV = 2

BACKEND_MISSING_FLAG = 48        # int
BACKEND_MISSING_COUNT = 52       # int
BACKEND_MISSING_LIST = 56        # start of camera list

SWAP_FROM_CAM = 96      # int
SWAP_TO_CAM = 100       # int
SWAP_EXTERNAL_SIGNAL = 104  # int
SWAP_EXTERNAL_NONE = 0
SWAP_EXTERNAL_DO = 1


BOTTOM_BAR_HEIGHT = 70

COLORS = [
    (255, 0, 255),    # Magenta
    (0, 255, 255),    # Yellow
    (255, 0, 0),      # Blue
    (0, 255, 0),      # Green
    (0, 0, 255),      # Red
    (255, 255, 0),    # Cyan
    (128, 0, 128),    # Purple
    (0, 128, 255),    # Orange
    (128, 255, 0),
    (255, 128, 0),
]

