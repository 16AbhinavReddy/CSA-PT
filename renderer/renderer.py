import sys
import time
import struct
from multiprocessing import shared_memory
from PyQt5.QtWidgets import QMessageBox


from PyQt5.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton,
    QLineEdit, QVBoxLayout, QHBoxLayout
)
from PyQt5.QtGui import QPainter, QImage
from PyQt5.QtCore import QTimer, QRect

from core.constants import *


def renderer(cfg):
    rows, cols = cfg["grid_rows"], cfg["grid_cols"]
    GRID = rows * cols

    # Create control SHM
    control = shared_memory.SharedMemory(
        name=CONTROL_SHM_NAME,
        create=True,
        size=CONTROL_SHM_SIZE
    )

    # struct.pack_into("I", control.buf, BACKEND_CAM_MISSING, 0)

    struct.pack_into("I", control.buf, EXIT_FLAG, 0)
    struct.pack_into("I", control.buf, FRAME_IDX, 0)
    struct.pack_into("I", control.buf, TRACK_CMD, CMD_NONE)
    struct.pack_into("I", control.buf, TRACK_SEQ, 0)

    app = QApplication(sys.argv)
    screen = app.primaryScreen().size()

    tile_w = screen.width() // cols
    tile_h = (screen.height() - BOTTOM_BAR_HEIGHT) // rows

    struct.pack_into("I", control.buf, TILE_W, tile_w)
    struct.pack_into("I", control.buf, TILE_H, tile_h)

    # Attach video SHM
    while True:
        try:
            shms = [
                shared_memory.SharedMemory(name=f"video_shm_{i}")
                for i in range(GRID)
            ]
            break
        except:
            time.sleep(0.01)

    class VideoWall(QWidget):
        def __init__(self):
            super().__init__()
            self.backend_missing_last = 0
            self.last_missing_state = 0
            self.showMaximized()
            self.last_idx = 0
            self.frames = 0
            self.last = time.time()
            self.startTimer(5)

            self.fps_label = QLabel("FPS: 0.0")
            self.cam_input = QLineEdit()
            self.cam_input.setPlaceholderText("Cam No")
            self.btn_start = QPushButton("Start Tracking")
            self.btn_stop = QPushButton("Stop Tracking")
            self.btn_stop_all = QPushButton("Stop Tracking All")
            self.btn_exit = QPushButton("Exit")

            self.btn_prev = QPushButton("<")
            self.btn_next = QPushButton(">")

            self.btn_prev.clicked.connect(self.swap_prev)
            self.btn_next.clicked.connect(self.swap_next)

            self.btn_start.clicked.connect(self.start_tracking)
            self.btn_stop.clicked.connect(self.stop_tracking)
            self.btn_exit.clicked.connect(self.exit_all)
            self.btn_stop_all.clicked.connect(self.stop_tracking_all)

            self.suspect_input = QLineEdit()
            self.suspect_input.setPlaceholderText("Suspect ID")

            self.swap_from_input = QLineEdit()
            self.swap_from_input.setPlaceholderText("Swap From")

            self.swap_to_input = QLineEdit()
            self.swap_to_input.setPlaceholderText("Swap To")

            self.btn_swap_external = QPushButton("Swap Cameras")
            self.btn_swap_external.clicked.connect(self.swap_external)


            bar = QHBoxLayout()
            bar.addWidget(self.fps_label)
            bar.addWidget(self.cam_input)
            bar.addWidget(self.btn_start)
            bar.addWidget(self.suspect_input)
            bar.addWidget(self.btn_stop)
            bar.addWidget(self.btn_stop_all)
            bar.addWidget(self.btn_prev)
            bar.addWidget(self.btn_next)
            bar.addWidget(self.swap_from_input)
            bar.addWidget(self.swap_to_input)
            bar.addWidget(self.btn_swap_external)

            bar.addStretch()
            bar.addWidget(self.btn_exit)

            layout = QVBoxLayout(self)
            layout.addStretch()
            layout.addLayout(bar)

            self.fps_timer = QTimer(self)
            self.fps_timer.timeout.connect(self.update_fps)
            self.fps_timer.start(1000)

        def closeEvent(self, e):
            struct.pack_into("I", control.buf, EXIT_FLAG, 1)
            e.accept()

        def swap_next(self):
            struct.pack_into("I", control.buf, SWAP_SIGNAL, SWAP_NEXT)

        def swap_prev(self):
            struct.pack_into("I", control.buf, SWAP_SIGNAL, SWAP_PREV)

        def swap_external(self):
            try:
                cam_from = int(self.swap_from_input.text())
                cam_to = int(self.swap_to_input.text())
            except:
                QMessageBox.warning(self, "Invalid Input", "Enter valid camera numbers.")
                return

            struct.pack_into("I", control.buf, SWAP_FROM_CAM, cam_from)
            struct.pack_into("I", control.buf, SWAP_TO_CAM, cam_to)
            struct.pack_into("I", control.buf, SWAP_EXTERNAL_SIGNAL, SWAP_EXTERNAL_DO)


        def start_tracking(self):
            try:
                cam = int(self.cam_input.text())
                suspect = int(self.suspect_input.text())
            except ValueError:
                print("[TRACK] Start Tracking needs a number in both 'Cam No' and 'Suspect ID'")
                return

            # The ROI window is opened by the producer process; let it come to the front
            # (Windows only lets the foreground process hand over the foreground).
            if sys.platform == "win32":
                try:
                    import ctypes
                    ctypes.windll.user32.AllowSetForegroundWindow(-1)   # ASFW_ANY
                except Exception:
                    pass

            struct.pack_into("I", control.buf, TRACK_CAM, cam)
            struct.pack_into("I", control.buf, TRACK_SUSPECT, suspect)
            struct.pack_into("I", control.buf, TRACK_MODE, MODE_TRACK)
            struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_REQUEST_ROI)


        def stop_tracking(self):
            try:
                suspect = int(self.suspect_input.text())
            except:
                return

            struct.pack_into("I", control.buf, TRACK_SUSPECT, suspect)
            struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_STOP_ONE)

        def stop_tracking_all(self):
            struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_STOP_ALL)



        def exit_all(self):
            struct.pack_into("I", control.buf, EXIT_FLAG, 1)
            QApplication.quit()

        def update_fps(self):
            now = time.time()
            prod_fps = struct.unpack_from("f", control.buf, FPS_PRODUCER)[0]
            # self.fps_label.setText(f"FPS: {self.frames/(now-self.last):.2f}")
            self.fps_label.setText(
                # f"Render FPS: {self.frames/(now-self.last):.2f} | "
                f"Visual FPS: {prod_fps:.2f}"
            )
            self.frames = 0
            self.last = now

        def timerEvent(self, _):

            # -------------------------------------------------
            # FRAME UPDATE CHECK
            # -------------------------------------------------
            idx = struct.unpack_from("I", control.buf, FRAME_IDX)[0]
            if idx != self.last_idx:
                self.last_idx = idx
                self.update()

            # -------------------------------------------------
            # BACKEND MISSING CAMERA CHECK
            # -------------------------------------------------
            missing_flag = struct.unpack_from("I", control.buf, BACKEND_MISSING_FLAG)[0]

            # Only trigger popup when state changes from 0 -> 1
            if missing_flag:

                count = struct.unpack_from("I", control.buf, BACKEND_MISSING_COUNT)[0]
                cams = []

                for i in range(count):
                    cam = struct.unpack_from(
                        "I",
                        control.buf,
                        BACKEND_MISSING_LIST + i * 4
                    )[0]
                    cams.append(cam)

                # Convert to tuple for comparison
                cams_tuple = tuple(sorted(cams))

                # Only show popup if camera set changed
                if not hasattr(self, "last_missing_cams"):
                    self.last_missing_cams = ()

                if cams_tuple != self.last_missing_cams:

                    from PyQt5.QtWidgets import QMessageBox

                    QMessageBox.warning(
                        self,
                        "Backend Cameras Missing",
                        f"Bring these cameras into view:\n\n{cams}"
                    )

                    self.last_missing_cams = cams_tuple

            else:
                # Reset when no missing cameras
                self.last_missing_cams = ()


        def show_backend_message(self, cams):

            cam_list_str = ", ".join(cams)

            msg = QMessageBox(self)
            msg.setWindowTitle("Required Cameras Not Visible")
            msg.setIcon(QMessageBox.Warning)
            msg.setText(
                f"The following cameras are required but not visible:\n\n"
                f"{cam_list_str}\n\n"
                "Please use < or > buttons to bring them into view."
            )
            msg.exec_()



        def paintEvent(self, _):
            p = QPainter(self)
            w = self.width()
            h = self.height() - BOTTOM_BAR_HEIGHT
            tw = w // cols
            th = h // rows

            # The producer writes tiles of tile_w x tile_h (from the screen size); read them
            # at that size and scale to the window's cells, so a window smaller than the
            # screen (restored, snapped, display scaling) does not garble the picture.
            same = (tw == tile_w and th == tile_h)
            for i, shm in enumerate(shms):
                img = QImage(shm.buf, tile_w, tile_h, tile_w * 3, QImage.Format_RGB888)
                r, c = divmod(i, cols)
                if same:
                    p.drawImage(c * tw, r * th, img)
                else:
                    p.drawImage(QRect(c * tw, r * th, tw, th), img)

            p.end()
            self.frames += 1

    wall = VideoWall()
    wall.show()
    app.exec_()
