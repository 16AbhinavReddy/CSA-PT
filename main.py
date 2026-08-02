from multiprocessing import Process
import multiprocessing
import time

from core.config import load_config
from producer.producer import producer
from renderer.renderer import renderer


if __name__ == "__main__":
    multiprocessing.freeze_support()

    cfg = load_config()

    pr = Process(target=renderer, args=(cfg,))
    pp = Process(target=producer, args=(cfg,))

    pr.start()
    time.sleep(0.3)
    pp.start()

    pr.join()
    pp.join()
