class BaseVideoReader:
    def read_frame(self, i):
        raise NotImplementedError

    def swap_window(self, start):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError
