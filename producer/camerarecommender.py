import time


class CameraRecommender:
    def __init__(self, num_cameras, distances=None, window_size=3, min_interval=10):
        self.num_cameras = num_cameras
        self.window_size = window_size
        self.min_interval = min_interval

        if distances:
            self.distances = distances
        else:
            self.distances = [
                [abs(i - j) for j in range(num_cameras)]
                for i in range(num_cameras)
            ]

        self.sorted_neighbors = {
            i: sorted(
                [j for j in range(num_cameras) if j != i],
                key=lambda j: self.distances[i][j]
            )
            for i in range(num_cameras)
        }

        self.states = {}

    def clear(self):
        self.states = {}

    def get_nearest_cameras(self, suspect_id, camera_id, valid_camera_ids):
        now = time.time()
        valid_set = set(valid_camera_ids)

        state = self.states.get(suspect_id)

        if state is None or state["camera_id"] != camera_id:
            state = {
                "camera_id": camera_id,
                "offset": 0,
                "last_update": now
            }

        neighbors = self.sorted_neighbors[camera_id]
        total = len(neighbors)

        if total > 0 and now - state["last_update"] >= self.min_interval:
            state["offset"] = (state["offset"] + self.window_size) % total
            state["last_update"] = now

        picks = []
        for i in range(self.window_size):
            if total == 0:
                break
            idx = (state["offset"] + i) % total
            cam = neighbors[idx]
            if cam in valid_set:
                picks.append(cam)

        self.states[suspect_id] = state

        return [camera_id] + picks
