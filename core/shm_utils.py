from multiprocessing import shared_memory
from core.constants import CONTROL_SHM_NAME, CONTROL_SHM_SIZE


def _force_remove(name):
    try:
        shm = shared_memory.SharedMemory(name=name)
        shm.close()
        shm.unlink()
    except:
        pass


def create_all_shm(cfg):
    n = cfg["grid_rows"] * cfg["grid_cols"]

    # Remove old if exists
    _force_remove(CONTROL_SHM_NAME)

    shared_memory.SharedMemory(
        name=CONTROL_SHM_NAME,
        create=True,
        size=CONTROL_SHM_SIZE
    )

    for i in range(n):
        name = f"video_shm_{i}"
        _force_remove(name)

        shared_memory.SharedMemory(
            name=name,
            create=True,
            size=1  # resized later in producer
        )


def cleanup_all_shm(cfg):
    n = cfg["grid_rows"] * cfg["grid_cols"]

    names = [CONTROL_SHM_NAME] + [
        f"video_shm_{i}" for i in range(n)
    ]

    for name in names:
        _force_remove(name)
